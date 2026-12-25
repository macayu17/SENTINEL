import asyncio
import json
import re
import sys
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from backend.src.api import main as api_main
from backend.src.api.websocket import ConnectionManager
from backend.src.market.order import Order, OrderSide, OrderType
from backend.src import report_pdf



def _replace_book(book, bid, ask, size):
    """Swap the book for a single resting level per side."""
    book.bids = [Order("SEED", OrderSide.BUY, OrderType.LIMIT, bid, size)]
    book.asks = [Order("SEED", OrderSide.SELL, OrderType.LIMIT, ask, size)]

def test_live_shadow_routes_are_removed():
    paths = {route.path for route in api_main.app.routes}

    assert not any(path.startswith("/api/live-shadow") for path in paths)


def test_duplicate_simulation_routes_are_removed():
    paths = {route.path for route in api_main.app.routes}

    for path in (
        "/api/simulation/start",
        "/api/prediction/liquidity",
        "/api/prediction/large-order",
        "/api/agents/metrics",
        "/api/market/snapshot",
        "/api/sandbox/oracle",
    ):
        assert path not in paths


def test_playback_speed_uses_the_full_supported_range():
    assert api_main._clamp_simulation_speed(0.01) == 0.1
    assert api_main._clamp_simulation_speed(7.5) == 7.5
    assert api_main._clamp_simulation_speed(100) == 20.0
    assert 0.1 / api_main._clamp_simulation_speed(20) == pytest.approx(0.005)


def test_normal_playback_runs_ten_steps_per_second(monkeypatch):
    delays = []

    async def record_delay(seconds):
        delays.append(seconds)
        simulator.running = False

    simulator = api_main.MarketSimulator([], initial_price=100, duration_seconds=5, speed_multiplier=1.0)
    monkeypatch.setattr(api_main.asyncio, "sleep", record_delay)

    asyncio.run(api_main._run_simulation_loop(simulator))

    assert len(delays) == 1
    assert 0.05 < delays[0] <= 0.1  # the step's own work comes out of the wait


def test_a_slow_step_does_not_slow_the_clock_down(monkeypatch):
    now, delays = [0.0], []

    async def record_delay(seconds):
        delays.append(round(seconds, 3))
        now[0] += seconds

    simulator = api_main.MarketSimulator([], initial_price=100, duration_seconds=4, speed_multiplier=1.0)
    real_step = simulator.step

    def slow_step():
        now[0] += 0.03
        return real_step()

    monkeypatch.setattr(simulator, "step", slow_step)
    monkeypatch.setattr(api_main, "_clock", lambda: now[0])
    monkeypatch.setattr(api_main.asyncio, "sleep", record_delay)
    try:
        asyncio.run(api_main._run_simulation_loop(simulator))
    finally:
        api_main._last_simulation_report = None

    assert delays == [0.07] * 4


def test_a_paused_run_holds_still_and_keeps_viewers_connected(monkeypatch):
    sent = []

    async def broadcast(update):
        sent.append((update["step"], update["paused"]))
        if len(sent) == 2:
            simulator.paused = True
        elif len(sent) == 5:
            simulator.paused = False

    async def no_wait(_seconds):
        pass

    simulator = api_main.MarketSimulator([], initial_price=100, duration_seconds=4, speed_multiplier=1.0)
    monkeypatch.setattr(api_main.manager, "active_connections", [object()])
    monkeypatch.setattr(api_main.manager, "broadcast", broadcast)
    monkeypatch.setattr(api_main.asyncio, "sleep", no_wait)
    try:
        asyncio.run(api_main._run_simulation_loop(simulator))
    finally:
        api_main._last_simulation_report = None

    assert sent == [(1, False), (2, False), (2, True), (2, True), (2, True), (3, False), (4, False)]


