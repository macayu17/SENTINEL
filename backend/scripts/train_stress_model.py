#!/usr/bin/env python3
"""Train the liquidity-stress model on real NSE and NASDAQ order books plus simulator runs.

    python backend/scripts/train_stress_model.py --lobster DIR --nse DIR --cache DIR

- label: within 60 s, the spread stays at 2.5x normal or depth at 40% of it for 3 s in a row;
- 34 scale-free inputs from the shared LiquidityFeatureTracker, one reading a second;
- one LightGBM; NSE, NASDAQ and the simulator each carry a third of the weight;
- probabilities calibrated on simulator runs the model did not see, since that is where it runs.

The report holds scores on data the model never saw: later NSE days, NSE stocks left out of
training, each NASDAQ stock scored by a model trained without it, and fresh simulator runs.
Recorded books stay outside the repository. Simulator runs are the slow part, so they are kept
in the cache folder and reused.
"""

from __future__ import annotations

import argparse
import json
from math import sqrt
from multiprocessing import Pool
from pathlib import Path
import pickle

import numpy as np

try:
    from _path_setup import BACKEND_ROOT, add_repo_root_to_path
except ModuleNotFoundError:
    from backend.scripts._path_setup import BACKEND_ROOT, add_repo_root_to_path

add_repo_root_to_path()

from backend.src.data.upstox_depth import read_recording, second_by_second  # noqa: E402
from backend.src.prediction.liquidity_features import FEATURE_NAMES, SHOCK_DEPTH, SHOCK_SPREAD, BookObservation, observation_from_state  # noqa: E402
from backend.src.prediction.lobster_training import build_samples, grid_observations, load_day  # noqa: E402

PARAMS = {
    "objective": "binary", "learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 1_500,
    "bagging_fraction": 0.7, "bagging_freq": 1, "feature_fraction": 0.6, "lambda_l2": 100.0,
    "verbose": -1, "seed": 0, "num_threads": 6,
}
ROUNDS = 250
EVERY = 3  # neighbouring seconds are near copies: keep one reading in three
MIN_EVAL_POSITIVES = 20
SPREAD, DEPTH, NEAR_SHARE = (FEATURE_NAMES.index(name) for name in ("spread_ratio", "depth_ratio", "near_share"))

NSE_TEST_FROM = "2026-08-20"  # recordings from this day on are never trained on
NSE_STOCKS = 160
SCENARIOS = ("normal", "liquidity_shock", "volatility_spike", "market_open", "spoofing_stress", "close_auction", "institutional_execution")
#: (kind, preset, first seed, repeats): full-length sessions as the website runs them, one-hour
#: sessions that reach the close, and replays of a day of minute prices.
SIM_TRAIN = [
    ("live", "balanced", 100_000, 2), ("live", "institutional", 100_100, 2), ("live", "stress_test", 400_000, 1), ("live", "minimal", 400_100, 1),
    ("full", "balanced", 200_000, 1), ("full", "institutional", 200_100, 1), ("replay", "balanced", 300_000, 4), ("replay", "institutional", 300_100, 4),
]
SIM_TEST = [
    ("live", "balanced", 900_000, 1), ("live", "institutional", 920_000, 1), ("live", "stress_test", 950_000, 1), ("live", "minimal", 950_100, 1),
    ("full", "balanced", 940_000, 1), ("full", "institutional", 940_100, 1), ("replay", "balanced", 930_000, 2), ("replay", "institutional", 930_100, 2),
]
Samples = tuple[np.ndarray, np.ndarray]


def samples(observations: list[BookObservation]) -> Samples:
    X, y = build_samples(observations)
    return X[::EVERY].astype(np.float32), y[::EVERY]


# --- simulator -------------------------------------------------------------------------------

def minute_prices(seed: int) -> list[float]:
    """A made-up day of one-minute prices that moves like a large NSE stock, about 20% a year."""
    rng = np.random.default_rng(seed)
    steps = rng.standard_t(4, 374) / sqrt(2) * 0.20 / sqrt(252 * 375)
    return np.round(rng.uniform(150, 4_000) * np.exp(np.concatenate([[0.0], np.cumsum(steps)])), 2).tolist()


