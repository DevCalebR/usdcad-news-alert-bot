from datetime import datetime


def _fmt_time(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M ET")


def _fmt_value(label: str, value) -> str:
    if value is None:
        return f"{label}: n/a"
    return f"{label}: {value}"


def format_event_line(event: dict, weight: float) -> str:
    return (
        f"{_fmt_time(event['datetime_et'])} | {event['country']} | {event['event']} "
        f"| importance {event['importance']} | weight {weight:.1f}"
    )


def format_pre_event_alert(event: dict, ctx: dict, bias: dict, minutes: int) -> str:
    lines = [
        f"USD/CAD ALERT (T-{minutes}m)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        _fmt_value("Forecast", event.get("forecast")),
        _fmt_value("Previous", event.get("previous")),
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
        f"Expected volatility: {bias['expected_volatility']}",
    ]
    if bias["no_trade_conditions"]:
        lines.append("No-trade: " + "; ".join(bias["no_trade_conditions"]))
    if ctx.get("enabled"):
        lines.append(
            "Levels: close={:.5f} PDH={:.5f} PDL={:.5f} ATR(H1,14)={:.5f}".format(
                ctx["last_close"],
                ctx["prior_day_high"],
                ctx["prior_day_low"],
                ctx["atr_h1_14"],
            )
        )
    lines.append("Plan before: " + " | ".join(bias["plan_before"]))
    return "\n".join(lines)


def format_during_event_alert(event: dict, ctx: dict, bias: dict) -> str:
    lines = [
        "USD/CAD ALERT (NOW)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
        "Plan during: " + " | ".join(bias["plan_during"]),
    ]
    if ctx.get("enabled"):
        lines.append(
            "Levels: close={:.5f} PDH={:.5f} PDL={:.5f} ATR(H1,14)={:.5f}".format(
                ctx["last_close"],
                ctx["prior_day_high"],
                ctx["prior_day_low"],
                ctx["atr_h1_14"],
            )
        )
    return "\n".join(lines)


def format_post_event_alert(event: dict, ctx: dict, bias: dict) -> str:
    lines = [
        "USD/CAD ALERT (POST +10m)",
        f"Event: {event['event']} ({event['country']})",
        f"Time (ET): {_fmt_time(event['datetime_et'])}",
        f"Bias: {bias['bias']} | Confidence: {bias['confidence']:.2f}",
        "Plan after: " + " | ".join(bias["plan_after"]),
    ]
    if ctx.get("enabled"):
        lines.append(
            "Levels: close={:.5f} PDH={:.5f} PDL={:.5f} ATR(H1,14)={:.5f}".format(
                ctx["last_close"],
                ctx["prior_day_high"],
                ctx["prior_day_low"],
                ctx["atr_h1_14"],
            )
        )
    return "\n".join(lines)
