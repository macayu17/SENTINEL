"""The NSE forecast must only use the past, and must keep an honest score of itself."""
import math
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from backend.src.api import main as api_main
from backend.src.data.historical import parse_nse_csv
from backend.src.prediction import nse_forecast as nf


def minute_csv(days=4, minutes=375, seed=1, skip=()):
    rng = np.random.default_rng(seed)
    price, lines = 1500.0, ["datetime,open,high,low,close,volume"]
    for day in range(days):
        opening = datetime(2026, 12, 14, 9, 15) + timedelta(days=day)
        for minute in range(minutes):
            price *= math.exp(rng.normal(0, 0.0004))
            if minute not in skip:
                lines.append(f"{opening + timedelta(minutes=minute)},{price:.2f},{price:.2f},{price:.2f},{price:.2f},10")
    return "\n".join(lines) + "\n"


def dataset(**kwargs):
    return parse_nse_csv(minute_csv(**kwargs), filename="Quote-NSE-TCS.csv", dataset_id="t")


def grid_of(**kwargs):
    return nf.session_grid(dataset(**kwargs).points)


class StubModel:
    """Fixed answers, so the score can be checked by hand."""
    usual_probability = 0.05

    def __init__(self, probability=0.4, low=-20.0, high=20.0):
        self.answer = (probability, low, high)

    def predict(self, row):
        return self.answer


def test_grid_has_one_row_per_day_and_carries_the_last_price_over_a_missing_minute():
    days, grid = grid_of(days=2, skip=(100,))
    assert days == ["2026-12-14", "2026-12-15"]
    assert grid.shape == (2, 375)
    assert grid[0, 100] == grid[0, 99]


def test_grid_stops_at_the_last_real_minute_of_an_unfinished_day():
    _, grid = grid_of(days=1, minutes=80)
    assert np.isfinite(grid[0, :80]).all() and np.isnan(grid[0, 80:]).all()


def test_daily_prices_are_not_treated_as_minute_data():
    daily = parse_nse_csv("DATE,CLOSE\n19-Nov-2026,100\n20-Nov-2026,101\n", dataset_id="d")
    assert nf.session_grid(daily.points)[0] == []


@pytest.mark.parametrize("minute", [30, 31, 120, 344])
def test_features_at_a_minute_do_not_change_when_the_future_does(minute):
    _, grid = grid_of(days=5)
    changed = grid.copy()
    changed[-1, minute + 1:] *= 1.25
    np.testing.assert_array_equal(nf.features(grid)[-1, minute], nf.features(changed)[-1, minute])
    cut = grid.copy()
    cut[-1, minute + 1:] = np.nan
    np.testing.assert_array_equal(nf.features(grid)[-1, minute], nf.features(cut)[-1, minute])


def test_forecasts_run_from_0945_to_1459_only():
    _, grid = grid_of()
    run = nf.NseForecaster(grid, 3, StubModel())
    status = {minute: run.update(minute)["status"] for minute in range(375)}
    assert status[0] == status[29] == "collecting"
    assert status[30] == status[344] == "live"
    assert status[345] == status[374] == "closed"


def test_range_is_scored_fifteen_minutes_later():
    prices = np.full(375, 100.0)
    prices[50:] = 100.3  # +30 bps: outside a 20 bps range, but not a sharp (50 bps) move
    run = nf.NseForecaster(prices[None, :], 0, StubModel(probability=0.09))
    for minute in range(45):
        assert run.update(minute)["score"]["ranges"] == 0
    for minute in range(45, 65):
        last = run.update(minute)
    # Forecasts from minutes 30-49 have come due; those due at 50 or later (made at 35-49) missed.
    assert last["score"] == {"ranges": 20, "inside": 5, "raised": 0, "raised_sharp": 0, "sharp_moves": 0}


def test_raised_readings_are_scored_on_any_minute_inside_the_window():
    prices = np.full(375, 100.0)
    prices[40] = 101.0  # a one-minute spike that is gone again by the time the range is scored
    run = nf.NseForecaster(prices[None, :], 0, StubModel(probability=0.6))
    for minute in range(61):
        last = run.update(minute)
    score = last["score"]
    assert score["ranges"] == score["raised"] == 16
    # Made at 30-39: the spike was still ahead. Made at 40: the price fell 1% straight after.
    assert score["raised_sharp"] == score["sharp_moves"] == 11


