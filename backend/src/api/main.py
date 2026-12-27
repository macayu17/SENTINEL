"""FastAPI application — REST endpoints and WebSocket for SENTINEL."""

from datetime import datetime
from math import sqrt
from typing import Optional
import asyncio
import secrets
import time

import numpy as np
from pydantic import BaseModel
from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware

from .websocket import ConnectionManager
from ..market.simulator import MarketSimulator, get_sandbox_presets, create_sandbox_agents
from ..market.oracle import OracleConfig
from ..market.latency_model import LatencyConfig, LatencyMode
from ..market.scenario import get_scenario_config, list_scenarios
from ..data.historical import HistoricalDataset, parse_nse_csv
from ..prediction.liquidity_shock import LiquidityShockPredictor
from ..prediction.large_order import LargeOrderDetector
from ..prediction.nse_forecast import NseForecaster, load_model
from ..utils.logger import get_logger
from ..utils.config import config
from ..report_pdf import build_simulation_pdf

logger = get_logger("api")

simulator: Optional[MarketSimulator] = None
liquidity_predictor = LiquidityShockPredictor(warmup_observations=60)
large_order_detector = LargeOrderDetector()
nse_forecaster: Optional[NseForecaster] = None  # only while replaying one NSE day
manager = ConnectionManager()

_sim_task: Optional[asyncio.Task] = None
_warning_timeline: list[dict] = []
_warning_states: dict[str, tuple] = {}
_last_simulation_report: Optional[dict] = None
_historical_datasets: dict[str, HistoricalDataset] = {}

_clock = time.perf_counter
PAUSED_REFRESH_SECONDS = 0.25  # viewers reconnect after three silent seconds
MAX_WARNING_EVENTS = 500
MAX_HISTORICAL_CSV_BYTES = 2 * 1024 * 1024
MAX_HISTORICAL_DATASETS = 20
AGENT_METRIC_FIELDS = (
    "total_pnl",
    "realized_pnl",
    "unrealized_pnl",
    "halted",
    "agent_type",
    "position",
    "num_trades",
)

