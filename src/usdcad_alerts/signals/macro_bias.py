from __future__ import annotations

from typing import Any

from .. import config


def _freshness_weight(age_minutes: int | None, refresh_minutes: int) -> float:
    if age_minutes is None:
        return 0.7
    if age_minutes <= refresh_minutes:
        return 1.0
    return max(0.1, refresh_minutes / max(1.0, float(age_minutes)))


def _coerce_driver(value: Any) -> dict[str, Any] | None:
    if isinstance(value, dict):
        direction = int(value.get("direction", 0) or 0)
        strength = float(value.get("strength", 0.0) or 0.0)
        age = value.get("age_minutes")
        age_minutes = int(age) if isinstance(age, (int, float)) else None
        return {"direction": direction, "strength": strength, "age_minutes": age_minutes}
    if isinstance(value, str):
        if value == "up":
            return {"direction": 1, "strength": 0.6, "age_minutes": None}
        if value == "down":
            return {"direction": -1, "strength": 0.6, "age_minutes": None}
    if isinstance(value, (int, float)):
        direction = 1 if value > 0 else -1 if value < 0 else 0
        strength = min(1.0, abs(float(value)) / 5.0)
        return {"direction": direction, "strength": strength, "age_minutes": None}
    return None


def score_macro(drivers: dict[str, Any], warnings: list[str] | None = None) -> dict[str, Any]:
    refresh_minutes = config.get_macro_refresh_minutes()
    scored: list[tuple[str, float, int]] = []
    total_strength = 0.0
    top_labels: list[str] = []

    for name, raw in drivers.items():
        payload = _coerce_driver(raw)
        if not payload:
            continue
        direction = int(payload.get("direction", 0))
        strength = max(0.0, min(1.0, float(payload.get("strength", 0.0))))
        if direction == 0 or strength <= 0:
            continue
        age = payload.get("age_minutes")
        age_minutes = int(age) if isinstance(age, (int, float)) else None
        weight = strength * _freshness_weight(age_minutes, refresh_minutes)
        scored.append((name, weight, direction))
        total_strength += strength
        arrow = "↑" if direction > 0 else "↓"
        top_labels.append(f"{name.replace('_', ' ')} {arrow} (w={weight:.2f})")

    total_weight = sum(weight for _, weight, _ in scored)
    pos_weight = sum(weight for _, weight, direction in scored if direction > 0)
    neg_weight = sum(weight for _, weight, direction in scored if direction < 0)
    score = sum(weight * direction for _, weight, direction in scored)

    confidence = 0.0
    if total_weight > 0:
        confidence = min(1.0, abs(score) / total_weight)
        if total_strength > 0:
            freshness_factor = min(1.0, total_weight / total_strength)
            confidence *= freshness_factor

    expected_drivers = 3
    missing_drivers = max(0, expected_drivers - len(scored))
    if missing_drivers > 0:
        confidence *= max(0.0, 1 - 0.2 * missing_drivers)

    warnings = warnings or []
    conflict = pos_weight > 0 and neg_weight > 0
    if conflict:
        ratio = min(pos_weight, neg_weight) / max(pos_weight, neg_weight)
        confidence *= max(0.0, 1 - 0.35 * ratio)
        warnings = warnings + ["MIXED drivers"]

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

    sorted_labels = [
        label
        for _, label in sorted(
            zip(scored, top_labels),
            key=lambda item: item[0][1],
            reverse=True,
        )
    ]

    return {
        "score": round(score, 3),
        "bias": bias,
        "action": action,
        "confidence": round(confidence, 2),
        "top_drivers": sorted_labels[:3],
        "warnings": warnings,
    }
