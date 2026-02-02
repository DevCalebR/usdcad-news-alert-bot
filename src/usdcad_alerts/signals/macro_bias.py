from __future__ import annotations

from typing import Any


def score_macro(drivers: dict[str, Any], warnings: list[str] | None = None) -> dict[str, Any]:
    score = 0
    fired: list[str] = []

    rate_trend = drivers.get("rate_diff_trend_5")
    if rate_trend == "up":
        score += 1
        fired.append("rate diff trend ↑")
    elif rate_trend == "down":
        score -= 1
        fired.append("rate diff trend ↓")

    oil_change = drivers.get("oil_5d_pct")
    if isinstance(oil_change, (int, float)):
        if oil_change < 0:
            score += 1
            fired.append("oil 5d ↓")
        elif oil_change > 0:
            score -= 1
            fired.append("oil 5d ↑")

    inflation_trend = drivers.get("inflation_diff_trend_5")
    if inflation_trend == "up":
        score += 1
        fired.append("inflation diff trend ↑")
    elif inflation_trend == "down":
        score -= 1
        fired.append("inflation diff trend ↓")

    abs_score = abs(score)
    confidence = min(1.0, abs_score / 3.0)

    missing_drivers = 3 - len(fired)
    if missing_drivers > 0:
        confidence *= max(0.0, 1 - 0.15 * missing_drivers)

    if warnings:
        confidence *= 0.9

    if score > 0:
        bias = "BULLISH_USDCAD"
        action = "BUY USD/CAD"
    elif score < 0:
        bias = "BEARISH_USDCAD"
        action = "SELL USD/CAD"
    else:
        bias = "NEUTRAL"
        action = "NEUTRAL"

    return {
        "score": score,
        "bias": bias,
        "action": action,
        "confidence": round(confidence, 2),
        "top_drivers": fired[:3],
        "warnings": warnings or [],
    }
