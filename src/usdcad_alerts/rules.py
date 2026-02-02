from __future__ import annotations

from . import config


def evaluate_tradeability(event: dict, market_ctx: dict, neighbor_events: list[dict]) -> dict:
    reasons: list[str] = []

    if not market_ctx.get("available"):
        reasons.append(f"Price context unavailable: {market_ctx.get('reason', 'unknown')}")
    else:
        spread_pips = float(market_ctx.get("spread_pips", 0.0) or 0.0)
        if spread_pips > config.get_spread_max_pips():
            reasons.append(
                f"Spread too wide ({spread_pips:.1f} pips > {config.get_spread_max_pips():.1f})."
            )

        atr_pips = float(market_ctx.get("atr_pips", 0.0) or 0.0)
        move = abs(float(market_ctx.get("move_since_session_open_pips", 0.0) or 0.0))
        extended_limit = config.get_atr_mult_extended() * atr_pips
        if atr_pips > 0 and move > extended_limit:
            reasons.append(
                f"Already extended ({move:.1f} pips > {config.get_atr_mult_extended():.1f}x ATR)."
            )

    importance = int(event.get("importance", 0) or 0)
    if importance < config.get_no_trade_importance_min():
        reasons.append(
            f"Importance below threshold ({importance} < {config.get_no_trade_importance_min()})."
        )

    overlap_min = config.get_no_trade_if_overlap_min()
    overlap = []
    for candidate in neighbor_events:
        if candidate is event:
            continue
        if int(candidate.get("importance", 0) or 0) < 3:
            continue
        delta = abs(
            (candidate["datetime_et"] - event["datetime_et"]).total_seconds()
        ) / 60.0
        if delta <= overlap_min:
            overlap.append(candidate.get("event", "Unknown event"))

    if overlap:
        reasons.append("Overlapping high-impact releases nearby.")

    return {
        "tradeable": len(reasons) == 0,
        "reasons": reasons,
    }
