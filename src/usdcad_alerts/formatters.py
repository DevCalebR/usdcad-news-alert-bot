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


def format_calendar_source_line(provider: str, meta: dict | None) -> str:
    source = str((meta or {}).get("calendar_source") or "unavailable")
    provider_name = str(provider or "forexfactory")
    age = (meta or {}).get("calendar_source_age_minutes")
    cache_stale = bool((meta or {}).get("cache_stale"))
    if source == "snapshot" and age is not None:
        return f"Calendar source: snapshot age={int(age)}m"
    if source == "cache" and age is not None:
        if cache_stale:
            return f"Calendar source: cache (stale) age={int(age)}m"
        return f"Calendar source: cache ({provider_name}) age={int(age)}m"
    return f"Calendar source: {source} ({provider_name})"


def _append_calendar_source_if_enabled(lines: list[str], event: dict) -> None:
    if not config.get_calendar_include_source_in_alerts():
        return
    source_line = event.get("calendar_source_line")
    if source_line:
        lines.append(str(source_line))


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


def _event_type(event: dict) -> str | None:
    name = str(event.get("event", "")).upper()
    country = str(event.get("country", "")).upper()
    if "UNITED STATES" in country:
        if "CPI" in name or "INFLATION" in name:
            return "US_CPI"
        if "NON-FARM" in name or "NONFARM" in name or "NFP" in name:
            return "US_NFP"
        if "FOMC" in name and ("RATE" in name or "INTEREST" in name):
            return "FOMC_RATE"
    if "CANADA" in country:
        if "CPI" in name or "INFLATION" in name:
            return "CA_CPI"
        if "EMPLOYMENT" in name or "UNEMPLOYMENT" in name:
            return "CA_JOBS"
        if ("BOC" in name or "BANK OF CANADA" in name) and "RATE" in name:
            return "BOC_RATE"
    return None


def _macro_direction(macro: dict) -> int:
    action = str(macro.get("action", "")).upper()
    if "BUY USD/CAD" in action:
        return 1
    if "SELL USD/CAD" in action:
        return -1
    return 0


def _heuristic_line(event: dict, macro: dict | None) -> str | None:
    if not config.get_event_heuristics_enabled():
        return None
    if not macro or not macro.get("enabled"):
        return None
    event_type = _event_type(event)
    if not event_type:
        return None
    direction = _macro_direction(macro)

    if event_type == "US_CPI":
        if direction > 0:
            return "Heuristic: US CPI + bullish USD macro: upside USD/CAD risk on hot print; volatility elevated."
        if direction < 0:
            return "Heuristic: US CPI + bearish USD macro: downside USD/CAD risk on soft print; volatility elevated."
        return "Heuristic: US CPI: inflation surprise can move USD/CAD; volatility elevated."
    if event_type == "US_NFP":
        if direction > 0:
            return "Heuristic: US NFP + bullish USD macro: upside USD/CAD risk on strong jobs; volatility elevated."
        if direction < 0:
            return "Heuristic: US NFP + bearish USD macro: downside USD/CAD risk on weak jobs; volatility elevated."
        return "Heuristic: US NFP: jobs surprise can move USD/CAD; volatility elevated."
    if event_type == "FOMC_RATE":
        if direction > 0:
            return "Heuristic: FOMC rate decision: volatility high; bias aligns with bullish USD rate-diff."
        if direction < 0:
            return "Heuristic: FOMC rate decision: volatility high; bias aligns with bearish USD rate-diff."
        return "Heuristic: FOMC rate decision: volatility high; bias follows rate-diff regime."
    if event_type == "CA_CPI":
        if direction > 0:
            return "Heuristic: Canada CPI + bullish USD macro: downside CAD risk; upside USD/CAD on soft CPI."
        if direction < 0:
            return "Heuristic: Canada CPI + bearish USD macro: CAD support risk; downside USD/CAD on firm CPI."
        return "Heuristic: Canada CPI: CPI surprise can move USD/CAD; volatility elevated."
    if event_type == "CA_JOBS":
        if direction > 0:
            return "Heuristic: Canada jobs + bullish USD macro: downside CAD risk; upside USD/CAD on weak jobs."
        if direction < 0:
            return "Heuristic: Canada jobs + bearish USD macro: CAD support risk; downside USD/CAD on strong jobs."
        return "Heuristic: Canada jobs: jobs surprise can move USD/CAD; volatility elevated."
    if event_type == "BOC_RATE":
        if direction > 0:
            return "Heuristic: BoC rate decision: volatility high; bias aligns with bullish USD rate-diff."
        if direction < 0:
            return "Heuristic: BoC rate decision: volatility high; bias aligns with bearish USD rate-diff."
        return "Heuristic: BoC rate decision: volatility high; bias follows rate-diff regime."
    return None


def _macro_lines(macro: dict | None) -> list[str]:
    if not macro or not macro.get("enabled"):
        return []
    drivers = macro.get("drivers") or {}
    if not drivers:
        return []
    lines = [
        "",
        f"Macro bias: {macro.get('action', 'NEUTRAL')} | Macro conf: {macro.get('confidence', 0.0):.2f}",
    ]
    top_drivers = macro.get("top_drivers") or []
    if top_drivers:
        lines.append(f"Macro drivers: {', '.join(top_drivers)}")
    warnings = macro.get("warnings") or []
    if warnings:
        lines.append(f"Macro warnings: {'; '.join(warnings)}")
    return lines


def format_pre_event_alert(
    event: dict,
    ctx: dict,
    bias: dict,
    minutes: int,
    tradeability: dict,
    macro: dict | None = None,
) -> str:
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
    plan_lines = _plan_lines(event, tradeability)
    heuristic = _heuristic_line(event, macro)
    if heuristic:
        plan_lines.append(heuristic)
    lines.extend(plan_lines)
    lines.extend(_macro_lines(macro))
    _append_calendar_source_if_enabled(lines, event)
    return "\n".join(lines)


def format_during_event_alert(
    event: dict,
    ctx: dict,
    bias: dict,
    tradeability: dict,
    macro: dict | None = None,
) -> str:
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
    lines.extend(_macro_lines(macro))
    _append_calendar_source_if_enabled(lines, event)
    return "\n".join(lines)


def format_post_event_alert(
    event: dict,
    ctx: dict,
    bias: dict,
    tradeability: dict,
    reaction_pips: float | None = None,
    macro: dict | None = None,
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
    lines.extend(_macro_lines(macro))
    _append_calendar_source_if_enabled(lines, event)
    return "\n".join(lines)
