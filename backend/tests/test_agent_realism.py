import math
from dataclasses import replace

from backend.src.agents.hft_agent import HFTAgent
from backend.src.agents.informed import InformedAgent
from backend.src.agents.institutional import InstitutionalAgent
from backend.src.agents.liquidity_trader import LiquidityTraderAgent
from backend.src.agents.market_maker import MarketMakerAgent
from backend.src.agents.mean_reversion import MeanReversionAgent
from backend.src.agents.momentum import MomentumAgent
from backend.src.agents.noise import CONTINUE_ORDER, FOLLOW_CROWD, NoiseAgent
from backend.src.agents.retail import RetailAgent
from backend.src.agents.risk import NORMAL_VOLATILITY, AgentRiskProfile
from backend.src.agents.sentiment import SentimentAgent
from backend.src.agents.spoofing import SpoofingAgent
from backend.src.market.order import Order, OrderSide, OrderType
from backend.src.market.trade import Trade


def _state(**overrides):
    state = {
        "mid_price": 100.0,
        "current_price": 100.0,
        "spread": 0.02,
        "bid_depth": 5_000,
        "ask_depth": 5_000,
        "volatility": 0.001,
        "order_book_imbalance": 0.0,
        "recent_signed_volume": 0,
        "recent_price_change": 0.0,
        "current_time": 120.0,
        "time_to_close": 10_000,
    }
    state.update(overrides)
    return state


def test_realistic_agents_expose_shared_risk_profile():
    agents = [
        MarketMakerAgent("MM"),
        HFTAgent("HFT", race_win=1.0, model_error_ticks=0.0),
        InstitutionalAgent("INST"),
        RetailAgent("RET"),
        NoiseAgent("NOISE"),
        InformedAgent("INF"),
        MomentumAgent("MOM"),
        MeanReversionAgent("MR"),
        SentimentAgent("SENT"),
        LiquidityTraderAgent("LIQ"),
        SpoofingAgent("SPOOF"),
    ]

    for agent in agents:
        assert hasattr(agent, "risk_profile"), agent.agent_type
        assert agent.risk_profile.max_inventory > 0
        assert agent.risk_profile.base_order_size > 0


def test_market_maker_widens_quotes_in_high_volatility():
    calm = MarketMakerAgent("MM_CALM", base_spread=0.001, quote_size=200)
    stressed = MarketMakerAgent("MM_STRESS", base_spread=0.001, quote_size=200)

    calm_orders = calm.decide_action(_state(volatility=0.001))
    stress_orders = stressed.decide_action(_state(volatility=0.08))

    calm_width = max(order.price for order in calm_orders) - min(order.price for order in calm_orders)
    stress_width = max(order.price for order in stress_orders) - min(order.price for order in stress_orders)

    assert stress_width > calm_width


def test_market_maker_quotes_a_ladder_from_the_touch_in_a_calm_market():
    agent = MarketMakerAgent("MM_TOUCH", base_spread=0.001, quote_size=200)

    orders = agent.decide_action(_state(mid_price=100.0, spread=0.02))
    bids = sorted((o.price for o in orders if o.side == OrderSide.BUY), reverse=True)
    asks = sorted(o.price for o in orders if o.side == OrderSide.SELL)

    assert bids == [99.99, 99.97, 99.95, 99.93]  # joins the touch, rungs 2 ticks apart
    assert asks == [100.01, 100.03, 100.05, 100.07]
    assert all(o.order_type == OrderType.POST_ONLY for o in orders)


def test_market_maker_near_inventory_cap_only_quotes_flattening_side():
    agent = MarketMakerAgent("MM_CAP", quote_size=200, max_inventory=1_000)
    agent.position = 950

    orders = agent.decide_action(_state())

    assert orders
    assert all(order.side == OrderSide.SELL for order in orders)


def test_market_maker_close_flattening_is_depth_capped():
    agent = MarketMakerAgent("MM_CLOSE", quote_size=500, max_inventory=5_000)
    agent.position = 2_000

    orders = agent.decide_action(_state(time_to_close=120, bid_depth=300, ask_depth=5_000))

    assert len(orders) == 1
    assert orders[0].side == OrderSide.SELL
    assert orders[0].order_type == OrderType.MARKET
    assert orders[0].quantity == 24


