from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from fx_engine.config import pairs as pairs_config
from fx_engine.config import thresholds
from fx_engine.core import catalyst as catalyst_core
from fx_engine.core import decision as decision_core
from fx_engine.core import regime as regime_core
from fx_engine.core import structure as structure_core
from fx_engine.core import volatility as vol_core
from fx_engine.data.fred_client import FredClient
from fx_engine.data.forexfactory_client import ForexFactoryClient
from fx_engine.data.oanda_client import OandaClient
from fx_engine.models.schemas import (
    CatalystState,
    DecisionState,
    EngineResult,
    RegimeState,
    StructureState,
    VolatilityState,
)

LOGGER = logging.getLogger(__name__)


def _parse_instrument(instrument: str) -> tuple[str, str]:
    parts = str(instrument or "").split("_")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(f"Invalid OANDA instrument: {instrument!r}")
    return parts[0].upper(), parts[1].upper()


def _engine_log_path(now_local: datetime) -> Path:
    date_str = now_local.strftime("%Y-%m-%d")
    return Path("data/engine_logs") / f"{date_str}.jsonl"


def _append_jsonl(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def _unavailable_structure(*, error: str) -> StructureState:
    return StructureState(available=False, error=error, weekly_bias="neutral", warnings=["structure_unavailable"])


def _unavailable_volatility(*, pip_multiplier: int, max_spread_pips: float, error: str) -> VolatilityState:
    return VolatilityState(
        available=False,
        error=error,
        pip_multiplier=pip_multiplier,
        max_spread_pips=max_spread_pips,
        extension_atr_max=thresholds.EXTENSION_ATR_MAX,
        filters=[],
        warnings=["volatility_unavailable"],
    )


def _unavailable_catalyst(*, relevance_threshold: float, error: str) -> CatalystState:
    return CatalystState(
        available=False,
        error=error,
        calendar_source="unavailable",
        calendar_source_age_minutes=None,
        lookahead_hours=thresholds.CATALYST_LOOKAHEAD_HOURS,
        relevance_threshold=relevance_threshold,
        next_event=None,
        relevance_score=0.0,
        within_blackout_window=False,
        warnings=["calendar_unavailable"],
    )


def _unavailable_regime(*, base: str, quote: str, error: str) -> RegimeState:
    return RegimeState(
        available=False,
        error=error,
        base_currency=base,
        quote_currency=quote,
        lookback_trend_observations=thresholds.LOOKBACK_TREND_OBSERVATIONS,
        flat_threshold=thresholds.REL_SLOPE_FLAT_THRESHOLD,
        score_threshold=thresholds.REGIME_SCORE_THRESHOLD,
        base_pressure=0.0,
        quote_pressure=0.0,
        regime="Neutral_transition",
        confidence=0.0,
        drivers=[],
        warnings=["regime_unavailable"],
    )


def run_engine_once(pairs: list[str] | None = None) -> list[EngineResult]:
    tz_name = os.getenv("TIMEZONE", "America/New_York")
    tz = ZoneInfo(tz_name)
    now_local = datetime.now(tz)
    now_utc = datetime.now(timezone.utc)

    instruments = pairs if pairs is not None else pairs_config.list_instruments()
    oanda = OandaClient()
    fred = FredClient()
    ff = ForexFactoryClient()

    results: list[EngineResult] = []

    for instrument in instruments:
        try:
            base, quote = _parse_instrument(instrument)
        except Exception as exc:
            LOGGER.warning("Skipping invalid instrument %s: %s", instrument, exc)
            continue

        pair_cfg = pairs_config.get_pair_config(instrument)
        max_spread = (
            float(pair_cfg.max_spread_pips)
            if pair_cfg.max_spread_pips is not None
            else float(thresholds.MAX_SPREAD_PIPS)
        )

        regime_state: RegimeState
        structure_state: StructureState
        catalyst_state: CatalystState
        volatility_state: VolatilityState
        decision_state: DecisionState

        # Regime
        try:
            regime_state = regime_core.compute_regime_state(
                pair=instrument,
                base_currency=base,
                quote_currency=quote,
                fred=fred,
            )
        except Exception as exc:
            regime_state = _unavailable_regime(base=base, quote=quote, error=str(exc))

        # Structure (weekly)
        try:
            weekly_raw = oanda.get_candles(instrument, "W", 400)
            weekly = [
                structure_core.Candle(
                    time=c.time,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                )
                for c in weekly_raw
            ]
            structure_state = structure_core.compute_structure_state(weekly)
        except Exception as exc:
            structure_state = _unavailable_structure(error=str(exc))

        # Pricing + daily volatility
        try:
            pricing_raw = oanda.get_pricing(instrument)
            pricing = vol_core.Pricing(
                bid=pricing_raw.bid,
                ask=pricing_raw.ask,
                mid=pricing_raw.mid,
            )
            daily_raw = oanda.get_candles(instrument, "D", 250)
            daily = [
                structure_core.Candle(
                    time=c.time,
                    open=c.open,
                    high=c.high,
                    low=c.low,
                    close=c.close,
                )
                for c in daily_raw
            ]
            volatility_state = vol_core.compute_volatility_state(
                pip_multiplier=int(pair_cfg.pip_multiplier),
                max_spread_pips=max_spread,
                extension_atr_max=thresholds.EXTENSION_ATR_MAX,
                pricing=pricing,
                daily_candles=daily,
                structure=structure_state,
                atr_periods=thresholds.ATR_PERIODS,
            )
        except Exception as exc:
            volatility_state = _unavailable_volatility(
                pip_multiplier=int(pair_cfg.pip_multiplier),
                max_spread_pips=max_spread,
                error=str(exc),
            )

        # Catalyst (FF calendar + relevance scoring)
        try:
            catalyst_state = catalyst_core.compute_catalyst_state(
                pair=instrument,
                base_currency=base,
                quote_currency=quote,
                regime=regime_state,
                ff=ff,
                pair_cfg=pair_cfg,
                relevance_threshold=thresholds.RELEVANCE_THRESHOLD,
                lookahead_hours=thresholds.CATALYST_LOOKAHEAD_HOURS,
            )
        except Exception as exc:
            catalyst_state = _unavailable_catalyst(relevance_threshold=thresholds.RELEVANCE_THRESHOLD, error=str(exc))

        # Decision
        decision_state = decision_core.should_alert(
            regime=regime_state,
            structure=structure_state,
            catalyst=catalyst_state,
            volatility=volatility_state,
        )

        result = EngineResult(
            timestamp=now_utc,
            pair=instrument,
            base_currency=base,
            quote_currency=quote,
            regime=regime_state,
            structure=structure_state,
            catalyst=catalyst_state,
            volatility=volatility_state,
            decision=decision_state,
        )
        results.append(result)

        try:
            _append_jsonl(_engine_log_path(now_local), result.model_dump(mode="json"))
        except Exception as exc:
            LOGGER.warning("Engine log write failed for %s: %s", instrument, exc)

    return results


if __name__ == "__main__":
    # Local debugging entrypoint (stdout prints only).
    for r in run_engine_once():
        print(r.model_dump_json(indent=2))

