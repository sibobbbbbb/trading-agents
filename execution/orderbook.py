"""Pure order-book / funding helpers for live execution friction (T5).

Kept I/O-free so the depth-guard and funding-netting logic is unit-testable; the
live exchange calls live in order_executor / sl_tp_manager.
"""
from __future__ import annotations


def depth_notional_within(levels: list, ref_price: float, max_deviation: float, side: str) -> float:
    """Sum of price*qty for order-book levels within MAX_ENTRY_DEVIATION of ref_price.

    side="buy" consumes asks up to ref*(1+dev); side="sell" consumes bids down to
    ref*(1-dev). Levels outside the band are too far to fill at acceptable slippage.
    """
    band_hi = ref_price * (1 + max_deviation)
    band_lo = ref_price * (1 - max_deviation)
    total = 0.0
    for price, qty in levels:
        price = float(price)
        qty = float(qty)
        if side == "buy" and price <= band_hi:
            total += price * qty
        elif side == "sell" and price >= band_lo:
            total += price * qty
    return total


def cap_notional_to_depth(intended_notional: float, depth_notional: float,
                          max_fraction: float) -> tuple[float, str | None]:
    """Cap an intended notional to max_fraction of available depth.

    Returns (allowed_notional, reason). If there is no usable depth, returns
    (0.0, "insufficient book depth"); otherwise shrinks when over the cap.
    """
    cap = depth_notional * max_fraction
    if cap <= 0:
        return 0.0, "insufficient book depth"
    if intended_notional > cap:
        return cap, None
    return intended_notional, None


def net_pnl_with_funding(gross_pnl: float, funding_paid: float) -> float:
    """Realised PnL net of funding. funding_paid > 0 = cost (reduces PnL)."""
    return gross_pnl - funding_paid