def test_market_maker_reduces_passive_bid_when_bid_queue_is_crowded():
    agent = MarketMakerAgent("MM_QUEUE", quote_size=500, max_inventory=5_000)

    balanced_orders = agent.decide_action(_state(bid_depth=5_000, ask_depth=5_000, order_book_imbalance=0.0))
    crowded_orders = agent.decide_action(_state(bid_depth=50_000, ask_depth=1_000, order_book_imbalance=0.9))

    balanced_bid = next(order for order in balanced_orders if order.side == OrderSide.BUY)
    crowded_bid = next(order for order in crowded_orders if order.side == OrderSide.BUY)
    crowded_ask = next(order for order in crowded_orders if order.side == OrderSide.SELL)

    assert crowded_bid.quantity < balanced_bid.quantity
    assert crowded_ask.quantity >= crowded_bid.quantity


def test_market_maker_keeps_fresh_quotes_and_cancels_stale_quotes():
    agent = MarketMakerAgent("MM_STALE", base_spread=0.001, quote_size=200)
    first_orders = agent.decide_action(_state())
    assert len(first_orders) == 2 * agent.quote_levels

    agent.active_orders = {order.order_id: order for order in first_orders}

    assert agent.cancel_for_state(_state()) == []
    assert agent.decide_action(_state()) == []

    cancellations = agent.cancel_for_state(_state(mid_price=101.0, current_price=101.0))

    assert set(cancellations) == {order.order_id for order in first_orders}


def _book(bid, bid_size, ask, ask_size, **overrides):
    return _state(
        mid_price=round((bid + ask) / 2, 4),
        current_price=round((bid + ask) / 2, 4),
        best_bid=bid,
        best_ask=ask,
        spread=round(ask - bid, 2),
        bid_levels=[{"price": bid, "size": bid_size}],
        ask_levels=[{"price": ask, "size": ask_size}],
        **overrides,
    )


def test_hft_quotes_the_favoured_side_and_improves_a_wide_spread():
    agent = HFTAgent("HFT_PASSIVE", race_win=1.0, model_error_ticks=0.0)

    orders = agent.decide_action(_book(99.99, 1000, 100.01, 200))  # thin ask: mid leans up

    assert len(orders) == 1
    assert orders[0].side == OrderSide.BUY
    assert orders[0].order_type == OrderType.POST_ONLY
    assert orders[0].price == 100.0  # one tick inside the two-tick spread


def test_hft_never_crosses_the_spread_to_open_a_position():
    agent = HFTAgent("HFT_PASSIVE_ONLY", race_win=1.0, model_error_ticks=0.0)

    assert agent.decide_action(_book(99.99, 500, 100.0, 450)) == []  # balanced: no edge
    orders = agent.decide_action(_book(99.99, 2_000, 100.0, 100))  # ask queue about to clear

    assert orders[0].side == OrderSide.BUY
    assert orders[0].order_type == OrderType.POST_ONLY
    assert orders[0].price == 99.99  # joins a one-tick touch, never lifts the offer


def test_hft_works_a_passive_exit_then_bails_at_the_holding_limit():
    agent = HFTAgent("HFT_EXIT", max_hold_seconds=10.0)
    agent.position, agent.avg_entry_price = 100, 100.0

    exit_quote = agent.decide_action(_book(99.99, 500, 100.01, 500, current_time=0.0))[0]
    assert (exit_quote.side, exit_quote.order_type, exit_quote.price) == (OrderSide.SELL, OrderType.POST_ONLY, 100.0)
    agent.active_orders = {exit_quote.order_id: exit_quote}

    late = _book(99.99, 500, 100.01, 500, current_time=10.0)
    assert agent.cancel_for_state(late) == [exit_quote.order_id]
    bail = agent.decide_action(late)[0]
    assert (bail.side, bail.order_type, bail.quantity) == (OrderSide.SELL, OrderType.MARKET, 100)


def test_hft_keeps_a_backed_quote_until_the_touch_moves():
    agent = HFTAgent("HFT_KEEP", race_win=1.0, model_error_ticks=0.0)
    state = _book(99.99, 1000, 100.01, 200)
    quote = agent.decide_action(state)[0]
    agent.active_orders = {quote.order_id: quote}

    assert agent.cancel_for_state(state) == []
    assert agent.decide_action(state) == []
    assert agent.cancel_for_state(_book(100.99, 1000, 101.01, 200)) == [quote.order_id]