app = FastAPI(
    title="SENTINEL API",
    description="Smart Early-warning Network for Trading, Institutional orders, and Liquidity Events",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _clamp_simulation_speed(speed: float) -> float:
    return max(0.1, min(20.0, float(speed)))


# ── Run lifecycle ───────────────────────────────────────────────────────────


def _reset_run_tracking() -> None:
    global _warning_timeline, _warning_states
    liquidity_predictor.reset()
    _warning_timeline = []
    _warning_states = {}


def _stop_running_simulation() -> None:
    global _sim_task
    if simulator is not None:
        simulator.stop()
    if _sim_task is not None:
        _sim_task.cancel()
        _sim_task = None


def _finalize_report(sim: MarketSimulator) -> None:
    """Freeze the finished run into the session report served by /report and /report.pdf."""
    global _last_simulation_report
    _last_simulation_report = {
        **sim.get_export_snapshot(_warning_timeline),
        "status": "completed",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "nse_forecast": nse_forecaster.report() if nse_forecaster else None,
    }


def _record_warning_event(event: dict) -> None:
    _warning_timeline.append(event)
    del _warning_timeline[:-MAX_WARNING_EVENTS]


def _record_step_warnings(
    *,
    state: dict,
    liquidity_prediction: Optional[dict],
    large_order_detection: Optional[dict],
) -> None:
    """Log detector transitions, not every tick a detector stays raised."""
    scenario_name = state.get("scenario", {}).get("name")
    timestamp = state.get("current_time", 0.0)

    liquidity_level = liquidity_prediction.get("warning_level") if liquidity_prediction else None
    if liquidity_level not in (None, "safe"):
        signature = (liquidity_level, scenario_name)
        score = liquidity_prediction.get("stress_score") or 0.0
        raised, event = _warning_states.get("liquidity_stress", (None, {}))
        if raised != signature:
            event = {
                "timestamp": timestamp,
                "detector": "liquidity_stress",
                "warning_level": liquidity_level,
                "probability": liquidity_prediction.get("probability"),
                "stress_score": liquidity_prediction.get("stress_score"),
                "health_score": liquidity_prediction.get("health_score"),
                "peak_score": score,
                "peak_time": timestamp,
                "scenario": scenario_name,
            }
            _record_warning_event(event)
            _warning_states["liquidity_stress"] = (signature, event)
        event["until"] = timestamp  # the last second it stayed at this level
        if score > event["peak_score"]:
            event.update(peak_score=score, peak_time=timestamp)
    else:
        _warning_states.pop("liquidity_stress", None)

    if large_order_detection:
        signature = (
            large_order_detection.get("side"),
            large_order_detection.get("price"),
            large_order_detection.get("estimated_size"),
        )
        if _warning_states.get("visible_liquidity") != signature:
            _record_warning_event({
                "timestamp": timestamp,
                "detector": "visible_liquidity",
                "pattern": large_order_detection.get("pattern"),
                "side": large_order_detection.get("side"),
                "confidence": large_order_detection.get("confidence"),
                "estimated_size": large_order_detection.get("estimated_size"),
                "scenario": scenario_name,
            })
            _warning_states["visible_liquidity"] = signature
    else:
        _warning_states.pop("visible_liquidity", None)


# ── REST Endpoints ──────────────────────────────────────────────────────────


@app.get("/api/health")
async def health_check():
    return {
        "status": "healthy",
        "simulation_active": simulator is not None and simulator.running,
        "connected_clients": manager.client_count,
        "engine": "SENTINEL",
    }


@app.post("/api/simulation/stop")
async def stop_simulation():
    _stop_running_simulation()
    if simulator is not None:
        _finalize_report(simulator)
    _reset_run_tracking()
    return {"status": "stopped", "report_available": _last_simulation_report is not None}


@app.get("/api/simulation/export")
async def export_simulation_run():
    if simulator is None:
        raise HTTPException(status_code=409, detail="No active simulation")
    return simulator.get_export_snapshot(_warning_timeline)


def _require_report() -> dict:
    if _last_simulation_report is None:
        raise HTTPException(status_code=409, detail="No completed simulation report")
    return _last_simulation_report


@app.get("/api/simulation/report")
async def get_simulation_report():
    return _require_report()


@app.get("/api/simulation/report.pdf")
async def download_simulation_report_pdf():
    return Response(
        content=build_simulation_pdf(_require_report()),
        media_type="application/pdf",
        headers={"Content-Disposition": "attachment; filename=sentinel-simulation-report.pdf"},
    )


# ── Sandbox Endpoints ──────────────────────────────────────────────────────


@app.get("/api/sandbox/presets")
async def list_sandbox_presets():
    return get_sandbox_presets()


@app.get("/api/sandbox/scenarios")
async def list_sandbox_scenarios():
    return {"scenarios": list_scenarios()}


@app.get("/api/historical/datasets")
async def list_historical_datasets():
    return {"datasets": [_dataset_info(item) for item in _historical_datasets.values()]}


def _dataset_info(dataset: HistoricalDataset) -> dict:
    days, grid = dataset.sessions
    return {"id": dataset.dataset_id, "filename": dataset.filename, "symbol": dataset.symbol,
            "points": len(dataset.points), "start": dataset.start, "end": dataset.end,
            "initial_price": dataset.points[0].price,
            "days": [{"date": day, "minutes": int(np.isfinite(prices).sum())} for day, prices in zip(days, grid)]}


@app.post("/api/historical/import")
async def import_historical_csv(request: Request, filename: str = "historical.csv"):
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_HISTORICAL_CSV_BYTES:
            raise HTTPException(status_code=413, detail="CSV is too large. The limit is 2 MB.")
    try:
        dataset_id = secrets.token_hex(8)
        # Off the event loop, so a slow parse cannot stall the running simulation.
        dataset = await run_in_threadpool(
            parse_nse_csv, body.decode("utf-8-sig"), filename=filename, dataset_id=dataset_id
        )
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    _historical_datasets[dataset_id] = dataset
    while len(_historical_datasets) > MAX_HISTORICAL_DATASETS:
        del _historical_datasets[next(iter(_historical_datasets))]
    return await run_in_threadpool(_dataset_info, dataset)


class SandboxCreateRequest(BaseModel):
    preset: str = "balanced"
    initial_price: float = 100.0
    oracle_enabled: bool = False  # grants Informed agents a view of the hidden fundamental
    latency_mode: str = "deterministic"
    speed: float = 1.0
    scenario: str = "normal"
    seed: Optional[int] = None
    historical_dataset_id: Optional[str] = None
    historical_day: Optional[str] = None  # replay one day of a minute file, with the NSE forecast


@app.post("/api/sandbox/create")
async def create_sandbox(request: SandboxCreateRequest):
    global simulator, _sim_task, _last_simulation_report, nse_forecaster

    # Checked first, so a refused request never stops the session that is already running.
    historical = _historical_datasets.get(request.historical_dataset_id) if request.historical_dataset_id else None
    if request.historical_dataset_id and historical is None:
        raise HTTPException(status_code=404, detail="Historical dataset not found")
    replay_prices = [point.price for point in historical.points] if historical else None
    replay, forecaster = None, None
    if request.historical_day:
        days, grid = historical.sessions if historical else ([], None)
        if request.historical_day not in days:
            raise HTTPException(status_code=404, detail="That trading day is not in the file")
        day = days.index(request.historical_day)
        replay_prices = grid[day][np.isfinite(grid[day])].tolist()
        replay = {"symbol": historical.symbol, "date": request.historical_day}
        model = load_model()
        forecaster = NseForecaster(grid, day, model) if model else None

    _stop_running_simulation()
    _reset_run_tracking()

    scenario = get_scenario_config(request.scenario)
    run_seed = request.seed if request.seed is not None else secrets.randbits(32)
    run_speed = _clamp_simulation_speed(request.speed)
    agents = create_sandbox_agents(request.preset, scenario=scenario, seed=run_seed)
    effective_initial_price = replay_prices[0] if replay_prices else request.initial_price

    # 20% annualized fundamental volatility per simulated second. Microstructure noise and
    # news jumps add the rest; this lands realized 1 s volatility in the 13-20% band of
    # the NASDAQ LOBSTER sample days, with matching fat tails.
    base_sigma = effective_initial_price * 0.20 / sqrt(252 * 390 * 60)
    oracle_cfg = OracleConfig(
        r_bar=effective_initial_price,
        kappa=0.001,
        sigma_s=base_sigma * scenario.oracle_sigma_multiplier,
    )
    latency_mode = LatencyMode.__members__.get(request.latency_mode.upper(), LatencyMode.DETERMINISTIC)

    simulator = MarketSimulator(
        agents,
        initial_price=effective_initial_price,
        duration_seconds=(len(replay_prices) - 1 if replay_prices else config.simulation_duration),
        oracle_config=oracle_cfg,
        latency_config=LatencyConfig(mode=latency_mode),
        speed_multiplier=run_speed,
        scenario=scenario,
        informed_oracle_access=request.oracle_enabled,
        preset=request.preset,
        seed=run_seed,
        historical_prices=replay_prices,
        historical_dataset_id=historical.dataset_id if historical else None,
        replay=replay,
        **({"venue": "NSE"} if replay else {}),
    )
    nse_forecaster = forecaster
    _last_simulation_report = None
    _sim_task = asyncio.create_task(_run_simulation_loop(simulator))
    return {"status": "started", "preset": request.preset, "agents": len(agents),
            "oracle_enabled": request.oracle_enabled, "speed": run_speed,
            "scenario": scenario.name, "seed": run_seed,
            "historical_dataset_id": historical.dataset_id if historical else None,
            "historical_points": len(replay_prices) if replay_prices else 0}


class SpeedRequest(BaseModel):
    speed: float


@app.put("/api/sandbox/speed")
async def set_sandbox_speed(request: SpeedRequest):
    if simulator is None:
        raise HTTPException(status_code=409, detail="No active simulation")
    simulator.speed_multiplier = _clamp_simulation_speed(request.speed)
    return {"speed": simulator.speed_multiplier}


class PauseRequest(BaseModel):
    paused: bool


@app.put("/api/sandbox/pause")
async def set_sandbox_pause(request: PauseRequest):
    if simulator is None or not simulator.running:
        raise HTTPException(status_code=409, detail="No active simulation")
    simulator.paused = request.paused
    return {"paused": simulator.paused}


# ── WebSocket ───────────────────────────────────────────────────────────────


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()  # a viewer only ever says it received an update
            manager.confirm(websocket)
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(websocket)


# ── Simulation Loop ─────────────────────────────────────────────────────────


def _build_market_update(
    *,
    state: dict,
    liquidity_prediction: Optional[dict],
    large_order_detection: Optional[dict],
    agent_metrics: dict,
    active_simulator: MarketSimulator,
    nse_forecast: Optional[dict] = None,
) -> dict:
    update = {
        "type": "market_update",
        "timestamp": state["current_time"],
        "price": state["current_price"],
        "spread": state["spread"],
        "depth": state["total_depth"],
        "order_book": {"bids": state["bid_levels"], "asks": state["ask_levels"]},
        "liquidity_prediction": liquidity_prediction,
        "large_order_detection": large_order_detection,
        "nse_forecast": nse_forecast,
        "replay": active_simulator.replay,
        "agent_metrics": agent_metrics,
        "step": state["step"],
        "volatility": active_simulator.realized_volatility(),
        "speed": active_simulator.speed_multiplier,
        "paused": active_simulator.paused,
        "session_phase": state["session_phase"],
        "activity_multiplier": state["activity_multiplier"],
        "scenario": state["scenario"],
        "venue": state["venue"],
        "latency_mode": active_simulator.latency_model.config.mode.name,
        "events": active_simulator.get_recent_events(limit=20),
        "order_flow": active_simulator.get_order_flow_summary(),
        "recent_orders": active_simulator.get_recent_orders(limit=20),
    }
    if "oracle" in state:
        update["oracle"] = state["oracle"]
    return update


async def _run_simulation_loop(sim: MarketSimulator) -> None:
    """Step `sim` in real time, broadcasting each state until it finishes or is stopped."""
    global _sim_task
    sim.running = True
    logger.info("Simulation loop started")
    due = _clock()
    update = None
    try:
        while sim.running and sim.current_time < sim.duration_seconds:
            if sim.paused and update:
                await manager.broadcast({**update, "paused": True})
                await asyncio.sleep(PAUSED_REFRESH_SECONDS)
                due = _clock()
                continue
            state = sim.step()
            liquidity_prediction = liquidity_predictor.predict(state)
            large_order_detection = large_order_detector.detect(state)
            nse_forecast = nse_forecaster.update(sim.step_count) if nse_forecaster else None
            _record_step_warnings(
                state=state,
                liquidity_prediction=liquidity_prediction,
                large_order_detection=large_order_detection,
            )
            if manager.client_count or sim.paused:
                agent_metrics = {
                    agent.agent_id: {
                        field: value
                        for field, value in agent.get_metrics(sim.current_price).items()
                        if field in AGENT_METRIC_FIELDS
                    }
                    for agent in sim.agents
                }
                update = _build_market_update(
                    state=state,
                    liquidity_prediction=liquidity_prediction,
                    large_order_detection=large_order_detection,
                    agent_metrics=agent_metrics,
                    active_simulator=sim,
                    nse_forecast=nse_forecast,
                )
                await manager.broadcast(update)
            # Wait for the next step's due time, so a slow step does not stretch the clock.
            # A run that cannot keep up may recover one step, never sprint through a backlog.
            interval = 0.1 / _clamp_simulation_speed(sim.speed_multiplier)
            due = max(due + interval, _clock() - interval)
            await asyncio.sleep(max(0.001, due - _clock()))

        if sim.running:  # reached the session close on its own
            _finalize_report(sim)
            _sim_task = None
    except asyncio.CancelledError:
        logger.info("Simulation loop cancelled")
    except Exception:
        logger.exception("Simulation loop error")
    finally:
        sim.running = False
        logger.info("Simulation loop ended")


try:  # Optional routes that exist only on a developer machine.
    from .local_routes import router as _local_router
except ImportError:
    pass
else:
    app.include_router(_local_router)