def test_band_shows_each_range_at_the_minute_it_was_made_for():
    prices = np.full(375, 100.0)
    run = nf.NseForecaster(prices[None, :], 0, StubModel(low=-20, high=40))
    for minute in range(41):
        last = run.update(minute)
    assert [point[0] for point in last["band"]] == list(range(45, 56))
    assert last["band"][-1] == [55, pytest.approx(99.8, abs=0.01), pytest.approx(100.4, abs=0.01)]
    assert last["prices"][-1] == [40, 100.0]


def test_an_update_never_contains_a_price_from_the_future():
    _, grid = grid_of()
    run = nf.NseForecaster(grid, 3, StubModel())
    for minute in range(375):
        update = run.update(minute)
        assert max(point[0] for point in update["prices"]) == minute


def test_trained_model_gives_sane_answers_on_the_first_day_of_a_file():
    model = nf.load_model()
    assert model is not None, "the trained model file is missing"
    _, grid = grid_of(days=1)
    run = nf.NseForecaster(grid, 0, model)
    for minute in range(101):
        update = run.update(minute)
    assert 0 < update["move_probability"] < 1
    assert update["low"] <= grid[0, 100] <= update["high"]
    assert 0.0005 < (update["high"] - update["low"]) / grid[0, 100] < 0.03


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(api_main, "_historical_datasets", {})
    with TestClient(api_main.app) as test_client:
        yield test_client
        test_client.post("/api/simulation/stop")


def upload(client, body):
    return client.post("/api/historical/import?filename=Quote-NSE-TCS.csv", content=body.encode()).json()


def test_import_lists_the_days_a_minute_file_can_replay(client):
    info = upload(client, minute_csv(days=3))
    assert info["days"] == [{"date": f"2026-12-{day}", "minutes": 375} for day in (14, 15, 16)]
    assert upload(client, "DATE,CLOSE\n19-Nov-2026,100\n20-Nov-2026,101\n")["days"] == []


def test_replaying_one_day_uses_that_days_prices_and_forecasts_it(client):
    info = upload(client, minute_csv(days=3))
    response = client.post("/api/sandbox/create", json={
        "historical_dataset_id": info["id"], "historical_day": "2026-12-15", "speed": 0.1, "seed": 1})
    assert response.status_code == 200, response.text
    assert response.json()["historical_points"] == 375
    _, grid = nf.session_grid(api_main._historical_datasets[info["id"]].points)
    np.testing.assert_allclose(api_main.simulator.historical_prices, grid[1])
    assert api_main.nse_forecaster is not None


def test_unknown_day_is_refused_and_leaves_the_running_simulation_alone(client):
    info = upload(client, minute_csv(days=2))
    client.post("/api/sandbox/create", json={"speed": 0.1})
    running = api_main.simulator
    response = client.post("/api/sandbox/create", json={
        "historical_dataset_id": info["id"], "historical_day": "2026-01-01"})
    assert response.status_code == 404
    assert api_main.simulator is running and running.running


def test_runs_without_a_replayed_day_have_no_forecast(client):
    info = upload(client, minute_csv(days=2))
    client.post("/api/sandbox/create", json={"historical_dataset_id": info["id"], "historical_day": "2026-12-14", "speed": 0.1})
    client.post("/api/sandbox/create", json={"speed": 0.1})
    assert api_main.nse_forecaster is None
    with client.websocket_connect("/ws") as socket:
        update = socket.receive_json()
    assert update["nse_forecast"] is None and update["replay"] is None


def test_live_feed_and_report_carry_the_forecast(client):
    info = upload(client, minute_csv(days=2))
    client.post("/api/sandbox/create", json={
        "historical_dataset_id": info["id"], "historical_day": "2026-12-15", "speed": 20})
    with client.websocket_connect("/ws") as socket:
        update = socket.receive_json()
        while update["nse_forecast"]["status"] != "live":
            update = socket.receive_json()
    assert update["replay"] == {"symbol": "TCS", "date": "2026-12-15"} and update["venue"] == "NSE"
    assert update["nse_forecast"]["minute"] == update["step"]
    client.post("/api/simulation/stop")
    report = client.get("/api/simulation/report").json()
    assert report["run_config"]["replay"] == {"symbol": "TCS", "date": "2026-12-15"}
    assert set(report["nse_forecast"]) == {"horizon_minutes", "ranges", "inside", "raised", "raised_sharp", "sharp_moves"}