def test_institutional_child_order_respects_participation_of_displayed_depth():
    agent = InstitutionalAgent(
        "INST",
        target_quantity=50_000,
        execution_window=3_600,
        slice_interval=60,
        max_slice_size=1_000,
    )
    agent.side = OrderSide.BUY
    agent._started = True
    agent._last_slice_time = 0.0

    orders = agent.decide_action(_state(current_time=61.0, ask_depth=500, spread=0.02))

    assert len(orders) == 1
    assert orders[0].order_type in {OrderType.LIMIT, OrderType.MARKET}
    assert orders[0].quantity <= 75


def test_institutional_child_limit_persists_until_stale_threshold():
    agent = InstitutionalAgent(
        "INST_KEEP",
        target_quantity=10_000,
        execution_window=1_200,
        slice_interval=30,
        max_slice_size=500,
        start_after_seconds=0.0,
    )
    agent.side = OrderSide.BUY
    first_orders = agent.decide_action(_state(current_time=31.0, ask_depth=2_000))
    assert len(first_orders) == 1
    agent.active_orders = {first_orders[0].order_id: first_orders[0]}

    assert agent.cancel_for_state(_state(current_time=40.0, ask_depth=2_000)) == []
    assert agent.decide_action(_state(current_time=40.0, ask_depth=2_000)) == []

    assert agent.cancel_for_state(_state(current_time=40.0, mid_price=101.0, current_price=101.0, ask_depth=2_000)) == [
        first_orders[0].order_id
    ]


def test_institutional_agent_can_start_on_scheduled_delay_without_random_gate():
    agent = InstitutionalAgent(
        "INST_SCHEDULED",
        target_quantity=10_000,
        execution_window=1_200,
        slice_interval=30,
        max_slice_size=500,
        start_after_seconds=10.0,
    )
    agent.side = OrderSide.SELL

    assert agent.decide_action(_state(current_time=9.0)) == []

    orders = agent.decide_action(_state(current_time=41.0, bid_depth=2_000, ask_depth=2_000))

    assert len(orders) == 1
    assert orders[0].side == OrderSide.SELL
    assert orders[0].quantity > 0


def test_institutional_progress_tracks_parent_side_fills_not_open_position():
    agent = InstitutionalAgent("INST_PROGRESS")
    agent.side = OrderSide.BUY
    buy = Trade("buy", "maker", agent.agent_id, "maker", 100.0, 20)
    close = Trade("other", "sell", "other", agent.agent_id, 101.0, 10)

    agent.update_position(buy)
    agent.update_position(close)

    assert agent.position == 10
    assert agent.executed_quantity == 20


def test_informed_agent_cancels_quote_after_reference_moves():
    agent = InformedAgent("INF_REPRICE")
    agent._active_signal = "buy"
    resting = Order("INF_REPRICE", OrderSide.BUY, OrderType.LIMIT, 99.99, 100)
    agent.active_orders = {resting.order_id: resting}

    assert agent.cancel_for_state(_state(mid_price=101.0, current_price=101.0)) == [resting.order_id]


def test_liquidity_trader_keeps_fresh_child_limit_until_reprice():
    agent = LiquidityTraderAgent("LIQ_KEEP")
    agent._active_side = OrderSide.BUY
    resting = Order("LIQ_KEEP", OrderSide.BUY, OrderType.LIMIT, 99.99, 100)
    agent.active_orders = {resting.order_id: resting}

    assert agent.cancel_for_state(_state(spread=0.02)) == []
    assert agent.cancel_for_state(_state(mid_price=101.0, current_price=101.0, spread=0.02)) == [resting.order_id]


def test_liquidity_trader_parent_quantity_tracks_fills_not_submissions():
    agent = LiquidityTraderAgent(
        "LIQ_FILL",
        min_child_qty=50,
        max_child_qty=50,
    )
    agent._active_side = OrderSide.BUY
    agent._remaining_parent_qty = 100

    order = agent.decide_action(_state())[0]

    assert agent._remaining_parent_qty == 100

    agent.update_position(
        Trade(
            buyer_order_id=order.order_id,
            seller_order_id="maker-order",
            buyer_agent_id=agent.agent_id,
            seller_agent_id="maker",
            price=100.01,
            quantity=20,
        )
    )

    assert agent._remaining_parent_qty == 80