def test_pause_needs_a_running_session(monkeypatch):
    client = TestClient(api_main.app)
    simulator = api_main.MarketSimulator([], initial_price=100, duration_seconds=5)
    monkeypatch.setattr(api_main, "simulator", simulator)
    assert client.put("/api/sandbox/pause", json={"paused": True}).status_code == 409

    simulator.running = True
    assert client.put("/api/sandbox/pause", json={"paused": True}).json() == {"paused": True}
    assert simulator.paused
    assert client.put("/api/sandbox/pause", json={"paused": False}).json() == {"paused": False}


def test_local_next_dev_ports_are_allowed_for_cors_preflight():
    client = TestClient(api_main.app)

    response = client.options(
        "/api/sandbox/create",
        headers={
            "Origin": "http://127.0.0.1:3002",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://127.0.0.1:3002"


def test_sandbox_scenarios_endpoint_exposes_regimes():
    client = TestClient(api_main.app)

    response = client.get("/api/sandbox/scenarios")

    assert response.status_code == 200
    names = {scenario["name"] for scenario in response.json()["scenarios"]}
    assert "normal" in names
    assert "spoofing_stress" in names
    assert "liquidity_shock" in names


def test_sandbox_create_applies_selected_scenario():
    request = api_main.SandboxCreateRequest(
        preset="balanced",
        initial_price=100.0,
        oracle_enabled=False,
        latency_mode="deterministic",
        speed=10.0,
        scenario="spoofing_stress",
    )

    async def create_sandbox():
        response = await api_main.create_sandbox(request)
        if api_main._sim_task:
            api_main._sim_task.cancel()
            try:
                await api_main._sim_task
            except asyncio.CancelledError:
                pass
            api_main._sim_task = None
        return response

    try:
        response = asyncio.run(create_sandbox())
        assert response["scenario"] == "spoofing_stress"
        assert api_main.simulator is not None
        assert api_main.simulator.scenario.name == "spoofing_stress"
        assert any(agent.agent_type == "Spoofing" for agent in api_main.simulator.agents)
    finally:
        if api_main.simulator:
            api_main.simulator.stop()
        api_main.simulator = None
        api_main._sim_task = None


def test_sandbox_create_uses_requested_seed():
    request = api_main.SandboxCreateRequest(seed=1729)

    async def create_sandbox():
        response = await api_main.create_sandbox(request)
        if api_main._sim_task:
            api_main._sim_task.cancel()
            try:
                await api_main._sim_task
            except asyncio.CancelledError:
                pass
            api_main._sim_task = None
        return response

    try:
        response = asyncio.run(create_sandbox())

        assert response["seed"] == 1729
        assert api_main.simulator is not None
        assert api_main.simulator.seed == 1729
    finally:
        if api_main.simulator:
            api_main.simulator.stop()
        api_main.simulator = None
        api_main._sim_task = None


def test_sandbox_create_generates_seed_when_request_omits_it():
    request = api_main.SandboxCreateRequest()

    async def create_sandbox():
        response = await api_main.create_sandbox(request)
        if api_main._sim_task:
            api_main._sim_task.cancel()
            try:
                await api_main._sim_task
            except asyncio.CancelledError:
                pass
            api_main._sim_task = None
        return response

    try:
        response = asyncio.run(create_sandbox())

        assert isinstance(response["seed"], int)
    finally:
        if api_main.simulator:
            api_main.simulator.stop()
        api_main.simulator = None
        api_main._sim_task = None


def test_sandbox_defaults_to_calibrated_hidden_reference_process():
    request = api_main.SandboxCreateRequest(seed=101)

    async def create_sandbox():
        response = await api_main.create_sandbox(request)
        if api_main._sim_task:
            api_main._sim_task.cancel()
            try:
                await api_main._sim_task
            except asyncio.CancelledError:
                pass
            api_main._sim_task = None
        return response

    try:
        asyncio.run(create_sandbox())

        assert api_main.simulator is not None
        assert api_main.simulator.oracle.enabled is True
        assert api_main.simulator.informed_oracle_access is False
        assert api_main.simulator.oracle.config.kappa == pytest.approx(0.001)
        assert api_main.simulator.oracle.config.sigma_s == pytest.approx(
            100.0 * 0.20 / (252 * 390 * 60) ** 0.5
        )
        assert "oracle" not in api_main.simulator.get_market_state()
    finally:
        if api_main.simulator:
            api_main.simulator.stop()
        api_main.simulator = None
        api_main._sim_task = None


def test_market_update_includes_real_trace_contract_fields():
    active_sim = api_main.MarketSimulator([], initial_price=100.0)
    _replace_book(active_sim.order_book, 99.9, 100.1, 100)
    active_sim._process_order(
        Order(
            agent_id="TRACE_AGENT",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            price=100.0,
            quantity=25,
        )
    )

    update = api_main._build_market_update(
        state=active_sim.get_market_state(),
        liquidity_prediction={"warning_level": "safe"},
        large_order_detection=None,
        agent_metrics={},
        active_simulator=active_sim,
    )

    assert "events" in update
    assert "order_flow" in update
    assert "recent_orders" in update
    assert any(event["type"] == "order_submission" for event in update["events"])
    assert any(event["type"] == "fill" for event in update["events"])
    assert update["order_flow"]["submitted"] == 1
    assert update["order_flow"]["fills"] == 1
    assert update["order_flow"]["buy_volume"] == 25
    assert update["recent_orders"][0]["status"] == "filled"
    assert update["session_phase"] == "OPEN"
    assert update["activity_multiplier"] == 1.5
    assert update["scenario"]["name"] == "normal"
    assert update["latency_mode"] == "DETERMINISTIC"


def test_simulation_export_returns_run_config_metrics_and_warning_timeline():
    active_sim = api_main.MarketSimulator([], initial_price=100.0, scenario="market_open")
    active_sim.running = True
    for _ in range(3):
        active_sim.step()
    api_main.simulator = active_sim
    api_main._warning_timeline = [
        {"timestamp": 1.0, "warning_level": "caution", "probability": 0.25}
    ]
    client = TestClient(api_main.app)

    try:
        response = client.get("/api/simulation/export")
        payload = response.json()

        assert response.status_code == 200
        assert payload["run_config"]["scenario"] == "market_open"
        assert "seed" in payload["run_config"]
        assert "detector_hits" not in payload
        assert payload["warning_timeline"][0]["warning_level"] == "caution"
        assert "spread_mean" in payload["validation_metrics"]
        assert "trade_rate_per_second_mean" in payload["validation_metrics"]
        assert "fill_rate_mean" not in payload["validation_metrics"]
        assert "cancel_to_trade_ratio" in payload["validation_metrics"]
        assert "slippage_bps_mean" in payload["validation_metrics"]
        assert len(payload["price_path"]) >= 3
    finally:
        active_sim.stop()
        api_main.simulator = None
        api_main._warning_timeline = []


def test_stopping_simulation_preserves_json_and_pdf_session_report():
    active_sim = api_main.MarketSimulator([], initial_price=101.25, scenario="market_open")
    active_sim.running = True
    for _ in range(3):
        active_sim.step()
    api_main.simulator = active_sim
    api_main._warning_timeline = [
        {"timestamp": 1.0, "detector": "liquidity", "warning_level": "caution"}
    ]
    client = TestClient(api_main.app)

    try:
        stopped = client.post("/api/simulation/stop")
        report = client.get("/api/simulation/report")
        pdf = client.get("/api/simulation/report.pdf")

        assert stopped.status_code == 200
        assert stopped.json()["report_available"] is True
        assert report.status_code == 200
        assert report.json()["status"] == "completed"
        assert report.json()["run_config"]["scenario"] == "market_open"
        assert report.json()["warning_timeline"][0]["warning_level"] == "caution"
        assert pdf.status_code == 200
        assert pdf.headers["content-type"] == "application/pdf"
        assert pdf.content.startswith(b"%PDF")
    finally:
        active_sim.stop()
        api_main.simulator = None
        api_main._warning_timeline = []
        if hasattr(api_main, "_last_simulation_report"):
            api_main._last_simulation_report = None


def test_pdf_table_wraps_long_explanations():
    short = "Spread"
    long = "A long explanation that must wrap inside the printable report table column."

    assert report_pdf._wrap_table_cell(short) == short
    assert report_pdf._wrap_table_cell(long).__class__.__name__ == "Paragraph"


def test_pdf_price_chart_draws_up_and_down_candle_bodies_with_wicks():
    drawing = report_pdf._price_chart([
        {"timestamp": 0, "price": 100.0},
        {"timestamp": 1, "price": 102.0},
        {"timestamp": 5, "price": 101.0},
        {"timestamp": 6, "price": 99.0},
    ])
    shapes = list(drawing.contents)

    assert sum(shape.__class__.__name__ == "Rect" for shape in shapes) >= 2
    assert sum(shape.__class__.__name__ == "Line" for shape in shapes) >= 4
    fill_colors = {getattr(shape, "fillColor", None) for shape in shapes}
    assert report_pdf.CANDLE_UP in fill_colors
    assert report_pdf.CANDLE_DOWN in fill_colors


def _chart_texts(drawing):
    return [shape.text for shape in drawing.contents if shape.__class__.__name__ == "String"]


def test_pdf_price_chart_keeps_one_wild_print_from_flattening_the_rest():
    path = [{"timestamp": t, "price": 100.0 + 0.01 * (t % 7)} for t in range(300)]
    path[62]["price"] = 109.5  # a sweep through an empty book

    texts = _chart_texts(report_pdf._price_chart(path))

    assert any("109.50" in text for text in texts)  # still reported
    axis = [float(text) for text in texts if text.replace(".", "").isdigit()]
    assert axis and max(axis) < 101  # but the scale belongs to the other 299 seconds


def test_pdf_axis_ticks_are_round_numbers_inside_the_range():
    assert report_pdf._ticks(99.58, 100.03) == pytest.approx([99.6, 99.7, 99.8, 99.9, 100.0])
    assert report_pdf._ticks(0, 83.6) == pytest.approx([0, 20, 40, 60, 80])
    assert report_pdf._ticks(5, 5) == [5]


def test_pdf_numbers_use_a_true_minus_and_no_sign_on_zero():
    assert report_pdf._money(-60.4) == "\u2212$60"
    assert report_pdf._money(150) == "+$150"
    assert report_pdf._money(-0.2) == "$0"
    assert report_pdf._signed(-0.344, "+.2f") == "\u22120.34"
    assert report_pdf._signed(0.0, "+,.0f") == "0"


def _pdf_report(steps, stress_changes):
    levels = ["caution", "warning", "critical"]
    return {
        "run_config": {"scenario": "volatility_spike", "preset": "stress_test", "seed": 3, "elapsed_seconds": steps, "agent_count": 200},
        "generated_at": "2026-12-23T09:41:15+05:30",
        "price_path": [{"timestamp": float(t), "price": 100 + (t % 9) / 100, "spread": 0.01, "depth": 9000 - t % 50} for t in range(steps)],
        "order_flow": {"summary": {"buy_volume": 10, "sell_volume": 5, "match_rate": 11}, "trades": [{"price": 100, "quantity": 1}] * 40},
        "agent_metrics": {f"{name}_{i}": {"agent_type": name, "total_pnl": i - 1, "num_trades": 3, "position": 5}
                          for name in report_pdf.AGENT_NAMES for i in range(3)},
        "validation_metrics": {key: 0.5 for key in report_pdf.METRIC_INFO},
        "warning_timeline": [{"timestamp": float(i), "detector": "liquidity_stress", "warning_level": levels[i % 3], "stress_score": i / 200} for i in range(stress_changes)]
        + [{"timestamp": float(i), "detector": "visible_liquidity", "side": "buy", "estimated_size": 1000 + i, "confidence": 0.6} for i in range(300)],
    }


@pytest.mark.parametrize("steps, stress_changes", [(0, 0), (1, 0), (120, 0), (23_400, 190)])
def test_pdf_is_three_pages_in_the_site_typeface_however_busy_the_run(steps, stress_changes):
    pdf = report_pdf.build_simulation_pdf(_pdf_report(steps, stress_changes))

    assert len(re.findall(rb"/Type /Page\b", pdf)) == 3
    assert b"FunnelDisplay-SemiBold" in pdf and b"FunnelSans-Regular" in pdf
    assert b"Helvetica-Bold" not in pdf
    assert len(pdf) < 200_000


def test_thinnest_moment_ignores_the_minutes_before_the_open():
    before = [{"timestamp": t, "price": 100.0, "spread": 0.0, "depth": 1_000 + 300 * t} for t in range(60)]
    trading = [{"timestamp": 60 + t, "price": 100.0, "spread": 0.01, "depth": 4_000} for t in range(20)]
    emptied = [{"timestamp": 80, "price": 100.0, "spread": 0.0, "depth": 400}]  # nobody left on one side

    assert report_pdf._since_the_open(before + trading) == trading
    assert report_pdf._since_the_open(before + trading + emptied) == trading + emptied  # that is the thinnest moment
    assert report_pdf._since_the_open(before) == before


def test_pdf_shades_only_the_seconds_the_detector_was_raised():
    calm_again = [
        {"timestamp": 61.0, "until": 69.0, "detector": "liquidity_stress", "warning_level": "critical"},
        {"timestamp": 300.0, "until": 304.0, "detector": "liquidity_stress", "warning_level": "caution"},
    ]

    assert report_pdf._stress_windows(calm_again) == [(60.0, 69.0)]


def test_report_names_the_population_that_was_launched():
    with TestClient(api_main.app) as client:
        try:
            assert client.post("/api/sandbox/create", json={"preset": "minimal", "seed": 5}).status_code == 200
            client.post("/api/simulation/stop")
            assert client.get("/api/simulation/report").json()["run_config"]["preset"] == "minimal"
        finally:
            api_main._stop_running_simulation()
            api_main.simulator = None
            api_main._last_simulation_report = None


def test_pdf_prices_show_half_cents_and_group_seconds_like_the_site():
    path = [{"timestamp": float(t), "price": 100.0} for t in range(1, 11)]
    path[4]["price"] = 99.995  # second 5 belongs to the 5 to 9 candle

    drawing = report_pdf._price_chart(path)
    wicks = [shape for shape in drawing.contents if shape.__class__.__name__ == "Line" and shape.x1 == shape.x2]
    assert len(wicks) == 3  # seconds 1-4, 5-9 and 10

    assert report_pdf._price(99.995) == "99.995"
    assert report_pdf._price(24315.05) == "24,315.05"
    assert report_pdf._axis([99.995, 100.0, 100.005]) == ["99.995", "100.000", "100.005"]
    assert report_pdf._axis([99.9, 100.0]) == ["99.90", "100.00"]


def test_one_stalled_viewer_does_not_freeze_the_simulation_for_everyone():
    class Viewer:
        def __init__(self, stalled=False, gone=False):
            self.stalled, self.gone, self.seen = stalled, gone, []

        async def send_text(self, text):
            if self.gone:
                raise RuntimeError("socket closed")
            while self.stalled:
                await asyncio.sleep(0.001)
            self.seen.append(json.loads(text)["step"])

    async def run():
        manager = ConnectionManager()
        stalled, healthy, gone = Viewer(stalled=True), Viewer(), Viewer(gone=True)
        manager.active_connections = [stalled, gone, healthy]
        for step in range(5):
            await asyncio.wait_for(manager.broadcast({"step": step}), timeout=0.5)
            await asyncio.sleep(0.005)
        stalled.stalled = False
        await asyncio.sleep(0.01)
        await manager.broadcast({"step": 5})
        await asyncio.sleep(0.01)
        return manager.client_count, healthy.seen, stalled.seen

    count, healthy_saw, stalled_saw = asyncio.run(run())

    assert healthy_saw == [0, 1, 2, 3, 4, 5]
    assert stalled_saw == [0, 5]  # the frames it was too slow for are dropped, then it is current again
    assert count == 2  # the closed socket was removed