def run_simulator(kind: str, preset: str, scenario_name: str, seed: int) -> list[BookObservation]:
    from backend.src.market.latency_model import LatencyConfig, LatencyMode
    from backend.src.market.oracle import OracleConfig
    from backend.src.market.scenario import get_scenario_config
    from backend.src.market.simulator import MarketSimulator, create_sandbox_agents

    scenario = get_scenario_config(scenario_name)
    prices = minute_prices(seed) if kind == "replay" else None
    start = prices[0] if prices else 100.0
    duration, steps = {"live": (23_400, 4_000), "full": (3_600, 3_600), "replay": (374, 374)}[kind]
    sim = MarketSimulator(
        create_sandbox_agents(preset, scenario=scenario, seed=seed), initial_price=start,
        duration_seconds=duration, seed=seed, scenario=scenario, preset=preset, historical_prices=prices,
        oracle_config=OracleConfig(r_bar=start, kappa=0.001, sigma_s=start * 0.20 / sqrt(252 * 390 * 60) * scenario.oracle_sigma_multiplier),
        informed_oracle_access=preset != "minimal",
        latency_config=LatencyConfig(mode=LatencyMode.CUBIC if preset in ("institutional", "stress_test") else LatencyMode.DETERMINISTIC),
    )
    sim.running = True
    states = (sim.step() for _ in range(steps))
    return [observation_from_state(state) for state in states if state["session_phase"] != "PREOPEN"]


def simulator_job(job: tuple[Path, str, str, str, int]) -> tuple[str, Samples]:
    cache, kind, preset, scenario, seed = job
    path = cache / f"sim-{kind}-{scenario}-{preset}-{seed}.pkl"
    if not path.exists():
        path.write_bytes(pickle.dumps(run_simulator(kind, preset, scenario, seed)))
    return f"{kind}/{scenario}/{preset}/{seed}", samples(pickle.loads(path.read_bytes()))


def simulator_jobs(plan: list[tuple[str, str, int, int]], cache: Path) -> list:
    return [(cache, kind, preset, scenario, seed + 1_000 * repeat + i)
            for kind, preset, seed, repeats in plan for repeat in range(repeats) for i, scenario in enumerate(SCENARIOS)]


# --- real order books ------------------------------------------------------------------------

def nasdaq_job(path: Path) -> tuple[str, Samples]:
    book, messages = load_day(path, Path(str(path).replace("_orderbook_", "_message_")))
    return path.name.split("_")[0], samples(grid_observations(book, messages))


def nse_convert_job(job: tuple[Path, Path]) -> None:
    source, target = job
    if not target.exists():
        np.savez(target, **{symbol: rows for symbol, rows in read_recording(source).items() if len(rows) >= 60})


def nse_profile_job(path: Path) -> dict[str, tuple[float, ...]]:
    """Per stock: seconds recorded, updates a second, and how often spread and depth leave normal."""
    out = {}
    with np.load(path) as books:
        for symbol in books.files:
            rows = books[symbol]
            seconds = rows[-1, 0] - rows[0, 0]
            rate = len(np.unique(rows[:, 0])) / max(1.0, seconds)
            book = second_by_second(rows) if seconds >= 200 and rate >= 0.15 else []
            if len(book) >= 200:
                spread = np.array([o.spread / o.mid for o in book])
                depth = np.array([o.bid_depth + o.ask_depth for o in book])
                out[symbol] = (len(book), rate, np.mean(spread >= SHOCK_SPREAD * np.median(spread)), np.mean(depth <= SHOCK_DEPTH * np.median(depth)))
    return out


def steady_stocks(profiles: list[dict[str, tuple[float, ...]]]) -> list[str]:
    """The most often updated stocks whose spread and depth have a normal to depart from."""
    merged: dict[str, list] = {}
    for profile in profiles:
        for symbol, values in profile.items():
            merged.setdefault(symbol, []).append(values)
    chosen = []
    for symbol, rows in merged.items():
        table = np.array(rows)
        rate, wide, thin = np.average(table[:, 1:], axis=0, weights=table[:, 0])
        if table[:, 0].sum() > 6_000 and wide <= 0.04 and thin <= 0.06:
            chosen.append((-rate, symbol))
    return [symbol for _, symbol in sorted(chosen)[:NSE_STOCKS]]