def test_liquidity_trader_waits_for_a_resting_child_before_slicing_again():
    agent = LiquidityTraderAgent("LIQ_SERIAL", min_child_qty=50, max_child_qty=50)
    agent._active_side = OrderSide.BUY
    agent._remaining_parent_qty = 100
    resting = Order("LIQ_SERIAL", OrderSide.BUY, OrderType.LIMIT, 99.99, 50)
    agent.active_orders = {resting.order_id: resting}

    assert agent.decide_action(_state()) == []
    assert agent._remaining_parent_qty == 100


def test_mean_reversion_keeps_fresh_entry_limit_until_reprice():
    agent = MeanReversionAgent("MR_KEEP")
    resting = Order("MR_KEEP", OrderSide.BUY, OrderType.LIMIT, 100.01, 100)
    agent.active_orders = {resting.order_id: resting}

    assert agent.cancel_for_state(_state()) == []
    assert agent.cancel_for_state(_state(mid_price=101.0, current_price=101.0)) == [resting.order_id]


def test_retail_stop_uses_actual_average_fill_price():
    agent = RetailAgent("RET_FILL")
    for _ in range(49):
        agent.decide_action(_state(mid_price=90.0, current_price=90.0))
    agent.position = 100
    agent.avg_entry_price = 90.0

    orders = agent.decide_action(_state(mid_price=90.0, current_price=90.0))

    stop = next(order for order in orders if order.order_type == OrderType.STOP)
    assert stop.price == 88.2


def test_noise_passive_orders_stay_near_the_touch():
    agent = NoiseAgent("NOISE_TOUCH", order_rate=1.0)
    agent.set_random_seed(5)

    passive = None
    for _ in range(100):
        order = agent.decide_action(_state())[0]
        if order.order_type == OrderType.LIMIT:
            passive = order
            break

    assert passive is not None
    assert round(abs(passive.price - 100.0), 2) <= 0.03


def test_sentiment_agent_cancels_stale_limit_order():
    agent = SentimentAgent("SENT_REPRICE")
    resting = Order("SENT_REPRICE", OrderSide.BUY, OrderType.LIMIT, 99.99, 100)
    agent.active_orders = {resting.order_id: resting}

    assert agent.cancel_for_state(_state(mid_price=101.0, current_price=101.0)) == [resting.order_id]


def test_market_maker_quotes_the_touch_at_everyday_volatility():
    agent = MarketMakerAgent("MM_NORMAL", quote_size=200)

    orders = agent.decide_action(_state(volatility=NORMAL_VOLATILITY))

    assert max(o.price for o in orders if o.side == OrderSide.BUY) == 99.99
    assert min(o.price for o in orders if o.side == OrderSide.SELL) == 100.01


def test_market_maker_moves_its_quotes_when_the_public_reference_moves():
    agent = MarketMakerAgent("MM_REF", quote_size=200)

    orders = agent.decide_action(_state(reference_price=100.10))

    assert min(o.price for o in orders if o.side == OrderSide.SELL) > 100.05  # no stale offer to pick off


def test_market_maker_keeps_at_least_a_tick_of_edge_on_both_sides():
    orders = MarketMakerAgent("MM_EDGE").decide_action(_state(reference_price=100.005))  # fair value 100.004

    assert min(o.price for o in orders if o.side == OrderSide.SELL) - 100.004 >= 0.01
    assert 100.004 - max(o.price for o in orders if o.side == OrderSide.BUY) >= 0.01


def test_hft_takes_a_stale_quote_only_when_the_gap_beats_its_costs():
    stale, fair = HFTAgent("HFT_SNIPE", race_win=1.0, model_error_ticks=0.0), HFTAgent("HFT_FAIR", race_win=1.0, model_error_ticks=0.0)

    taken = stale.decide_action(_book(99.99, 500, 100.01, 500, reference_price=100.06))
    waits = fair.decide_action(_book(99.99, 500, 100.01, 500, reference_price=100.02))

    assert [(o.side, o.order_type) for o in taken] == [(OrderSide.BUY, OrderType.IOC)]
    assert 100.01 <= taken[0].price < 100.06
    assert all(o.order_type == OrderType.POST_ONLY for o in waits)


def test_hft_pulls_a_quote_once_fair_value_moves_through_it():
    agent = HFTAgent("HFT_PULL", race_win=1.0, model_error_ticks=0.0)
    agent.position, agent.avg_entry_price = 100, 100.0
    offer = agent.decide_action(_book(99.99, 500, 100.01, 500, reference_price=100.0))[0]
    agent.active_orders = {offer.order_id: offer}

    news = _book(99.99, 500, 100.01, 500, reference_price=100.03)

    assert agent.cancel_for_state(news) == [offer.order_id]
    assert agent.decide_action(news)[0].price >= 100.02  # re-offered above fair value


