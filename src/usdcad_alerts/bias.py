from __future__ import annotations

from dataclasses import dataclass

HIGH_TIER = (
    "CPI",
    "INFLATION",
    "NONFARM",
    "PAYROLL",
    "NFP",
    "EMPLOYMENT",
    "JOBS",
    "RATE DECISION",
    "INTEREST RATE",
    "FOMC",
    "FED",
    "BOC",
)

MEDIUM_TIER = (
    "GDP",
    "RETAIL SALES",
    "ISM",
    "PMI",
    "PPI",
)


def _normalize(text: str) -> str:
    return (text or "").upper()


def _tier_score(event_name: str, category: str) -> int:
    combined = f"{event_name} {category}"
    upper = _normalize(combined)
    if any(key in upper for key in HIGH_TIER):
        return 3
    if any(key in upper for key in MEDIUM_TIER):
        return 2
    return 1


def is_usdcad_relevant(event_dict: dict) -> bool:
    country = _normalize(event_dict.get("country", ""))
    if "UNITED STATES" in country or "CANADA" in country:
        return event_dict.get("importance", 0) >= 1
    return False


def event_weight(event_dict: dict) -> float:
    tier = _tier_score(event_dict.get("event", ""), event_dict.get("category", ""))
    importance = event_dict.get("importance", 0)
    return float(tier * 10 + importance)


def _direction_from_forecast(event_dict: dict) -> str | None:
    forecast = event_dict.get("forecast")
    previous = event_dict.get("previous")
    if forecast is None or previous is None:
        return None
    if forecast == previous:
        return None
    us_event = "UNITED STATES" in _normalize(event_dict.get("country", ""))
    canada_event = "CANADA" in _normalize(event_dict.get("country", ""))
    if not (us_event or canada_event):
        return None
    stronger = forecast > previous
    if us_event:
        return "BUY" if stronger else "SELL"
    if canada_event:
        return "SELL" if stronger else "BUY"
    return None


def _expected_volatility(tier: int) -> str:
    if tier >= 3:
        return "high"
    if tier == 2:
        return "medium"
    return "low"


def compute_pre_event_bias(event_dict: dict, ctx_dict: dict) -> dict:
    tier = _tier_score(event_dict.get("event", ""), event_dict.get("category", ""))
    expected_volatility = _expected_volatility(tier)
    bias = "NO-TRADE"
    confidence = 0.5
    no_trade_conditions: list[str] = []
    rationale: list[str] = []

    if tier == 1:
        no_trade_conditions.append("Low-tier event.")
        rationale.append("Low impact; avoid pre-positioning.")
    else:
        direction = _direction_from_forecast(event_dict)
        if direction:
            bias = direction
            confidence = 0.6 if tier == 2 else 0.7
            rationale.append("Forecast vs prior leans directional.")
        else:
            no_trade_conditions.append("No clear forecast/previous signal.")
            rationale.append("Neutral setup without a clear lean.")

    if event_dict.get("conflict"):
        bias = "NO-TRADE"
        confidence = 0.5
        no_trade_conditions.append("Conflicting US and Canada high-impact events at same time.")
        rationale.append("Headline risk is bi-directional.")

    if ctx_dict.get("enabled"):
        last_close = ctx_dict.get("last_close")
        prior_high = ctx_dict.get("prior_day_high")
        prior_low = ctx_dict.get("prior_day_low")
        atr = ctx_dict.get("atr_h1_14")
        if last_close and prior_high and last_close >= prior_high:
            no_trade_conditions.append("Price sitting at/above prior day high.")
        if last_close and prior_low and last_close <= prior_low:
            no_trade_conditions.append("Price sitting at/below prior day low.")
        if last_close and prior_high and prior_low and atr:
            mid = (prior_high + prior_low) / 2
            if abs(last_close - mid) > 1.5 * atr:
                no_trade_conditions.append("Price extended vs ATR.")
                confidence -= 0.1

    confidence = max(0.5, min(0.85, confidence))

    if no_trade_conditions:
        bias = "NO-TRADE"
        rationale.extend(no_trade_conditions[:2])

    plan_before = [
        "Keep size small or stay flat until data prints.",
        "Set alerts around prior day high/low if available.",
        "Invalidation: bias is void if price breaks opposite level pre-release.",
    ]
    plan_during = [
        "Wait 1-3 minutes for spreads to normalize.",
        "Trade only if move aligns with bias and levels.",
        "Invalidation: no trade if whipsawing through both levels.",
    ]
    plan_after = [
        "Reassess once the first hour candle closes.",
        "Reduce risk if volatility exceeds ATR expectations.",
        "Invalidation: exit if momentum fades quickly.",
    ]

    return {
        "bias": bias,
        "confidence": confidence,
        "expected_volatility": expected_volatility,
        "no_trade_conditions": no_trade_conditions,
        "rationale": rationale,
        "plan_before": plan_before,
        "plan_during": plan_during,
        "plan_after": plan_after,
    }