def nse_job(job: tuple[Path, list[str]]) -> list[tuple[str, str, Samples]]:
    path, symbols = job
    out = []
    with np.load(path) as books:
        for symbol in set(symbols) & set(books.files):
            X, y = samples(second_by_second(books[symbol]))
            if len(y):
                X[:, NEAR_SHARE] = np.nan  # NSE shows five levels, so a top-three share means something else
                out.append((path.stem, symbol, (X, y)))
    return out


# --- fitting and scoring ---------------------------------------------------------------------

def fit(*groups: list[Samples]):
    """One model; every group carries the same total weight, however many rows it has."""
    import lightgbm as lgb

    rows = [part for group in groups for part in group]
    sizes = [sum(len(y) for _, y in group) for group in groups]
    weight = np.concatenate([np.full(size, sum(sizes) / len(sizes) / size) for size in sizes])
    data = lgb.Dataset(np.vstack([X for X, _ in rows]), np.concatenate([y for _, y in rows]), weight=weight)
    return lgb.train(PARAMS, data, num_boost_round=ROUNDS)


def rule_score(X: np.ndarray) -> np.ndarray:
    """No-learning baseline: distance of spread and depth from their shock thresholds."""
    return np.maximum(X[:, SPREAD] / SHOCK_SPREAD, SHOCK_DEPTH / np.maximum(X[:, DEPTH], 1e-3))


def scores(parts: list[Samples], predict) -> dict:
    from sklearn.metrics import average_precision_score, roc_auc_score

    def auc(y, p):
        return float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else float("nan")

    predictions = [predict(X) for X, _ in parts]
    X, y, p = np.vstack([X for X, _ in parts]), np.concatenate([y for _, y in parts]), np.concatenate(predictions)
    calm = (X[:, SPREAD] < SHOCK_SPREAD) & (X[:, DEPTH] > SHOCK_DEPTH)
    inside = [auc(y_, p_) for (_, y_), p_ in zip(parts, predictions) if MIN_EVAL_POSITIVES <= y_.sum() <= len(y_) - MIN_EVAL_POSITIVES]
    return {
        "roc_auc": round(auc(y, p), 4),
        # Only moments that are still calm: can it see a shock before it starts?
        "roc_auc_before_it_starts": round(auc(y[calm], p[calm]), 4),
        # Average over single recordings: does it know when, not only which market is fragile?
        "roc_auc_inside_one_recording": round(float(np.mean(inside)), 4) if inside else None,
        "average_precision": round(float(average_precision_score(y, p)), 4),
        "positive_rate": round(float(y.mean()), 4), "readings": len(y), "recordings": len(parts),
    }


def compare(parts: list[Samples], predict) -> dict:
    return {"model": scores(parts, predict), "rule_baseline": scores(parts, rule_score)}


