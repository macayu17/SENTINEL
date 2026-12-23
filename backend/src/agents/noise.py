"""Noise agent — generates random orders at a configurable rate."""

from typing import List, Dict
from .base_agent import MAX_WAKEUP_PACE, BaseAgent
from .risk import TICK, AgentRiskProfile, displayed_depth_for_side, round_lot
from ..market.order import Order, OrderSide, OrderType

FOLLOW_CROWD = 0.55    # chance an order goes with the last ten seconds of flow
CONTINUE_ORDER = 0.30  # chance it is another slice of the same trader's order


class NoiseAgent(BaseAgent):
    """
    A stream of small unrelated traders with no view on value.
    50% market orders, 50% limit orders, mostly around 100 shares with a few larger.
    Each trader splits its orders and the crowd leans with recent flow, so buys
    follow buys as they do in real trade data. Activity jumps after price moves
    (attention-driven trading), and passive orders sit mostly at the first tick
    with a thinning tail, as in real limit-order data.
    """

    def __init__(
        self,
        agent_id: str,
        initial_capital: float = 100_000.0,
        order_rate: float = 0.06,
        min_size: int = 10,
        max_size: int = 200,
    ) -> None:
        super().__init__(agent_id, "Noise", initial_capital)
        self.wakeup_interval = 1.0
        self.order_rate = order_rate
        self.min_size = min_size
        self.max_size = max_size
        self._side: OrderSide | None = None  # side of the last order: the next is often its continuation
        self.risk_profile = AgentRiskProfile(
            max_inventory=max(1_500, max_size * 8),
            base_order_size=max_size,
            min_order_size=min_size,
            participation_rate=0.15,
            max_active_orders=2,
            stale_ticks=5,
        )

    def decide_action(self, market_state: Dict) -> List[Order]:
        price = self._mid(market_state)
        orders: List[Order] = []

        move = abs(float(market_state.get("recent_price_change") or 0.0))
        attention = 1.0 + min(3.0, (move / 0.0004) ** 2)
        rush = max(1.0, float(market_state.get("activity_multiplier") or 1.0) / MAX_WAKEUP_PACE)
        if self.rng.random() > self.order_rate * max(attention, rush):
            return orders

        side = self._side = self._pick_side(market_state)
        volatility = float(market_state.get("volatility", 0.0) or 0.0)
        max_child = self.risk_profile.target_size(
            side=side,
            position=0,  # a crowd of strangers: what others hold does not shrink the next order
            available_depth=displayed_depth_for_side(market_state, side),
            volatility=volatility,
            active_orders=self.active_orders,
            aggression=self.rng.uniform(0.6, 1.4),
        )
        max_child = min(max_child, self.risk_profile.remaining_capacity(side, self.position, self.active_orders))
        if max_child <= 0:
            return orders
        # Many real trades are for exactly one round lot; the rest have a long tail.
        draw = 100 if self.rng.random() < 0.5 else self.rng.lognormvariate(4.4, 0.8)
        size = int(min(self.max_size, max(self.min_size, draw)))
        size = round_lot(min(size, max_child), max_child)

        # 50% market, 50% limit
        if self.rng.random() < 0.5:
            orders.append(
                Order(
                    agent_id=self.agent_id,
                    side=side,
                    order_type=OrderType.MARKET,
                    price=price,
                    quantity=size,
                )
            )
        else:
            # Passive background liquidity belongs near the touch, not deep in the book.
            offset = min(3, 1 + int(self.rng.expovariate(1.2))) * TICK
            limit_price = round(
                price - offset if side == OrderSide.BUY else price + offset, 2
            )
            orders.append(
                Order(
                    agent_id=self.agent_id,
                    side=side,
                    order_type=OrderType.LIMIT,
                    price=limit_price,
                    quantity=size,
                )
            )

        return orders

    def _pick_side(self, market_state: Dict) -> OrderSide:
        if self.rng.random() < self.risk_profile.inventory_ratio(self.position) ** 2:
            return OrderSide.SELL if self.position > 0 else OrderSide.BUY  # earlier buyers sell again
        draw = self.rng.random()
        flow = float(market_state.get("recent_signed_volume") or 0.0)
        if draw < CONTINUE_ORDER and self._side is not None:
            return self._side
        if draw > 1 - FOLLOW_CROWD and flow:
            return OrderSide.BUY if flow > 0 else OrderSide.SELL
        return self.rng.choice([OrderSide.BUY, OrderSide.SELL])

    def reset(self) -> None:
        super().reset()
        self._side = None
