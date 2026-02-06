from __future__ import annotations

from fx_engine.config import thresholds
from fx_engine.core.range_mode import RangeEdgeProximity, range_edge_proximity
from fx_engine.models.schemas import (
    CatalystState,
    DecisionState,
    RegimeState,
    StructureState,
    VolatilityState,
)
from fx_engine.ops.expectancy import match_expectancy

_INFO_SPEAKER_KEYWORDS = (
    "powell",
    "fed chair",
    "fomc chair",
    "lagarde",
    "ecb president",
    "bailey",
    "boe governor",
    "boe gov",
    "bank of england governor",
    "ueda",
    "boj governor",
    "boj gov",
    "bank of japan governor",
    "boc governor",
    "boc gov",
    "bank of canada governor",
)


def _info_event_matches_speaker_keyword(event_name: str | None) -> bool:
    if not event_name:
        return False
    hay = event_name.lower()
    return any(keyword in hay for keyword in _INFO_SPEAKER_KEYWORDS)


def should_alert(
    *,
    regime: RegimeState,
    structure: StructureState,
    catalyst: CatalystState,
    volatility: VolatilityState,
) -> DecisionState:
    gates: dict[str, bool] = {}

    trend_mode = structure.weekly_bias != "neutral"
    range_mode_enabled = bool(getattr(thresholds, "RANGE_MODE_ENABLED", False))
    range_mode = (not trend_mode) and range_mode_enabled

    # Always track availability gates.
    gates["regime_available"] = bool(regime.available)
    gates["structure_available"] = bool(structure.available)
    gates["catalyst_available"] = bool(catalyst.available)
    gates["volatility_available"] = bool(volatility.available)

    # Common gates.
    gates["macro_regime_ok"] = regime.regime != "Neutral_transition"
    gates["event_relevance_ok"] = catalyst.relevance_score >= float(catalyst.relevance_threshold)
    gates["spread_ok"] = "spread_wide" not in set(volatility.filters or [])
    gates["extension_ok"] = not bool(set(volatility.filters or []) & {"too_extended", "extreme_extension"})
    gates["blackout_ok"] = not bool(catalyst.within_blackout_window)
    gates["expectancy_ok"] = True

    expectancy_enabled = bool(getattr(thresholds, "EXPECTANCY_FILTER_ENABLED", False))
    if expectancy_enabled and catalyst.next_event is not None:
        pair = f"{regime.base_currency}_{regime.quote_currency}"
        exp = match_expectancy(pair=pair, event_name=catalyst.next_event.name)
        if exp.expected_abs_move_atr_60m is not None:
            gates["expectancy_ok"] = exp.expected_abs_move_atr_60m >= float(
                getattr(thresholds, "EXPECTANCY_MIN_ABS_MOVE_ATR_60M", 0.4)
            )

    range_prox: RangeEdgeProximity | None = None
    if trend_mode:
        gates["weekly_bias_ok"] = True
        gates["range_edge_ok"] = True
    elif range_mode:
        range_prox = range_edge_proximity(
            structure=structure,
            volatility=volatility,
            edge_atr_max=float(thresholds.RANGE_EDGE_ATR_MAX),
        )
        gates["range_edge_ok"] = range_prox.range_edge is not None
        gates["weekly_bias_ok"] = gates["range_edge_ok"]
    else:
        gates["weekly_bias_ok"] = False
        gates["range_edge_ok"] = False

    # Required gate set differs by mode.
    required: list[str] = [
        "regime_available",
        "structure_available",
        "volatility_available",
        "spread_ok",
        "extension_ok",
        "blackout_ok",
        "weekly_bias_ok",
    ]

    if trend_mode or not range_mode_enabled:
        # Trend-mode behavior unchanged; neutral weekly bias remains a hard suppress when range-mode is disabled.
        required.extend(["macro_regime_ok", "catalyst_available", "event_relevance_ok"])
    else:
        if bool(getattr(thresholds, "RANGE_MODE_REQUIRES_REGIME_NON_NEUTRAL", True)):
            required.append("macro_regime_ok")
        if bool(getattr(thresholds, "RANGE_MODE_REQUIRES_EVENT", True)):
            required.extend(["catalyst_available", "event_relevance_ok"])

    if expectancy_enabled and catalyst.next_event is not None:
        required.append("expectancy_ok")

    ok = all(bool(gates.get(k)) for k in required)

    # Deterministic suppression reasons (order matters for readability).
    reasons: list[str] = []
    if "regime_available" in required and not gates["regime_available"]:
        reasons.append("regime_unavailable")
    if "structure_available" in required and not gates["structure_available"]:
        reasons.append("structure_unavailable")
    if "catalyst_available" in required and not gates["catalyst_available"]:
        reasons.append("calendar_unavailable")
    if "volatility_available" in required and not gates["volatility_available"]:
        reasons.append("volatility_unavailable")
    if "macro_regime_ok" in required and not gates["macro_regime_ok"]:
        reasons.append("regime_neutral_transition")

    if structure.weekly_bias == "neutral" and not ok:
        reasons.append("weekly_bias_neutral")

    if "weekly_bias_ok" in required and not gates["weekly_bias_ok"] and not ok:
        # In range-mode, weekly bias is neutral by definition; we add extra detail.
        if range_mode:
            missing_inputs = range_prox is None or range_prox.dist_high_atr is None or range_prox.dist_low_atr is None
            if missing_inputs:
                reasons.append("range_mode_missing_levels")
            else:
                reasons.append("range_mode_not_near_edge")
    if "event_relevance_ok" in required and not gates["event_relevance_ok"]:
        reasons.append("relevance_below_threshold")
    if "expectancy_ok" in required and not gates["expectancy_ok"]:
        reasons.append("low_expectancy_event")
    if "spread_ok" in required and not gates["spread_ok"]:
        reasons.append("spread_wide")
    if "extension_ok" in required and not gates["extension_ok"]:
        if "extreme_extension" in set(volatility.filters or []):
            reasons.append("extreme_extension")
        else:
            reasons.append("too_extended")
    if "blackout_ok" in required and not gates["blackout_ok"]:
        reasons.append("within_event_blackout")

    if ok:
        if range_mode:
            message = format_range_mode_message(
                regime=regime,
                structure=structure,
                catalyst=catalyst,
                volatility=volatility,
                proximity=range_prox,
            )
        else:
            message = format_telegram_message(
                regime=regime,
                structure=structure,
                catalyst=catalyst,
                volatility=volatility,
            )
    else:
        message = None

    info_reasons: list[str] = []
    should_info_alert = False
    info_message: str | None = None
    should_daily_outlook = False
    daily_outlook_message: str | None = None

    info_event = catalyst.info_event or catalyst.next_event
    info_score = (
        catalyst.info_relevance_score
        if catalyst.info_relevance_score is not None
        else catalyst.relevance_score
    )
    info_tte = (
        catalyst.info_time_to_event_minutes
        if catalyst.info_time_to_event_minutes is not None
        else catalyst.time_to_event_minutes
    )

    info_condition = False
    if info_event is not None and info_tte is not None:
        if info_event.impact == "low":
            tier1 = _info_event_matches_speaker_keyword(info_event.name)
            info_condition = float(info_score) >= 0.65 or (tier1 and int(info_tte) <= 36 * 60)
        else:
            info_condition = (
                info_event.impact in {"high", "medium"}
                or float(info_score) >= 0.50
                or _info_event_matches_speaker_keyword(info_event.name)
            )

    if (
        bool(catalyst.available)
        and info_event is not None
        and info_tte is not None
        and int(info_tte) <= 72 * 60
        and info_condition
    ):
        should_info_alert = True
        if not gates.get("spread_ok", True):
            info_reasons.append("spread_wide")
        if not gates.get("extension_ok", True):
            if "extreme_extension" in set(volatility.filters or []):
                info_reasons.append("extreme_extension")
            else:
                info_reasons.append("too_extended")
        if not gates.get("weekly_bias_ok", True):
            if range_mode:
                missing_inputs = range_prox is None or range_prox.dist_high_atr is None or range_prox.dist_low_atr is None
                if missing_inputs:
                    info_reasons.append("range_mode_missing_levels")
                else:
                    info_reasons.append("range_mode_not_near_edge")
            else:
                info_reasons.append("weekly_bias_neutral")

        info_message = format_info_message(
            regime=regime,
            structure=structure,
            catalyst=catalyst,
            volatility=volatility,
            info_reasons=info_reasons,
        )

    if bool(regime.available) and bool(structure.available) and bool(volatility.available):
        should_daily_outlook = True
        daily_outlook_message = format_daily_outlook_message(
            regime=regime,
            structure=structure,
            catalyst=catalyst,
            volatility=volatility,
        )

    return DecisionState(
        should_alert=ok,
        reasons=reasons,
        gates=gates,
        telegram_message=message,
        should_info_alert=should_info_alert,
        info_reasons=info_reasons,
        info_message=info_message,
        should_daily_outlook=should_daily_outlook,
        daily_outlook_message=daily_outlook_message,
    )


