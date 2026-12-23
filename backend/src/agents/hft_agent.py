"""HFT agent — sub-second microstructure scalper that stays close to flat."""

import math
from typing import List, Dict, Optional
from .base_agent import BaseAgent, TAKER_FEE_PER_SHARE
from .risk import TICK, AgentRiskProfile
from ..market.order import Order, OrderSide, OrderType


class HFTAgent(BaseAgent):
    """
    Passive market maker that leans on the touch imbalance. When one side of
    the book is much thinner, the microprice sits near it and the next mid move
    is predictable, so the agent quotes only the favoured side (improving a
    wide spread by a tick, joining a tight one) and earns the maker rebate.

    It crosses to enter only to pick off a quote the public reference has already
    left behind by more than the fee plus a tick. A queue about to clear is not
    enough: that move is usually one tick, which costs eat. Positions are held
    for seconds with a passive exit at the far touch; it crosses only to cut a
    loss (tick stop), a clearly reversed signal, or a stale position.
    """

    def __init__(
        self,
        agent_id: str,
        initial_capital: float = 5_000_000.0,
        position_limit: int = 1000,
        signal_threshold: float = 0.5,
        reversal_threshold: float = 0.95,
        stop_ticks: int = 5,
        max_hold_seconds: float = 90.0,
        race_win: float = 0.25,
        model_error_ticks: float = 0.95,
    ) -> None:
        super().__init__(agent_id, "HFT", initial_capital)
        self.wakeup_interval = 0.2
        self.position_limit = position_limit
        self.signal_threshold = signal_threshold
        self.reversal_threshold = reversal_threshold
        self.stop_ticks = stop_ticks
        self.max_hold_seconds = max_hold_seconds
        self.race_win = race_win
        self.model_error_ticks = model_error_ticks
        self._entry_time: Optional[float] = None
        self._raced: Optional[float] = None  # the last public value it raced for
        self._priced: Optional[float] = None  # the public value its current error belongs to
        self._error = 0.0
        self.risk_profile = AgentRiskProfile(
            max_inventory=position_limit,
            base_order_size=200,
            min_order_size=10,
            participation_rate=0.04,
            max_active_orders=2,
            stale_ticks=1,
        )

    def _with_model_error(self, market_state: Dict) -> Dict:
        """The state as this firm's pricing model sees it: right on average, off by about a tick each time."""
        reference = market_state.get("reference_price")
        if reference is None:
            return market_state
        if reference != self._priced:
            self._priced, self._error = reference, self.rng.gauss(0.0, self.model_error_ticks * TICK)
        return {**market_state, "reference_price": reference + self._error}

    def _signal(self, market_state: Dict) -> float:
        """Fair-value offset from mid in half-spreads: +1 means it sits on the ask."""
        half = max(TICK / 2, float(market_state.get("spread") or TICK) / 2)
        return (self._fair_value(market_state) - self._mid(market_state)) / half

    def _stale_quote_order(self, market_state: Dict) -> Optional[Order]:
        """Latency arbitrage: take a touch price the public reference has moved through.

        Many firms see the same gap, so each piece of news is one race and most are lost.
        """
        reference = market_state.get("reference_price")
        best_bid, best_ask = market_state.get("best_bid"), market_state.get("best_ask")
        if reference is None or best_bid is None or best_ask is None:
            return None
        cost = TAKER_FEE_PER_SHARE + TICK
        if reference - best_ask > cost:
            side, limit = OrderSide.BUY, math.floor((reference - cost) / TICK) * TICK
        elif best_bid - reference > cost:
            side, limit = OrderSide.SELL, math.ceil((reference + cost) / TICK) * TICK
        else:
            return None
        if reference == self._raced:
            return None
        self._raced = reference
        if self.rng.random() >= self.race_win:
            return None  # another firm got there first
        return self._entry_order(market_state, side, OrderType.IOC, round(limit, 2), aggression=2.0)

    @classmethod
    def _passive_price(cls, market_state: Dict, side: OrderSide) -> float:
        """Join a one-tick touch, or improve a wider one by a tick; never quote through fair value."""
        best_bid, best_ask = market_state.get("best_bid"), market_state.get("best_ask")
        mid = BaseAgent._mid(market_state)
        if best_bid is None or best_ask is None:
            best_bid, best_ask = mid - TICK, mid + TICK
        improve = TICK if best_ask - best_bid > TICK + 1e-9 else 0.0
        fair = cls._fair_value(market_state) / TICK
        if side == OrderSide.BUY:
            return round(min(best_bid + improve, math.floor(fair + 1e-6) * TICK), 2)
        return round(max(best_ask - improve, math.ceil(fair - 1e-6) * TICK), 2)

    def _must_exit(self, market_state: Dict, signal: float) -> bool:
        if self.position == 0:
            return False
        sign = 1 if self.position > 0 else -1
        pnl_ticks = sign * (self._mid(market_state) - self.avg_entry_price) / TICK
        held = float(market_state.get("current_time", 0.0)) - (self._entry_time or 0.0)
        return (
            pnl_ticks <= -self.stop_ticks
            or held >= self.max_hold_seconds
            or sign * signal <= -self.reversal_threshold
        )

    def decide_action(self, market_state: Dict) -> List[Order]:
        closing = self._close_out(market_state)
        if closing is not None:
            return closing
        market_state = self._with_model_error(market_state)
        now = float(market_state.get("current_time", 0.0))
        signal = self._signal(market_state)

        if self.position != 0:
            if self._entry_time is None:
                self._entry_time = now
            if self._must_exit(market_state, signal):
                order = self._exit_order(market_state, self._mid(market_state), aggression=2.0)
                return [order] if order is not None else []
            if self.active_orders:
                return []
            side = OrderSide.SELL if self.position > 0 else OrderSide.BUY
            return [Order(
                agent_id=self.agent_id,
                side=side,
                order_type=OrderType.POST_ONLY,
                price=self._passive_price(market_state, side),
                quantity=abs(self.position),
            )]

        self._entry_time = None
        stale_quote = self._stale_quote_order(market_state)
        if stale_quote is not None:
            return [stale_quote]
        if self.active_orders or abs(signal) < self.signal_threshold:
            return []
        side = OrderSide.BUY if signal > 0 else OrderSide.SELL
        order = self._entry_order(
            market_state, side, OrderType.POST_ONLY, self._passive_price(market_state, side), aggression=0.6
        )
        return [order] if order is not None else []

    def cancel_for_state(self, market_state: Dict) -> List[str]:
        """Pull resting quotes once the touch moves away or the signal no longer backs them."""
        if not self.active_orders:
            return []
        market_state = self._with_model_error(market_state)
        signal = self._signal(market_state)
        if self.position == 0:
            backed = all(
                (signal if order.side == OrderSide.BUY else -signal) >= self.signal_threshold
                for order in self.active_orders.values()
            )
        else:
            backed = not self._must_exit(market_state, signal)
        stale = self.risk_profile.should_reprice(
            self.active_orders,
            target_bid=self._passive_price(market_state, OrderSide.BUY),
            target_ask=self._passive_price(market_state, OrderSide.SELL),
        )
        fair = self._fair_value(market_state)
        exposed = any(  # fair value has moved through the quote: whoever hits it now is right
            order.price > fair + TICK / 2 if order.side == OrderSide.BUY else order.price < fair - TICK / 2
            for order in self.active_orders.values()
        )
        return self.cancel_all_active_orders() if stale or exposed or not backed else []

    def reset(self) -> None:
        super().reset()
        self._entry_time = None
