"""Retail agent — an occasional small trader with its own chart, patience and biases."""

from typing import List, Dict
from collections import deque
from .base_agent import BaseAgent
from .risk import AgentRiskProfile
from ..market.order import Order, OrderSide, OrderType


class RetailAgent(BaseAgent):
    """
    Trades now and then, more often right after the price has visibly moved, and
    usually in the direction of its own moving-average trend. Every trader draws
    its own chart speed, so the crowd does not act in unison.

    Gets out at the stop, at the take-profit, or when it loses interest. It sells
    winners about 1.5 times as readily as losers: the disposition effect, at the
    ratio Odean (1998) measured in real brokerage accounts.
    """

    def __init__(
        self,
        agent_id: str,
        initial_capital: float = 50_000.0,
        stop_loss: float = 0.02,
        take_profit: float = 0.05,
        order_size: int = 100,
        seconds_between_trades: float = 600.0,
        patience_seconds: float = 900.0,
    ) -> None:
        super().__init__(agent_id, "Retail", initial_capital)
        self.wakeup_interval = 2.0
        self.stop_loss = stop_loss
        self.take_profit = take_profit
        self.order_size = order_size
        self.seconds_between_trades = seconds_between_trades
        self.patience_seconds = patience_seconds
        self._price_history: deque = deque(maxlen=120)
        self._stop_armed: bool = False
        self._leaving: bool = False  # decided to close; keep selling until flat
        self._pick_chart()
        self.risk_profile = AgentRiskProfile(
            max_inventory=max(500, order_size * 10),
            base_order_size=order_size,
            min_order_size=max(1, order_size // 5),
            participation_rate=0.15,
            max_active_orders=1,
            stale_ticks=5,
        )

    def decide_action(self, market_state: Dict) -> List[Order]:
        price = self._mid(market_state)
        self._price_history.append(price)
        orders: List[Order] = []

        # Arm a resting stop once, so the venue triggers it the instant price
        # breaches — not on the next wakeup, several stale ticks later.
        if self.position != 0 and self.avg_entry_price > 0 and not self._stop_armed:
            self._stop_armed = True
            long_position = self.position > 0
            trigger = self.avg_entry_price * (
                1 - self.stop_loss if long_position else 1 + self.stop_loss
            )
            orders.append(
                Order(
                    agent_id=self.agent_id,
                    side=OrderSide.SELL if long_position else OrderSide.BUY,
                    order_type=OrderType.STOP,
                    price=round(trigger, 2),
                    quantity=abs(self.position),
                )
            )
        if self.position == 0:
            self._stop_armed = self._leaving = False
            return orders + self._maybe_enter(market_state, price)

        if self._leaving or self._wants_out(price):
            self._leaving = True
            order = self._exit_order(market_state, price, aggression=1.2)
            if order is not None:
                orders.append(order)
        return orders

    def _pick_chart(self) -> None:
        self._fast = self.rng.randint(8, 25)
        self._slow = self._fast * self.rng.randint(2, 4)

    def _wants_out(self, price: float) -> bool:
        gain = (price - self.avg_entry_price) / self.avg_entry_price * (1 if self.position > 0 else -1)
        if gain >= self.take_profit:
            return True
        eagerness = 1.2 if gain > 0 else 0.8
        return self.rng.random() < eagerness * self.wakeup_interval / self.patience_seconds

    def _maybe_enter(self, market_state: Dict, price: float) -> List[Order]:
        attention = 1.0 + min(4.0, abs(float(market_state.get("recent_price_change") or 0.0)) / 0.0003)
        if self.rng.random() >= attention * self.wakeup_interval / self.seconds_between_trades:
            return []
        prices = list(self._price_history)
        fast, slow = prices[-self._fast:], prices[-self._slow:]
        trend = sum(fast) / len(fast) - sum(slow) / len(slow)
        follows_chart = trend != 0 and self.rng.random() < 0.7
        buy = trend > 0 if follows_chart else self.rng.random() < 0.5
        order = self._entry_order(
            market_state,
            OrderSide.BUY if buy else OrderSide.SELL,
            OrderType.MARKET,
            price,
            aggression=self.rng.uniform(0.2, 2.0),
        )
        return [order] if order is not None else []

    def reset(self) -> None:
        super().reset()
        self._price_history.clear()
        self._stop_armed = self._leaving = False
        self._pick_chart()
