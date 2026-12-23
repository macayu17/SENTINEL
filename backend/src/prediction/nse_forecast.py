"""Forecast the next 15 minutes of an NSE stock from its one-minute closing prices.

The same `features` function builds the training table and the live inputs. Every value
at a minute depends only on that minute and earlier ones, so a replayed day can be used
as an honest test: the model answers first, the real price arrives afterwards.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import numpy as np

from ..data.historical import session_grid  # noqa: F401  (training and tests build grids through here)
from ..utils.logger import get_logger

logger = get_logger("nse_forecast")

HORIZON = 15
FIRST_MINUTE = 30  # 09:45: half an hour of prices to read
LAST_MINUTE = 344  # 14:59: the last one is due at 15:14, before any closing auction has ever begun
SHARP_MOVE = 0.005
RAISED = 2.0  # times the usual chance of a sharp move
HISTORY_DAYS = 20
MIN_HISTORY_DAYS = 3
BAND_POINTS = 90

FEATURE_NAMES = (
    "minute", "ret_1", "ret_5", "ret_15", "ret_30", "vol_5", "vol_15", "vol_30", "vol_day",
    "range_15", "range_30", "ret_open", "from_high", "from_low",
    "gap", "prev_day_vol", "usual_day_vol", "usual_vol_now", "usual_vol_next",
)
#: Features that need earlier days; blank on the first days of a file.
HISTORY_FEATURES = FEATURE_NAMES[14:]
MODEL_PATH = Path(__file__).resolve().parents[2] / "models" / "candidates" / "nse_forecast_model.json"


def _since(values: np.ndarray, minutes: int) -> np.ndarray:
    """Change over the last `minutes` columns."""
    out = np.full(values.shape, np.nan)
    out[:, minutes:] = values[:, minutes:] - values[:, :-minutes]
    return out


def _trailing_range(log_price: np.ndarray, minutes: int) -> np.ndarray:
    windows = np.lib.stride_tricks.sliding_window_view(log_price, minutes, axis=1)
    out = np.full(log_price.shape, np.nan)
    out[:, minutes - 1:] = windows.max(axis=2) - windows.min(axis=2)
    return out


def _earlier_days_mean(values: np.ndarray) -> np.ndarray:
    """Mean over the previous HISTORY_DAYS rows, excluding the row itself."""
    out = np.full(values.shape, np.nan)
    for row in range(MIN_HISTORY_DAYS, len(values)):
        past = values[max(0, row - HISTORY_DAYS):row]
        count = np.isfinite(past).sum(axis=0)
        total = np.nansum(past, axis=0)
        np.divide(total, count, out=out[row], where=count >= MIN_HISTORY_DAYS)
    return out


def features(grid: np.ndarray) -> np.ndarray:
    """Model inputs with shape (days, minutes, features). Nothing looks ahead."""
    log_price = np.log(grid)
    opening = log_price[:, :1]
    steps = np.clip(np.diff(log_price, axis=1, prepend=opening), -0.05, 0.05)
    variance = np.cumsum(steps ** 2, axis=1)
    minute = np.broadcast_to(np.arange(grid.shape[1], dtype=float), grid.shape)

    volatility = {n: np.sqrt(np.maximum(_since(variance, n), 0) / n) for n in (5, 15, 30)}
    usual_now = _earlier_days_mean(volatility[15])
    usual_next = np.full(grid.shape, np.nan)
    usual_next[:, :-HORIZON] = usual_now[:, HORIZON:]

    # Whole-day values are only ever read from earlier rows.
    day_volatility = np.sqrt(np.nanmax(variance, axis=1, keepdims=True))
    last_price = np.nanmax(np.where(np.isfinite(grid), np.arange(grid.shape[1]), -1), axis=1)
    closing = log_price[np.arange(len(grid)), last_price][:, None]
    previous = lambda column: np.vstack([[[np.nan]], column[:-1]])

    per_day = lambda column: np.broadcast_to(column, grid.shape)
    return np.stack([
        minute,
        *(_since(log_price, n) for n in (1, 5, 15, 30)),
        volatility[5], volatility[15], volatility[30],
        np.sqrt(variance / np.maximum(minute, 1)),
        _trailing_range(log_price, 15), _trailing_range(log_price, 30),
        log_price - opening,
        np.maximum.accumulate(log_price, axis=1) - log_price,
        log_price - np.minimum.accumulate(log_price, axis=1),
        per_day(np.clip(opening - previous(closing), -0.1, 0.1)),
        per_day(previous(day_volatility)),
        per_day(_earlier_days_mean(day_volatility)),
        usual_now, usual_next,
    ], axis=2)


class ForecastModel:
    """Three small LightGBM models: chance of a sharp move, and the 10% / 90% price bounds."""

    def __init__(self, artifact: dict) -> None:
        import lightgbm as lgb

        if tuple(artifact["feature_names"]) != FEATURE_NAMES:
            raise ValueError("NSE forecast model was trained on different inputs")
        self.usual_probability = float(artifact["usual_probability"])
        self._boosters = [lgb.Booster(model_str=artifact["boosters"][name]) for name in ("sharp_move", "low", "high")]

    def predict(self, row: np.ndarray) -> tuple[float, float, float]:
        """(probability of a sharp move, low, high); the bounds are in basis points."""
        sharp, low, high = (float(b.predict(row[None, :], num_threads=1)[0]) for b in self._boosters)
        return sharp, min(low, 0.0), max(high, 0.0)


_model: Optional[ForecastModel] = None


def load_model() -> Optional[ForecastModel]:
    """The trained model, or None when it is missing: the simulator still runs without it."""
    global _model
    if _model is None:
        try:
            _model = ForecastModel(json.loads(MODEL_PATH.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning("NSE forecast is off, its model did not load: %s", exc)
    return _model


class NseForecaster:
    """Forecasts one replayed day minute by minute and scores each forecast once it is due."""

    def __init__(self, grid: np.ndarray, day: int, model: Any) -> None:
        context = grid[max(0, day - HISTORY_DAYS):day + 1]
        self._rows = features(context)[-1]
        self._prices = grid[day]
        self._model = model
        self._made: dict[int, tuple[float, float, float]] = {}  # minute -> probability, low, high
        self._score = {"ranges": 0, "inside": 0, "raised": 0, "raised_sharp": 0, "sharp_moves": 0}

    def _settle(self, made_at: int) -> None:
        probability, low, high = self._made[made_at]
        start = self._prices[made_at]
        path = self._prices[made_at + 1:made_at + HORIZON + 1]
        sharp = bool(np.abs(path / start - 1).max() >= SHARP_MOVE - 1e-12)
        raised = probability >= RAISED * self._model.usual_probability
        self._score["ranges"] += 1
        self._score["inside"] += bool(low <= path[-1] <= high)
        self._score["raised"] += raised
        self._score["raised_sharp"] += raised and sharp
        self._score["sharp_moves"] += sharp

    def update(self, minute: int) -> dict[str, Any]:
        """Forecast from `minute`, after settling the forecast that was made for it."""
        price = float(self._prices[minute])
        if minute - HORIZON in self._made:
            self._settle(minute - HORIZON)

        result: dict[str, Any] = {"horizon_minutes": HORIZON, "minute": minute, "score": dict(self._score)}
        if minute < FIRST_MINUTE:
            result.update(status="collecting", starts_in=FIRST_MINUTE - minute)
        elif minute > LAST_MINUTE:
            result["status"] = "closed"
        else:
            probability, low, high = self._model.predict(self._rows[minute])
            low, high = price * np.exp(low / 1e4), price * np.exp(high / 1e4)
            self._made[minute] = (probability, float(low), float(high))
            result.update(
                status="live",
                move_probability=round(probability, 4),
                usual_probability=self._model.usual_probability,
                raised=probability >= RAISED * self._model.usual_probability,
                low=round(float(low), 2),
                high=round(float(high), 2),
            )
        first = max(0, minute + HORIZON + 1 - BAND_POINTS)
        result["prices"] = [[m, round(float(self._prices[m]), 2)] for m in range(first, minute + 1)]
        result["band"] = [
            [made + HORIZON, round(low, 2), round(high, 2)]
            for made, (_, low, high) in self._made.items() if made + HORIZON >= first
        ]
        return result

    def report(self) -> dict[str, int]:
        """The final score, for the session report."""
        return {"horizon_minutes": HORIZON, **self._score}
