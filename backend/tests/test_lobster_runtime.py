import pickle

import numpy as np

from backend.src.prediction.liquidity_features import FEATURE_NAMES
from backend.src.prediction.liquidity_shock import LiquidityShockPredictor


class StubBooster:
    """Stands in for a native LightGBM booster: predict() returns P(shock)."""

    def __init__(self):
        self.last_shape = None

    def predict(self, features, num_threads=None):
        self.last_shape = features.shape
        return np.asarray([0.8])


def _state():
    return {
        "mid_price": 100.0,
        "spread": 0.02,
        "total_depth": 5_000,
        "bid_depth": 2_600,
        "ask_depth": 2_400,
        "bid_levels": [{"price": 99.99, "size": 400}],
        "ask_levels": [{"price": 100.01, "size": 300}],
        "recent_signed_volume": 120,
        "volatility": 0.01,
    }


def test_predictor_feeds_the_shared_tracker_and_applies_calibration(tmp_path):
    path = tmp_path / "lobster.pkl"
    with path.open("wb") as output:
        pickle.dump({
            "model": StubBooster(),
            "artifact_type": "liquidity_stress",
            "feature_names": list(FEATURE_NAMES),
            "calibration": {"raw": [0.0, 1.0], "calibrated": [0.0, 0.5]},
        }, output)

    predictor = LiquidityShockPredictor(model_path=str(path))
    result = predictor.predict(_state())

    assert result["method"] == "order_book_model"
    assert result["probability"] == 0.4  # 0.8 raw through the calibration line
    assert predictor.model.last_shape == (1, len(FEATURE_NAMES))
    assert set(result["features"]) == set(FEATURE_NAMES)


def test_shipped_model_loads_with_the_declared_requirements():
    predictor = LiquidityShockPredictor()

    assert predictor.predict(_state())["method"] == "order_book_model"


def test_predictor_stays_quiet_until_it_has_the_history_it_was_trained_with():
    predictor = LiquidityShockPredictor(warmup_observations=60)
    crash = {**_state(), "spread": 0.40, "bid_depth": 50, "ask_depth": 50, "total_depth": 100}

    early = [predictor.predict(crash if i == 30 else _state()) for i in range(60)]
    ready = predictor.predict(_state())

    assert {r["method"] for r in early} == {"calibrating"}
    assert {r["warning_level"] for r in early} == {"safe"}
    assert ready["method"] == "order_book_model"

    predictor.reset()
    assert predictor.predict(_state())["method"] == "calibrating"  # every run learns its own normal


def test_a_shock_under_way_is_critical_until_the_book_has_been_calm_for_ten_seconds(tmp_path):
    path = tmp_path / "model.pkl"
    with path.open("wb") as output:
        pickle.dump({"model": StubBooster(), "artifact_type": "liquidity_stress", "feature_names": list(FEATURE_NAMES),
                     "calibration": {"raw": [0.0, 1.0], "calibrated": [0.0, 0.125]}}, output)  # always forecasts 0.1
    predictor = LiquidityShockPredictor(model_path=str(path))
    thin = {**_state(), "bid_depth": 600, "ask_depth": 600, "total_depth": 1_200}
    feed = lambda state, seconds: [predictor.predict(state) for _ in range(seconds)]
    feed(_state(), 100)

    assert {r["warning_level"] for r in feed(thin, 2) + feed(_state(), 5)} == {"safe"}  # a flicker

    shock = feed(thin, 5)
    assert [r["warning_level"] for r in shock] == ["safe", "safe", "critical", "critical", "critical"]
    assert shock[-1]["stress_score"] == 1.0 and shock[-1]["probability"] == 0.1  # the forecast itself is unchanged
    assert (shock[-1]["method"], shock[-1]["horizon_seconds"]) == ("shock_rule", 0)  # a fact about now, not the model
    assert (shock[0]["method"], shock[0]["horizon_seconds"]) == ("order_book_model", 60)

    after = [r["warning_level"] for r in feed(_state(), 12)]
    assert after == ["critical"] * 9 + ["safe"] * 3

    broken = {**_state(), "spread": 0.24}  # 12 times normal: too extreme to wait three seconds
    assert predictor.predict(broken)["warning_level"] == "critical"


def test_a_book_with_no_sellers_is_critical_at_once():
    predictor = LiquidityShockPredictor()
    for _ in range(100):
        predictor.predict(_state())

    # With nobody quoting one side there is no spread; the simulator reports it as 0.
    empty = {**_state(), "spread": 0.0, "ask_depth": 0, "ask_levels": [], "total_depth": 2_600}

    assert predictor.predict(empty)["warning_level"] == "critical"


def test_orders_piled_up_before_the_open_are_not_taken_for_normal():
    predictor = LiquidityShockPredictor(warmup_observations=60)
    piled = {**_state(), "session_phase": "PREOPEN", "spread": 0.0, "bid_depth": 18_000, "ask_depth": 17_000, "total_depth": 35_000}

    before = [predictor.predict(piled) for _ in range(300)]
    after = [predictor.predict({**_state(), "session_phase": "OPEN"}) for _ in range(120)]

    assert {(r["method"], r["stress_score"]) for r in before} == {("calibrating", 0.0)}
    assert {r["method"] for r in after[:60]} == {"calibrating"}  # a minute of real trading to learn normal
    assert "critical" not in {r["warning_level"] for r in after}


def _live_warnings(scenario_name, steps=400, seed=11):
    """Warning levels a visitor sees, on a session set up like the website's default."""
    from backend.src.market.scenario import get_scenario_config
    from backend.src.market.simulator import MarketSimulator, create_sandbox_agents

    scenario = get_scenario_config(scenario_name)
    simulator = MarketSimulator(create_sandbox_agents("balanced", scenario=scenario, seed=seed), seed=seed, scenario=scenario)
    simulator.running = True
    predictor = LiquidityShockPredictor(warmup_observations=60)
    return [predictor.predict(simulator.step())["warning_level"] for _ in range(steps)]


def test_a_normal_session_stays_quiet():
    assert set(_live_warnings("normal")) == {"safe"}


def test_a_liquidity_shock_turns_critical_clears_and_comes_back_as_aftershocks():
    levels = _live_warnings("liquidity_shock")
    critical = [second for second, level in enumerate(levels) if level == "critical"]
    assert critical and critical[0] <= 63      # the first shock hits at second 60
    starts = [second for second in critical if levels[second - 1] != "critical"]
    assert len(starts) >= 4                    # aftershocks follow
    assert len(critical) < len(levels) / 2     # and the market recovers between them