def pdf_text(report, tmp_path):
    """Every string the report draws, by reading the page streams back."""
    import re
    import subprocess
    from backend.src.report_pdf import build_simulation_pdf

    pdf = build_simulation_pdf(report)
    assert len(re.findall(rb"/Type /Page\b", pdf)) == 3
    (tmp_path / "r.pdf").write_bytes(pdf)
    return subprocess.run(["pdftotext", "-layout", tmp_path / "r.pdf", "-"], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def replay_report():
    return {
        "run_config": {"scenario": "normal", "preset": "balanced", "seed": 3, "elapsed_seconds": 374, "agent_count": 80,
                       "replay": {"symbol": "RELIANCE", "date": "2026-12-22"}},
        "generated_at": "2026-12-23T09:41:15+05:30",
        "price_path": [{"timestamp": float(t), "price": 1500 + t % 9, "spread": 0.05, "depth": 9000 - t} for t in range(1, 375)],
        "order_flow": {"summary": {}, "trades": []},
        "agent_metrics": {"a": {"agent_type": "HFT", "total_pnl": -120, "num_trades": 3, "position": 5}},
        "validation_metrics": {"spread_mean": 0.05},
        "warning_timeline": [{"timestamp": 60.0, "until": 62.0, "detector": "liquidity_stress", "warning_level": "critical", "stress_score": 0.7}],
        "nse_forecast": {"horizon_minutes": 15, "ranges": 315, "inside": 258, "raised": 20, "raised_sharp": 4, "sharp_moves": 6},
    }


needs_pdftotext = pytest.mark.skipif(__import__("shutil").which("pdftotext") is None, reason="needs pdftotext")


@needs_pdftotext
def test_pdf_of_a_replayed_day_uses_the_nse_clock_rupees_and_the_forecast_score(replay_report, tmp_path):
    text = " ".join(pdf_text(replay_report, tmp_path).split())
    assert "RELIANCE" in text and "22 December 2026" in text
    assert "10:15:00" in text and "10:17:59" in text  # minute 60 of the session, to the end of minute 62
    assert "6 h 14 min" in text
    assert "258 of 315" in text and "82%" in text
    assert "$" not in text and "dollars" not in text and "\u2212Rs 120" in text


@needs_pdftotext
def test_pdf_of_an_ordinary_run_is_unchanged_by_replay_support(replay_report, tmp_path):
    del replay_report["run_config"]["replay"], replay_report["nse_forecast"]
    text = pdf_text(replay_report, tmp_path)
    assert "09:31:00" in text and "\u2212$120" in text and "NSE" not in text


def replayed(symbol_seed=1, steps=200):
    """Balanced agents around minute-sized price moves of a ₹1,500 stock: dozens of ticks per step."""
    from backend.src.market.oracle import OracleConfig
    from backend.src.market.simulator import MarketSimulator, create_sandbox_agents

    _, grid = grid_of(days=1, seed=symbol_seed)
    prices = grid[0, :steps + 1].tolist()
    simulator = MarketSimulator(
        create_sandbox_agents("balanced", seed=symbol_seed), initial_price=prices[0], duration_seconds=steps,
        oracle_config=OracleConfig(r_bar=prices[0], kappa=0.001, sigma_s=prices[0] * 0.20 / math.sqrt(252 * 390 * 60)),
        seed=symbol_seed, historical_prices=prices,
    )
    simulator.running = True
    return simulator, prices


def test_order_book_moves_with_the_replayed_price():
    simulator, prices = replayed()
    depths, gaps = [], []
    for minute in range(1, 150):
        state = simulator.step()
        assert state["current_price"] == pytest.approx(prices[minute])
        depths.append(state["total_depth"])
        gaps.append(abs(state["mid_price"] - prices[minute]))
        assert state["best_bid"] < state["best_ask"]
    assert np.median(depths) > 3_000  # a simulated session holds about 9,000; a stranded book held about 450
    assert np.median(gaps) <= 0.02 and max(gaps) <= 0.05


def test_a_calm_replayed_day_is_not_reported_as_a_liquidity_crisis():
    from backend.src.prediction.liquidity_shock import LiquidityShockPredictor

    simulator, _ = replayed()
    predictor = LiquidityShockPredictor(warmup_observations=60)
    levels = [predictor.predict(simulator.step())["warning_level"] for _ in range(195)]
    assert np.mean([level in ("warning", "critical") for level in levels[60:]]) < 0.2


def test_fair_value_follows_the_replayed_price():
    simulator, prices = replayed()
    for _ in range(190):
        simulator.step()
    mispricing = simulator.oracle.get_mispricing(simulator.current_price)
    assert abs(mispricing["mispricing_pct"]) < 0.5
