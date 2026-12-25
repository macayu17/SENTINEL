"""Liquidity stress assessment with an optional trained forecast model."""

from collections import deque
from statistics import median
from typing import Any, Dict, Optional
import pickle
import os
import numpy as np
from .features import FeatureExtractor
from .liquidity_features import SHOCK_DEPTH, SHOCK_SPREAD, LiquidityFeatureTracker, observation_from_state
from ..utils.logger import get_logger

logger = get_logger("liquidity_shock")

FEATURE_NAMES = [
    "spread_ratio",
    "depth_ratio",
    "volatility_ratio",
    "mm_inventory_stress",
    "active_mm_count",
    "time_to_close",
]

WARNING_LEVELS = {
    "safe": 80,
    "caution": 60,
    "warning": 40,
}
BASELINE_WINDOW = 60
SHOCK_STARTS_AFTER = 3   # seconds past the limit in a row, as in the training label
SHOCK_ENDS_AFTER = 10    # calm seconds in a row
EXTREME = 2.0            # this far past the limit counts at once
MIN_BASELINE_OBSERVATIONS = 10


def _health_to_warning(health_score: float) -> str:
    if health_score >= 80:
        return "safe"
    elif health_score >= 60:
        return "caution"
    elif health_score >= 40:
        return "warning"
    else:
        return "critical"


