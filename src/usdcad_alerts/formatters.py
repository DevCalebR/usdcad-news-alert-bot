from datetime import datetime

from . import config


def _fmt_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M ET")


def _fmt_value(label: str, value) -> str:
    if value is None:
        return f"{label}: n/a"
    return f"{label}: {value}"


def _market_context_lines(ctx: dict) -> list[str]:
    if not ctx.get("available"):
        return [f"Market context: unavailable ({ctx.get('reason', 'unknown')})"]
    return [
        (
            "Market: price={:.5f} spread={:.2f}p ATR={:.1f}p extension={:.2f}x"
        ).format(
            float(ctx.get("current_price", 0.0)),
            float(ctx.get("spread_pips", 0.0)),
            float(ctx.get("atr_pips", 0.0)),
            float(ctx.get("extension_ratio", 0.0)),
        )
    ]


def format_event_line(event: dict, weight: float) -> str:
    return (
        f"{_fmt_time(event['datetime_et'])} | {event['country']} | {event['event']} "
        f"| importance {event['importance']} | weight {weight:.1f}"
    )


def _conditional_plan(event: dict) -> list[str]:
    is_us = str(event.get("country", "")).lower().startswith("united states")
    buy_if_upside = "BUY USD/CAD" if is_us else "SELL USD/CAD"
    sell_if_downside = "SELL USD/CAD" if is_us else "BUY USD/CAD"
    return [
        "Plan: CONDITIONAL PLAN",
        f"- If actual beats forecast materially: prefer {buy_if_upside}",
        f"- If actual misses forecast materially: prefer {sell_if_downside}",
        "- Invalidation: skip if first 1m move is already stretched (>12 pips).",
        f"- Invalidation: skip if spread widens above {config.get_spread_max_pips():.1f} pips.",
    ]


def _plan_lines(event: dict, tradeability: dict) -> list[str]:
    if not tradeability.get("tradeable"):
        lines = ["Plan: NO-TRADE"]
        lines.extend([f"- {reason}" for reason in tradeability.get("reasons", [])])
        return lines

    if config.get_plan_mode() == "bias_only":
        return ["Plan: Bias-only mode enabled. Wait for confirmation before any action."]
    return _conditional_plan(event)


def format_pre_event_alert(event: dict, ctx: dict, bias: dict, minutes: int, tradeability: dict) -> str:
    lines = [
        f"USD/CAD ALERT (T-{minutes}m)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        f"Importance: {event.get('importance', 'n/a')}",
        _fmt_value("Forecast", event.get("forecast")),
        _fmt_value("Previous", event.get("previous")),
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
    ]
    lines.extend(_market_context_lines(ctx))
    lines.extend(_plan_lines(event, tradeability))
    return "\n".join(lines)


def format_during_event_alert(event: dict, ctx: dict, bias: dict, tradeability: dict) -> str:
    lines = [
        "USD/CAD ALERT (NOW)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        f"Importance: {event.get('importance', 'n/a')}",
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
        "During: Awaiting actual; manage risk; watch first 1-5m volatility.",
    ]
    lines.extend(_market_context_lines(ctx))
    lines.extend(_plan_lines(event, tradeability))
    return "\n".join(lines)


def format_post_event_alert(
    event: dict,
    ctx: dict,
    bias: dict,
    tradeability: dict,
    reaction_pips: float | None = None,
) -> str:
    lines = [
        "USD/CAD ALERT (POST +10m)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
    ]
    lines.extend(_market_context_lines(ctx))
    if reaction_pips is None:
        lines.append("Reaction check: price reaction unavailable.")
    else:
        direction = "up" if reaction_pips > 0 else "down" if reaction_pips < 0 else "flat"
        lines.append(f"Reaction check: USD/CAD {direction} {reaction_pips:.1f} pips since T0.")
    lines.extend(_plan_lines(event, tradeability))
    return "\n".join(lines)