def test_institutional_desk_moves_on_to_another_order_when_one_is_done():
    agent = InstitutionalAgent("INST_NEXT", target_quantity=1_000, start_after_seconds=0.0)
    agent.side, agent.executed_quantity = OrderSide.BUY, 1_000

    assert agent.decide_action(_state(current_time=100.0)) == []
    later = [o for t in range(400, 2_400, 20) for o in agent.decide_action(_state(current_time=float(t)))]

    assert later and all(o.side == OrderSide.SELL for o in later)


def test_order_sizes_of_a_lot_or_more_are_round_lots():
    profile = AgentRiskProfile(max_inventory=5_000, base_order_size=268, min_order_size=10, participation_rate=0.5)
    size = dict(side=OrderSide.BUY, position=0, available_depth=5_000, volatility=0.0)

    assert profile.target_size(**size) == 300
    assert replace(profile, base_order_size=37).target_size(**size) == 37  # odd lots stay odd
    assert replace(profile, max_inventory=268).target_size(**size) == 200  # never rounds past a limit


def _retail_exit_rate(entry_price):
    """Share of a retail crowd that has closed a 100-share long within ten minutes at a price of 100."""
    closed = 0
    for seed in range(300):
        agent = RetailAgent(f"RET_{seed}")
        agent.set_random_seed(seed)
        agent.reset()
        agent.position, agent.avg_entry_price = 100, entry_price
        orders = [o for t in range(0, 600, 2) for o in agent.decide_action(_state(current_time=float(t)))]
        closed += any(o.side == OrderSide.SELL and o.order_type == OrderType.MARKET for o in orders)
    return closed / 300


def test_retail_sells_winners_sooner_than_losers():
    winners, losers = _retail_exit_rate(99.8), _retail_exit_rate(100.2)

    assert winners > 1.15 * losers > 0  # the disposition effect


def test_retail_traders_do_not_all_trade_at_the_same_moment():
    first_trades = set()
    for seed in range(12):
        agent = RetailAgent(f"RET_{seed}")
        agent.set_random_seed(seed)
        agent.reset()
        for t in range(0, 7200, 2):
            price = 100 + 0.2 * math.sin(t / 300)
            if agent.decide_action(_state(current_time=float(t), mid_price=price, current_price=price)):
                first_trades.add(t)
                break

    assert len(first_trades) >= 8


def _feed(agent, prices, **overrides):
    return [agent.decide_action(_state(mid_price=p, current_price=p, **overrides)) for p in prices][-1]


def test_mean_reversion_skips_moves_too_small_to_pay_the_costs():
    assert _feed(MeanReversionAgent("MR_SMALL"), [100.0] * 60 + [99.99, 99.98]) == []
    assert _feed(MeanReversionAgent("MR_BIG"), [100.0] * 60 + [99.95, 99.90])[0].side == OrderSide.BUY


def test_mean_reversion_does_not_fade_a_move_that_public_news_explains():
    drop = [100.0] * 60 + [99.95, 99.90]

    assert _feed(MeanReversionAgent("MR_NEWS"), drop, reference_price=99.85) == []
    entry = _feed(MeanReversionAgent("MR_NOISE"), drop, reference_price=100.0)[0]
    assert (entry.side, entry.price) == (OrderSide.BUY, 99.89)  # rests at the bid


def test_mean_reversion_takes_profit_with_a_resting_order():
    agent = MeanReversionAgent("MR_EXIT")
    agent.position, agent.avg_entry_price = 100, 99.90

    order = _feed(agent, [99.95] * 60 + [100.0])[0]

    assert (order.side, order.order_type) == (OrderSide.SELL, OrderType.POST_ONLY)


def test_momentum_ignores_breakouts_from_a_range_narrower_than_its_costs():
    narrow, wide = MomentumAgent("MOM_NARROW"), MomentumAgent("MOM_WIDE")

    assert _feed(narrow, [100.0, 100.01] * 40 + [100.02], recent_signed_volume=500) == []
    assert _feed(wide, [100.0, 100.10] * 40 + [100.12], recent_signed_volume=500)[0].side == OrderSide.BUY