def _price_decimals(pip_multiplier: int) -> int:
    # JPY pairs: pip=0.01, typically quoted to 3dp on OANDA; others usually 5dp.
    return 3 if int(pip_multiplier) == 100 else 5


def _fmt_price(value: float | None, *, pip_multiplier: int) -> str:
    if value is None:
        return "n/a"
    return f"{float(value):.{_price_decimals(pip_multiplier)}f}"


def format_telegram_message(
    *,
    regime: RegimeState,
    structure: StructureState,
    catalyst: CatalystState,
    volatility: VolatilityState,
) -> str:
    pair = f"{regime.base_currency}/{regime.quote_currency}"
    price = _fmt_price(volatility.current_mid, pip_multiplier=volatility.pip_multiplier)
    spread = "n/a" if volatility.spread_pips is None else f"{volatility.spread_pips:.2f}"
    atr_pips = "n/a" if volatility.atr_pips is None else f"{volatility.atr_pips:.1f}"
    ext = "n/a" if volatility.extension_atr is None else f"{volatility.extension_atr:.2f}"

    lines: list[str] = []
    lines.append(f"FX Prediction Alert (Explainable, No Auto-Trading)")
    lines.append(f"Pair: {pair} | Price: {price}")
    lines.append("")

    # Regime
    lines.append(f"Macro regime: {regime.regime} | confidence={regime.confidence:.2f}")
    if regime.drivers:
        driver_parts = []
        for d in regime.drivers[:6]:
            driver_parts.append(f"{d.series_id}:{d.direction}")
        lines.append("Drivers: " + ", ".join(driver_parts))
    if regime.warnings:
        lines.append("Regime warnings: " + ", ".join(regime.warnings[:4]))
    lines.append("")

    # Structure
    lines.append(f"Weekly structure: {structure.weekly_bias}")
    lines.append(
        "Levels: "
        f"swing_high={_fmt_price(structure.swing_high, pip_multiplier=volatility.pip_multiplier)} "
        f"swing_low={_fmt_price(structure.swing_low, pip_multiplier=volatility.pip_multiplier)} "
        f"mid={_fmt_price(structure.range_mid, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append(
        "Invalidation: "
        f"{_fmt_price(structure.invalidation_level, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append("")

    # Catalyst
    if catalyst.next_event is None:
        lines.append("Next event: none in window")
    else:
        e = catalyst.next_event
        tte = "n/a" if catalyst.time_to_event_minutes is None else f"{catalyst.time_to_event_minutes}m"
        lines.append(
            "Next event: "
            f"{e.currency} | {e.name} | {e.impact} | {e.time_local_iso} | TTE={tte}"
        )
        lines.append(f"Relevance score: {catalyst.relevance_score:.2f} (threshold={catalyst.relevance_threshold:.2f})")
        lines.append(f"Blackout window: pre={catalyst.blackout_pre_minutes}m post={catalyst.blackout_post_minutes}m")
    if catalyst.warnings:
        lines.append("Catalyst warnings: " + ", ".join(catalyst.warnings[:4]))
    lines.append("")

    # Volatility
    lines.append(
        "Volatility: "
        f"ATR(14)={atr_pips}p | extension={ext} ATR | spread={spread}p"
    )
    if volatility.filters:
        lines.append("Filters: " + ", ".join(volatility.filters))
    lines.append("")

    # Conditions / confirmation (deterministic, not advice)
    lines.append("Conditions / confirmation:")
    if structure.weekly_bias == "bullish":
        lines.append(f"- Base remains supported above invalidation.")
    elif structure.weekly_bias == "bearish":
        lines.append(f"- Base remains pressured below invalidation.")
    else:
        lines.append("- Weekly structure is neutral (should not trigger).")
    lines.append(f"- Spread stays <= {volatility.max_spread_pips:.2f}p.")
    lines.append(f"- Extension stays <= {volatility.extension_atr_max:.2f} ATR.")
    if catalyst.next_event is not None:
        lines.append("- Avoid the event blackout window.")

    return "\n".join(lines).strip()


def format_info_message(
    *,
    regime: RegimeState,
    structure: StructureState,
    catalyst: CatalystState,
    volatility: VolatilityState,
    info_reasons: list[str],
) -> str:
    pair = f"{regime.base_currency}/{regime.quote_currency}"
    price = _fmt_price(volatility.current_mid, pip_multiplier=volatility.pip_multiplier)
    spread = "n/a" if volatility.spread_pips is None else f"{volatility.spread_pips:.2f}"
    atr_pips = "n/a" if volatility.atr_pips is None else f"{volatility.atr_pips:.1f}"

    lines: list[str] = []
    lines.append("FX INFO Alert (Event Risk Watch, Not a Trade Call)")
    lines.append(f"Pair: {pair} | Price: {price}")
    lines.append("")

    # Event
    e = catalyst.info_event or catalyst.next_event
    tte_minutes = (
        catalyst.info_time_to_event_minutes
        if catalyst.info_time_to_event_minutes is not None
        else catalyst.time_to_event_minutes
    )
    tte = "n/a" if tte_minutes is None else f"{tte_minutes}m"
    if e is not None:
        lines.append(
            "Next event: "
            f"{e.currency} | {e.name} | {e.impact} | {e.time_local_iso} | TTE={tte}"
        )
    score = (
        catalyst.info_relevance_score
        if catalyst.info_relevance_score is not None
        else catalyst.relevance_score
    )
    lines.append(f"Relevance score: {score:.2f} (threshold={catalyst.relevance_threshold:.2f})")
    lines.append("")

    # Structure
    lines.append(f"Weekly structure: {structure.weekly_bias}")
    lines.append(
        "Levels: "
        f"swing_high={_fmt_price(structure.swing_high, pip_multiplier=volatility.pip_multiplier)} "
        f"swing_low={_fmt_price(structure.swing_low, pip_multiplier=volatility.pip_multiplier)} "
        f"mid={_fmt_price(structure.range_mid, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append("")

    # Volatility
    lines.append(f"Volatility: ATR(14)={atr_pips}p | spread={spread}p")

    if info_reasons:
        lines.append("Warnings: " + ", ".join(info_reasons))

    return "\n".join(lines).strip()


def format_daily_outlook_message(
    *,
    regime: RegimeState,
    structure: StructureState,
    catalyst: CatalystState,
    volatility: VolatilityState,
) -> str:
    pair = f"{regime.base_currency}/{regime.quote_currency}"
    price = _fmt_price(volatility.current_mid, pip_multiplier=volatility.pip_multiplier)
    spread = "n/a" if volatility.spread_pips is None else f"{volatility.spread_pips:.2f}"
    atr_pips = "n/a" if volatility.atr_pips is None else f"{volatility.atr_pips:.1f}"

    lines: list[str] = []
    lines.append("FX Daily Outlook (Not an Event Alert)")
    lines.append(f"Pair: {pair} | Price: {price}")
    lines.append("")

    lines.append(f"Macro regime: {regime.regime} | confidence={regime.confidence:.2f}")
    if regime.drivers:
        drivers = ", ".join(f"{d.series_id}:{d.direction}" for d in (regime.drivers or [])[:4])
        lines.append(f"Drivers: {drivers}")
    if regime.warnings:
        lines.append("Regime warnings: " + ", ".join(regime.warnings[:4]))
    lines.append("")

    lines.append(f"Weekly structure: {structure.weekly_bias}")
    lines.append(
        "Levels: "
        f"swing_high={_fmt_price(structure.swing_high, pip_multiplier=volatility.pip_multiplier)} "
        f"swing_low={_fmt_price(structure.swing_low, pip_multiplier=volatility.pip_multiplier)} "
        f"mid={_fmt_price(structure.range_mid, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append("")

    lines.append(f"Volatility snapshot: ATR(14)={atr_pips}p | spread={spread}p")
    lines.append("")

    if not catalyst.available:
        lines.append("Calendar: unavailable")
    else:
        daily_event = catalyst.daily_outlook_event
        if daily_event is None:
            lines.append("No medium/high events in next 7 days")
        else:
            lines.append(
                "Next medium/high event (7d): "
                f"{daily_event.currency} | {daily_event.name} | {daily_event.impact} | {daily_event.time_local_iso}"
            )

    return "\n".join(lines).strip()


def format_range_mode_message(
    *,
    regime: RegimeState,
    structure: StructureState,
    catalyst: CatalystState,
    volatility: VolatilityState,
    proximity: RangeEdgeProximity | None,
) -> str:
    pair = f"{regime.base_currency}/{regime.quote_currency}"
    price = _fmt_price(volatility.current_mid, pip_multiplier=volatility.pip_multiplier)
    spread = "n/a" if volatility.spread_pips is None else f"{volatility.spread_pips:.2f}"
    atr_pips = "n/a" if volatility.atr_pips is None else f"{volatility.atr_pips:.1f}"

    swing_high = structure.swing_high
    swing_low = structure.swing_low
    mid = structure.range_mid
    if mid is None and swing_high is not None and swing_low is not None:
        mid = (float(swing_high) + float(swing_low)) / 2.0

    edge_label = "n/a"
    dist_text = "n/a"
    if proximity is not None and proximity.range_edge is not None and proximity.dist_edge_atr is not None:
        edge_label = "range high" if proximity.range_edge == "near_high" else "range low"
        dist_text = f"{proximity.dist_edge_atr:.2f} ATR"

    lines: list[str] = []
    lines.append("FX Prediction Alert (Explainable, No Auto-Trading)")
    lines.append(f"Pair: {pair} | Price: {price}")
    lines.append("MODE: RANGE (event-risk)")
    lines.append("")

    lines.append(f"Macro regime: {regime.regime} | confidence={regime.confidence:.2f}")
    if regime.drivers:
        lines.append(
            "Drivers: "
            + ", ".join(f"{d.series_id}:{d.direction}" for d in (regime.drivers or [])[:6])
        )
    if regime.warnings:
        lines.append("Regime warnings: " + ", ".join((regime.warnings or [])[:4]))
    lines.append("")

    lines.append("Range levels:")
    lines.append(
        f"- swing_high={_fmt_price(swing_high, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append(
        f"- swing_low={_fmt_price(swing_low, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append(
        f"- mid={_fmt_price(mid, pip_multiplier=volatility.pip_multiplier)}"
    )
    lines.append(f"Near edge: {edge_label} ({dist_text})")
    lines.append("")

    if catalyst.next_event is None:
        lines.append("Next event: none in window")
    else:
        e = catalyst.next_event
        tte = "n/a" if catalyst.time_to_event_minutes is None else f"{catalyst.time_to_event_minutes}m"
        lines.append(
            "Next event: "
            f"{e.currency} | {e.name} | {e.impact} | {e.time_local_iso} | TTE={tte}"
        )
        lines.append(
            f"Relevance score: {catalyst.relevance_score:.2f} (threshold={catalyst.relevance_threshold:.2f})"
        )
        lines.append(
            f"Blackout window: pre={catalyst.blackout_pre_minutes}m post={catalyst.blackout_post_minutes}m"
        )
    lines.append("")

    lines.append(
        f"Volatility: ATR(14)={atr_pips}p | spread={spread}p"
    )
    lines.append("")

    lines.append("Risk notes:")
    lines.append("- Two-sided range; don't chase mid-range; respect volatility.")
    lines.append("- Treat this as event-risk context, not direction certainty.")
    lines.append("- Avoid the event blackout window.")

    return "\n".join(lines).strip()