def main() -> int:
    from sklearn.isotonic import IsotonicRegression

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--lobster", type=Path, required=True, help="folder of LOBSTER orderbook and message files")
    parser.add_argument("--nse", type=Path, required=True, help="folder of recorded books: DATE/upstox_full_HH.jsonl.gz")
    parser.add_argument("--cache", type=Path, required=True, help="folder for converted books and simulator runs")
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--output", type=Path, default=BACKEND_ROOT / "models" / "candidates" / "liquidity_stress_model.pkl")
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)

    recordings = [(path, args.cache / f"{path.parent.name}-{path.name[12:14]}.npz") for path in sorted(args.nse.glob("*/upstox_full_*.jsonl.gz"))]
    with Pool(args.workers) as pool:
        nasdaq = dict(pool.map(nasdaq_job, sorted(args.lobster.glob("*_orderbook_*.csv")), chunksize=1))
        print("[data] NASDAQ", {symbol: len(y) for symbol, (_, y) in nasdaq.items()}, flush=True)
        pool.map(nse_convert_job, recordings, chunksize=1)
        files = [target for _, target in recordings]
        stocks = steady_stocks(pool.map(nse_profile_job, [f for f in files if f.stem < NSE_TEST_FROM], chunksize=1))
        unseen = set(sorted(stocks)[::4])
        nse = [row for rows in pool.imap(nse_job, [(f, stocks[i::4]) for f in files for i in range(4)]) for row in rows]
        print(f"[data] NSE {len(stocks)} stocks, {len(nse)} recordings, {sum(len(y) for _, _, (_, y) in nse)} readings", flush=True)
        sim_train = [part for _, part in pool.imap(simulator_job, simulator_jobs(SIM_TRAIN, args.cache))]
        sim_test = dict(pool.imap(simulator_job, simulator_jobs(SIM_TEST, args.cache)))
        print(f"[data] simulator {len(sim_train)} training runs, {len(sim_test)} test runs", flush=True)

    nse_train = [part for day, symbol, part in nse if day < NSE_TEST_FROM and symbol not in unseen]
    nse_later = [part for day, symbol, part in nse if day >= NSE_TEST_FROM and symbol not in unseen]
    nse_unseen = [part for day, symbol, part in nse if day >= NSE_TEST_FROM and symbol in unseen]
    real = list(nasdaq.values())
    booster = fit(nse_train, real, sim_train)

    # Calibration: every simulator run is scored by a model trained without it.
    folds = 4
    raw, truth = [], []
    for fold in range(folds):
        without = fit(nse_train, real, [part for i, part in enumerate(sim_train) if i % folds != fold])
        for X, y in sim_train[fold::folds]:
            raw.append(without.predict(X))
            truth.append(y)
    isotonic = IsotonicRegression(out_of_bounds="clip", y_min=0.0, y_max=1.0).fit(np.concatenate(raw), np.concatenate(truth))
    calibrated = lambda X: isotonic.predict(booster.predict(X))

    held_out_nasdaq = {}
    for symbol, part in nasdaq.items():
        if part[1].sum() >= MIN_EVAL_POSITIVES:
            others = [other for name, other in nasdaq.items() if name != symbol]
            held_out_nasdaq[symbol] = compare([part], fit(nse_train, others, sim_train).predict)
    said = np.concatenate([calibrated(X) for X, _ in sim_test.values()])
    happened = np.concatenate([y for _, y in sim_test.values()])
    band = np.digitize(said, [0.05, 0.2, 0.4, 0.6])

    report = {
        "artifact_type": "liquidity_stress",
        "label_definition": f"within the next 60 s, for 3 s in a row: spread >= {SHOCK_SPREAD}x its 5 minute median, or visible depth <= {SHOCK_DEPTH:.0%} of it",
        "trained_on": {
            "nse": {"stocks": len(stocks) - len(unseen), "recordings": sorted(f.stem for f in files if f.stem < NSE_TEST_FROM), "readings": sum(len(y) for _, y in nse_train)},
            "nasdaq": {"stocks": sorted(nasdaq), "day": "2012-06-21", "readings": sum(len(y) for _, y in real)},
            "simulator": {"runs": len(sim_train), "readings": sum(len(y) for _, y in sim_train)},
        },
        "feature_names": list(FEATURE_NAMES),
        "model": {"library": "lightgbm", "rounds": ROUNDS, **{k: v for k, v in PARAMS.items() if k not in ("verbose", "num_threads")}},
        "results_on_unseen_data": {
            "nse_later_days": compare(nse_later, booster.predict),
            "nse_later_days_unseen_stocks": compare(nse_unseen, booster.predict),
            "nasdaq_stock_left_out": held_out_nasdaq,
            "simulator": compare(list(sim_test.values()), calibrated),
        },
        "calibration_on_unseen_simulator_runs": [
            {"said": round(float(said[band == b].mean()), 3), "happened": round(float(happened[band == b].mean()), 3), "readings": int((band == b).sum())}
            for b in range(5) if (band == b).any()
        ],
        "feature_importance_gain": dict(zip(FEATURE_NAMES, booster.feature_importance("gain").round(1).tolist())),
    }
    args.output.with_name(args.output.stem + "_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    knots = np.unique(isotonic.X_thresholds_)
    with args.output.open("wb") as output:
        pickle.dump({**report, "model": booster, "calibration": {"raw": knots.tolist(), "calibrated": isotonic.predict(knots).tolist()}}, output)
    print(json.dumps({k: report[k] for k in ("results_on_unseen_data", "calibration_on_unseen_simulator_runs")}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