def test_institutional_reposts_a_passive_child_instead_of_waiting_for_the_next_slice():
    agent = InstitutionalAgent("INST_WORK", target_quantity=10_000, execution_window=1_200,
                               slice_interval=60, max_slice_size=500, start_after_seconds=0.0)
    agent.side = OrderSide.BUY
    first = agent.decide_action(_state(current_time=61.0))[0]
    assert first.order_type == OrderType.LIMIT

    again = agent.decide_action(_state(current_time=63.0, mid_price=100.03, current_price=100.03))  # child gone

    assert [(o.side, o.order_type, o.price) for o in again] == [(OrderSide.BUY, OrderType.LIMIT, 100.02)]


def test_noise_flow_arrives_in_same_side_runs():
    agent = NoiseAgent("NOISE_RUNS", order_rate=1.0)
    agent.set_random_seed(5)

    sides = [o.side for _ in range(600) for o in agent.decide_action(_state())]
    repeats = sum(a == b for a, b in zip(sides, sides[1:])) / (len(sides) - 1)

    assert 0.6 < repeats < 0.9  # traders split orders, so signs persist
    assert 0.35 < sides.count(OrderSide.BUY) / len(sides) < 0.65


def _noise_orders(position, rounds=600):
    agent = NoiseAgent("NOISE_CROWD", order_rate=1.0)
    agent.set_random_seed(9)
    agent.position = position
    return [o for _ in range(rounds) for o in agent.decide_action(_state())]


def test_noise_order_sizes_do_not_depend_on_what_the_crowd_already_holds():
    share = {p: sum(o.quantity == 100 for o in _noise_orders(p)) / 600 for p in (0, 900)}

    assert share[0] > 0.4  # one round lot is the most common order there is
    assert share[900] > 0.4


def test_noise_crowd_sells_again_what_it_bought():
    sides = [o.side for o in _noise_orders(position=1_300)]

    assert sides.count(OrderSide.SELL) > 0.7 * len(sides)


def test_hft_loses_most_races_for_a_stale_quote_to_other_firms():
    agent = HFTAgent("HFT_RACE", model_error_ticks=0.0)
    agent.set_random_seed(3)
    taken = 0
    for i in range(400):
        state = _state(best_bid=99.99, best_ask=100.01, reference_price=100.05 + i * 1e-6)
        first = [o for o in agent.decide_action(state) if o.order_type == OrderType.IOC]
        again = [o for o in agent.decide_action(state) if o.order_type == OrderType.IOC]
        assert not again  # one race per piece of news, not a new try at every wake-up
        taken += bool(first)

    assert 0.15 < taken / 400 < 0.35


def test_hft_model_is_good_but_not_perfect():
    agent = HFTAgent("HFT_MODEL", race_win=0.0)
    agent.set_random_seed(3)
    sides = [o.side for i in range(400) for o in agent.decide_action(
        _state(best_bid=99.99, best_ask=100.01, reference_price=100.004 + i * 1e-6))]

    assert 0.05 < sides.count(OrderSide.SELL) / len(sides) < 0.45  # usually right, sometimes wrong


def test_liquidity_trader_only_takes_on_orders_it_can_finish():
    agent = LiquidityTraderAgent("LT_FULL", start_probability=1.0)
    agent.set_random_seed(4)
    agent.position = agent.risk_profile.max_inventory - 500  # nearly as long as it may get

    for _ in range(50):
        agent.decide_action(_state())
        assert agent._active_side == OrderSide.SELL  # room to buy only 500: it would freeze half-done
        agent._active_side, agent._remaining_parent_qty = None, 0


def test_noise_trades_more_per_wakeup_when_the_market_is_busiest():
    def orders(activity):
        agent = NoiseAgent("NOISE_RUSH")
        agent.set_random_seed(6)
        return sum(len(agent.decide_action(_state(activity_multiplier=activity))) for _ in range(2_000))

    assert 2.5 < orders(12.0) / orders(1.0) < 3.5


def test_part_of_the_noise_crowd_always_decides_for_itself():
    assert CONTINUE_ORDER + FOLLOW_CROWD <= 0.9  # otherwise a big crowd only ever chases itself


def test_a_price_move_does_not_multiply_the_closing_rush():
    def orders(**state):
        agent = NoiseAgent("NOISE_FEEDBACK")
        agent.set_random_seed(6)
        return sum(len(agent.decide_action(_state(**state))) for _ in range(2_000))

    rush = orders(activity_multiplier=12.0)
    assert orders(activity_multiplier=12.0, recent_price_change=0.0004) < 1.2 * rush  # else moves feed on themselves
