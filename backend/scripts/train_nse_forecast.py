"""Train the NSE 15-minute forecast and test it on months it never saw.

    python backend/scripts/train_nse_forecast.py --history DIR --recent DIR

Both folders hold one-minute CSVs with `datetime` and `close` columns: SYMBOL.csv in the
history folder, Quote-NSE-SYMBOL.csv in the recent one. Raw prices stay outside the repository.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from backend.src.prediction import nse_forecast as nf  # noqa: E402

TRAIN_SYMBOLS = "RELIANCE HDFCBANK ICICIBANK SBIN INFY TCS ITC AXISBANK LT BHARTIARTL HINDUNILVR MARUTI SUNPHARMA TATASTEEL NTPC".split()
#: Never trained on: shows whether the model works on a stock it has not met.
UNSEEN_SYMBOLS = "KOTAKBANK WIPRO TITAN ASIANPAINT ONGC BEL CIPLA M&M".split()
VALID_FROM, TEST_FROM, RECENT_FROM = "2025-07-01", "2026-01-01", "2026-11-01"
MINUTES = np.arange(nf.FIRST_MINUTE, nf.LAST_MINUTE + 1, 5)
PARAMS = dict(
    learning_rate=0.05, num_leaves=31, min_data_in_leaf=1000, feature_fraction=0.7,
    bagging_fraction=0.7, bagging_freq=1, lambda_l2=10, num_threads=4, verbose=-1, seed=0,
)


def load(job: tuple[str, Path]) -> dict[str, np.ndarray]:
    symbol, path = job
    with open(path, newline="", encoding="utf-8") as source:
        points = [SimpleNamespace(timestamp=row["datetime"].replace(" ", "T"), price=float(row["close"])) for row in csv.DictReader(source)]
    days, grid = nf.session_grid(points)
    full = np.isfinite(grid[:, nf.LAST_MINUTE + nf.HORIZON])  # drops part-recorded days
    days, grid = [day for day, keep in zip(days, full) if keep], grid[full]
    x = nf.features(grid)[:, MINUTES]
    ahead = np.stack([grid[:, MINUTES + step] for step in range(1, nf.HORIZON + 1)], axis=2)
    now = grid[:, MINUTES]
    return {
        "x": x.reshape(-1, x.shape[2]),
        "ret": (np.log(ahead[:, :, -1] / now) * 1e4).ravel(),
        "sharp": (np.abs(ahead / now[:, :, None] - 1).max(axis=2) >= nf.SHARP_MOVE).astype(int).ravel(),
        "day": np.repeat(days, len(MINUTES)),
        "symbol": np.repeat(symbol, now.size),
    }


def table(jobs: list[tuple[str, Path]]) -> dict[str, np.ndarray]:
    with ProcessPoolExecutor(4) as pool:
        parts = list(pool.map(load, jobs))
    return {key: np.concatenate([part[key] for part in parts]) for key in parts[0]}


def pick(data: dict[str, np.ndarray], keep: np.ndarray) -> dict[str, np.ndarray]:
    return {key: values[keep] for key, values in data.items()}


def evaluate(boosters: dict, data: dict[str, np.ndarray], usual: float) -> dict:
    from sklearn.metrics import roc_auc_score

    p, low, high = (boosters[name].predict(data["x"]) for name in ("sharp_move", "low", "high"))
    sharp, inside = data["sharp"], (data["ret"] >= low) & (data["ret"] <= high)
    raised = p >= nf.RAISED * usual
    days = np.unique(data["day"])
    keys = np.char.add(data["symbol"], data["day"])
    _, index = np.unique(keys, return_inverse=True)
    stock_days = np.bincount(index, inside) / np.bincount(index)
    vol_15 = np.nan_to_num(data["x"][:, nf.FEATURE_NAMES.index("vol_15")])
    return {
        "days": len(days), "stocks": len(np.unique(data["symbol"])), "forecasts": len(p),
        "sharp_move_rate": round(float(sharp.mean()), 4),
        "sharp_move_auc": round(float(roc_auc_score(sharp, p)), 3),
        "simple_rule_auc": round(float(roc_auc_score(sharp, vol_15)), 3),
        "raised_share": round(float(raised.mean()), 3),
        "sharp_after_raised": round(float(sharp[raised].mean()), 3),
        "sharp_after_others": round(float(sharp[~raised].mean()), 3),
        "range_inside": round(float(inside.mean()), 3),
        "range_width_bps": round(float((high - low).mean()), 1),
        "range_inside_one_stock_day_10_90": np.percentile(stock_days, [10, 90]).round(2).tolist(),
    }


def main() -> None:
    import lightgbm as lgb

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, required=True)
    parser.add_argument("--recent", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=nf.MODEL_PATH)
    args = parser.parse_args()

    old = table([(s, args.history / f"{s}.csv") for s in TRAIN_SYMBOLS])
    new = table([(s, args.recent / f"Quote-NSE-{s}.csv") for s in TRAIN_SYMBOLS])
    unseen = table([(s, args.history / f"{s}.csv") for s in UNSEEN_SYMBOLS])
    train = pick(old, old["day"] < VALID_FROM)
    valid = pick(old, (old["day"] >= VALID_FROM) & (old["day"] < TEST_FROM))

    # An uploaded file may have no earlier days, so the model also learns to work without them.
    history = [nf.FEATURE_NAMES.index(name) for name in nf.HISTORY_FEATURES]
    blank = np.random.default_rng(0).random(len(train["x"])) < 0.2
    train["x"][np.ix_(blank, history)] = np.nan

    def fit(target: str, **objective):
        return lgb.train(
            {**PARAMS, **objective},
            lgb.Dataset(train["x"], train[target], feature_name=list(nf.FEATURE_NAMES)), 600,
            valid_sets=[lgb.Dataset(valid["x"], valid[target])],
            callbacks=[lgb.early_stopping(40, verbose=False)],
        )

    boosters = {
        "sharp_move": fit("sharp", objective="binary"),
        "low": fit("ret", objective="quantile", alpha=0.1),
        "high": fit("ret", objective="quantile", alpha=0.9),
    }
    usual = round(float(train["sharp"].mean()), 4)
    first_day = pick(new, np.ones(len(new["x"]), bool))
    first_day["x"][:, history] = np.nan
    results = {
        "jan_apr_2026": evaluate(boosters, pick(old, old["day"] >= TEST_FROM), usual),
        "nov_dec_2026": evaluate(boosters, pick(new, new["day"] >= RECENT_FROM), usual),
        "nov_dec_2026_without_earlier_days": evaluate(boosters, first_day, usual),
        "unseen_stocks_jan_apr_2026": evaluate(boosters, pick(unseen, unseen["day"] >= TEST_FROM), usual),
    }
    args.output.write_text(json.dumps({
        "artifact_type": "nse_15_minute_forecast",
        "trained_on": date.today().isoformat(),
        "symbols": TRAIN_SYMBOLS,
        "training_days": np.unique(train["day"])[[0, -1]].tolist(),
        "training_forecasts": len(train["x"]),
        "horizon_minutes": nf.HORIZON,
        "sharp_move": nf.SHARP_MOVE,
        "feature_names": list(nf.FEATURE_NAMES),
        "usual_probability": usual,
        "results_on_unseen_data": results,
        "boosters": {name: model.model_to_string() for name, model in boosters.items()},
    }), encoding="utf-8")
    print(json.dumps(results, indent=1))
    print("trees", {name: model.num_trees() for name, model in boosters.items()}, "MB", round(args.output.stat().st_size / 1e6, 2))


if __name__ == "__main__":
    main()