class LiquidityShockPredictor:
    """Forecast with a loaded model, otherwise report current liquidity stress."""

    def __init__(self, model_path: Optional[str] = None, warmup_observations: int = 0) -> None:
        self.warmup_observations = warmup_observations
        self.feature_extractor = FeatureExtractor()
        self.model: Optional[Any] = None
        self.model_metadata: Dict[str, Any] = {}
        self._model_path = model_path or os.path.join(
            os.path.dirname(__file__), "..", "..", "models", "candidates",
            "liquidity_stress_model.pkl",
        )

        # Try to load existing model
        if os.path.exists(self._model_path):
            try:
                with open(self._model_path, "rb") as f:
                    loaded = pickle.load(f)
                if isinstance(loaded, dict) and "model" in loaded:
                    self.model = loaded["model"]
                    self.model_metadata = loaded
                else:
                    self.model = loaded
                logger.info("Loaded pre-trained liquidity model from %s", self._model_path)
            except Exception as e:
                logger.warning(f"Failed to load model: {e}")
        self.reset()

    def reset(self) -> None:
        """Forget the previous run's adaptive liquidity baseline."""
        self._baseline: deque[tuple[float, float, float]] = deque(
            maxlen=BASELINE_WINDOW
        )
        self._tracker = LiquidityFeatureTracker()
        self._observed = 0
        self._past_limit = 0
        self._calm = 0
        self._shock_under_way = False

    def predict(self, market_state: Dict) -> Dict:
        """
        Forecast with a trained model or diagnose current observed stress.

        Returns:
            Dict with probability, health_score, warning_level, features, timestamp
        """
        timestamp = market_state.get("current_time", 0.0)
        if market_state.get("session_phase") == "PREOPEN":
            # Orders pile up without trading, which is no guide to normal. Training skips it too.
            return {
                "probability": 0.0, "method": "calibrating", "horizon_seconds": 60, "stress_score": 0.0,
                "health_score": 100.0, "warning_level": "safe", "features": {}, "timestamp": timestamp,
            }

        if self.model is not None:
            if self.model_metadata.get("artifact_type") == "liquidity_stress":
                # Same tracker the model was trained with, fed once per simulated second.
                book = observation_from_state(market_state)
                features, _ = self._tracker.update(book)
                names = self.model_metadata["feature_names"]
                X = np.array([[features[f] for f in names]], dtype=np.float64)
                method = "order_book_model"
                self._watch_for_shock(features, one_sided=not (book.bid_depth and book.ask_depth))
            else:
                features = self.feature_extractor.extract_liquidity_features(market_state)
                X = np.array([[features[f] for f in FEATURE_NAMES]], dtype=np.float32)
                method = "trained_model"
            stress_score = self._score(X)
            self._observed += 1
            if self._observed <= self.warmup_observations:
                stress_score, method = 0.0, "calibrating"
            result = {
                "probability": round(stress_score, 4),
                "method": method,
                "horizon_seconds": 60,
            }
            if self._shock_under_way and method != "calibrating":
                stress_score = 1.0  # already happening: a fact, not a forecast
                result.update(method="shock_rule", horizon_seconds=0)
        else:
            features, stress_score, method = self._adaptive_diagnostic(market_state)
            result = {"method": method, "horizon_seconds": 0}

        health_score = max(0.0, min(100.0, (1.0 - stress_score) * 100))
        warning_level = _health_to_warning(health_score)

        result.update({
            "stress_score": round(stress_score, 4),
            "health_score": round(health_score, 1),
            "warning_level": warning_level,
            "features": features,
            "timestamp": timestamp,
        })
        return result

    def _watch_for_shock(self, features: Dict[str, float], one_sided: bool) -> None:
        severity = max(features["spread_ratio"] / SHOCK_SPREAD, SHOCK_DEPTH / max(features["depth_ratio"], 1e-6))
        if one_sided:  # nobody to buy from, or nobody to sell to: there is no spread to measure
            severity = EXTREME
        if severity >= 1:
            self._past_limit, self._calm = self._past_limit + 1, 0
        else:
            self._past_limit, self._calm = 0, self._calm + 1
        if self._past_limit >= SHOCK_STARTS_AFTER or severity >= EXTREME:
            self._shock_under_way = True
        elif self._calm >= SHOCK_ENDS_AFTER:
            self._shock_under_way = False

    def _score(self, X: np.ndarray) -> float:
        """Model probability, through the artifact's isotonic calibration when it has one."""
        if hasattr(self.model, "predict_proba"):
            proba = self.model.predict_proba(X)[0]
            raw = float(proba[1]) if len(proba) > 1 else 0.0
        else:  # native LightGBM booster: predict() already returns P(shock)
            # One row at a time: more threads would only wait for each other and keep the processor busy.
            raw = float(self.model.predict(X, num_threads=1)[0])
        calibration = self.model_metadata.get("calibration")
        if calibration:
            return float(np.interp(raw, calibration["raw"], calibration["calibrated"]))
        return raw

    def _adaptive_diagnostic(
        self, market_state: Dict
    ) -> tuple[Dict[str, float], float, str]:
        mid = max(0.01, float(market_state.get("mid_price", 100.0) or 100.0))
        current = (
            max(0.0, float(market_state.get("spread", 0.0) or 0.0) / mid),
            max(1.0, float(market_state.get("total_depth", 0.0) or 0.0)),
            max(0.000001, float(market_state.get("volatility", 0.0) or 0.0)),
        )
        samples = list(self._baseline) or [current]
        features = FeatureExtractor(
            baseline_spread=median(sample[0] for sample in samples),
            baseline_depth=median(sample[1] for sample in samples),
            baseline_volatility=median(sample[2] for sample in samples),
        ).extract_liquidity_features(market_state)

        clamp = lambda value: max(0.0, min(1.0, value))
        depth_depletion = clamp(1.0 - features["depth_ratio"])
        spread_expansion = clamp((features["spread_ratio"] - 1.0) / 2.0)
        volatility_expansion = clamp((features["volatility_ratio"] - 1.0) / 3.0)
        baseline_depth = median(sample[1] for sample in samples)
        order_flow_pressure = clamp(
            abs(float(market_state.get("recent_signed_volume", 0.0) or 0.0))
            / max(current[1], baseline_depth * 0.1)
        )
        inventory_stress = clamp(features["mm_inventory_stress"])
        features.update({
            "depth_depletion": round(depth_depletion, 6),
            "spread_expansion": round(spread_expansion, 6),
            "volatility_expansion": round(volatility_expansion, 6),
            "order_flow_pressure": round(order_flow_pressure, 6),
        })

        if len(self._baseline) < MIN_BASELINE_OBSERVATIONS:
            self._baseline.append(current)
            return features, 0.0, "calibrating"

        stress_score = (
            0.30 * depth_depletion
            + 0.25 * spread_expansion
            + 0.20 * order_flow_pressure
            + 0.15 * volatility_expansion
            + 0.10 * inventory_stress
        )
        if stress_score < 0.2:
            self._baseline.append(current)
        return features, stress_score, "adaptive_stress"
