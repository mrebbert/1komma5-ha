"""Pure helper functions for the 1KOMMA5° integration.

This module intentionally avoids importing Home Assistant or any heavy
runtime dependencies, so its functions can be unit-tested in isolation.
"""

from __future__ import annotations

import datetime
from collections.abc import Callable
from typing import Any


def supports_charging_sessions(ev: Any) -> bool:
    """Return whether the vehicle's gateway records charging sessions.

    The API flag decides when it is present. When the response omits it
    (``None``), a ``SMARTCAR:`` gateway id stands in. Any other answer means
    no support.
    """
    supported = ev.ev_charging_sessions_supported()
    if supported is True:
        return True
    if supported is None:
        gateway = ev.gateway_id()
        return isinstance(gateway, str) and gateway.startswith("SMARTCAR:")
    return False


def sdk_version() -> str | None:
    """Return the installed ``onekommafive`` SDK version, or ``None``.

    Uses ``importlib.metadata``; performs blocking file I/O the first time
    around, so run it in an executor when called from an async context.
    """
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("onekommafive")
    except PackageNotFoundError:
        return None


# ISO 4217 currency mapping for the seven markets 1KOMMA5° currently
# operates in (DE, NL, FI, ES → EUR; DK → DKK; SE → SEK; AU → AUD).
# Other country codes default to EUR — most likely correct, and the
# safest fallback for installs we haven't seen yet.
_CURRENCY_BY_COUNTRY: dict[str, str] = {
    "DE": "EUR",
    "NL": "EUR",
    "FI": "EUR",
    "ES": "EUR",
    "AT": "EUR",
    "IT": "EUR",
    "DK": "DKK",
    "SE": "SEK",
    "AU": "AUD",
}


def resolve_currency(country_code: str | None) -> str:
    """Map an ISO 3166-1 alpha-2 country code to the local currency.

    Defaults to ``"EUR"`` for unknown / missing country codes — covers all
    four 1KOMMA5° EUR markets plus the rest of the eurozone.
    """
    if not country_code:
        return "EUR"
    return _CURRENCY_BY_COUNTRY.get(country_code.upper(), "EUR")


def get_current_price(prices: dict[str, float]) -> float | None:
    """Return the price for the active 15-minute slot.

    API timestamps represent the END of each 15-minute delivery slot, so the
    active slot is the one with the smallest end timestamp strictly after now.
    """
    if not prices:
        return None
    now = datetime.datetime.now(tz=datetime.UTC)

    best_value: float | None = None
    best_time: datetime.datetime | None = None

    for key, value in prices.items():
        try:
            slot_time = datetime.datetime.fromisoformat(key)
            if slot_time.tzinfo is None:
                slot_time = slot_time.replace(tzinfo=datetime.UTC)
            if slot_time > now and (best_time is None or slot_time < best_time):
                best_time = slot_time
                best_value = value
        except ValueError:
            continue

    return best_value


def build_forecast(
    prices: dict[str, float],
    horizon_hours: int = 24,
    now: datetime.datetime | None = None,
) -> list[dict[str, Any]]:
    """Build a sorted forecast list compatible with the Tibber/ENTSO-E format.

    API timestamps represent the END of each 15-minute delivery slot.
    Only slots whose delivery period overlaps [now, now + horizon_hours]
    are included.
    """
    slot_duration = datetime.timedelta(minutes=15)
    if now is None:
        now = datetime.datetime.now(tz=datetime.UTC)
    cutoff = now + datetime.timedelta(hours=horizon_hours)
    slots: list[dict[str, Any]] = []

    for key, value in prices.items():
        try:
            end = datetime.datetime.fromisoformat(key)
            if end.tzinfo is None:
                end = end.replace(tzinfo=datetime.UTC)
            start = end - slot_duration
            if end <= now or start >= cutoff:
                continue
            slots.append(
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "price": round(value, 6),
                }
            )
        except ValueError:
            continue

    slots.sort(key=lambda s: s["start"])
    return slots


def compose_all_in_prices(
    prices_with_vat: dict[str, float],
    *,
    enwg14a_grid_fee_with_vat: dict[str, float] | None,
    grid_cost_fixed_components_with_vat: float,
    grid_cost_dynamic_markup_with_vat: float | None,
) -> dict[str, float]:
    """Compose per-slot all-in prices with Modul-3-aware dynamic grid fee.

    The 1KOMMA5° backend's ``prices_with_grid_costs_and_vat`` dict carries the
    static Modul-1 flat markup. On Modul-3 sites the dynamic HT/NT fee lives in
    the separate ``enwg14a_grid_fee_with_vat`` dict and must be swapped in per
    slot. Modul-1 sites pass an empty / None grid-fee dict and we fall back on
    the static ``grid_cost_dynamic_markup_with_vat`` scalar — the result is
    bit-identical to the SDK's own dict (±1e-9 float jitter).

    All inputs are VAT-inclusive to keep the function free of VAT arithmetic
    at the call site. The caller derives the two fixed-component scalars once
    from ``MarketPrices`` and feeds them in.
    """
    dynamic_markup = grid_cost_dynamic_markup_with_vat or 0.0
    gfees = enwg14a_grid_fee_with_vat or {}
    composed: dict[str, float] = {}
    for slot_end, spot_with_vat in prices_with_vat.items():
        slot_dynamic = gfees.get(slot_end, dynamic_markup)
        composed[slot_end] = (
            spot_with_vat + grid_cost_fixed_components_with_vat + slot_dynamic
        )
    return composed


def build_grid_fee_forecast(
    net: dict[str, float],
    with_vat: dict[str, float],
    horizon_hours: int = 30,
    now: datetime.datetime | None = None,
) -> list[dict[str, Any]]:
    """Build a forecast list carrying both net and VAT-inclusive prices per slot.

    Mirrors :func:`build_forecast` but each entry additionally exposes
    ``price_with_vat`` so Lovelace cards can key off either number. Slots are
    emitted only when BOTH dicts carry the same end timestamp, so a lopsided
    SDK payload never produces half-filled entries.
    """
    slot_duration = datetime.timedelta(minutes=15)
    if now is None:
        now = datetime.datetime.now(tz=datetime.UTC)
    cutoff = now + datetime.timedelta(hours=horizon_hours)
    slots: list[dict[str, Any]] = []

    for key, net_value in net.items():
        if key not in with_vat:
            continue
        try:
            end = datetime.datetime.fromisoformat(key)
            if end.tzinfo is None:
                end = end.replace(tzinfo=datetime.UTC)
            start = end - slot_duration
            if end <= now or start >= cutoff:
                continue
            slots.append(
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "price": round(net_value, 6),
                    "price_with_vat": round(with_vat[key], 6),
                }
            )
        except ValueError:
            continue

    slots.sort(key=lambda s: s["start"])
    return slots


def split_prices_by_date(
    all_in_prices: dict[str, float], today: datetime.date, tomorrow: datetime.date
) -> tuple[list[float], list[float]]:
    """Split a price dict into today's and tomorrow's price lists by ISO date prefix."""
    today_str = today.strftime("%Y-%m-%d")
    tomorrow_str = tomorrow.strftime("%Y-%m-%d")
    today_prices = [v for k, v in all_in_prices.items() if today_str in k]
    tomorrow_prices = [v for k, v in all_in_prices.items() if tomorrow_str in k]
    return today_prices, tomorrow_prices


def aggregate_optimization_events(events: list[Any]) -> dict[str, Any]:
    """Aggregate a list of optimization events into summary statistics.

    ``event_count`` counts logical 15-min slots, not event objects. The
    /heartbeat-ai/optimizations endpoint aggregates consecutive same-decision
    slots within a one-hour bucket into a single event (see SDK ≥ 0.4.2's
    ``OptimizationEvent.slot_count`` / ``end_time`` properties), so counting
    objects would silently undercount by up to 4×.

    Fields that have no values aggregate to None (not zero) so HA sensors
    render as 'unknown' rather than misleading zeros.
    """
    costs = [e.total_cost for e in events if e.total_cost is not None]
    bought = [e.energy_bought for e in events if e.energy_bought is not None]
    sold = [e.energy_sold for e in events if e.energy_sold is not None]

    last_event = None
    if events:
        last_event = max(events, key=lambda e: e.from_time or e.timestamp)

    return {
        "event_count": sum(getattr(e, "slot_count", 1) for e in events),
        "total_cost": sum(costs) if costs else None,
        "energy_bought": sum(bought) if bought else None,
        "energy_sold": sum(sold) if sold else None,
        "last_event": last_event,
    }


def active_optimization_event(
    events: list[Any],
    asset: str,
    now: datetime.datetime,
) -> Any | None:
    """Return the optimization event currently active for ``asset``, or ``None``.

    "Active" means ``from_time <= now < end_time``. ``end_time`` (SDK ≥ 0.4.2)
    covers the full aggregated slot span; ``to_time`` describes only the first
    slot and would close the window up to 45 min too early on multi-slot
    events. Falls back to ``to_time`` on older SDK payloads.
    """
    for event in events:
        if getattr(event, "asset", None) != asset:
            continue
        from_raw = getattr(event, "from_time", None)
        end_raw = getattr(event, "end_time", None) or getattr(event, "to_time", None)
        if not isinstance(from_raw, str) or not isinstance(end_raw, str):
            continue
        try:
            from_dt = datetime.datetime.fromisoformat(from_raw)
            end_dt = datetime.datetime.fromisoformat(end_raw)
        except ValueError:
            continue
        if from_dt.tzinfo is None:
            from_dt = from_dt.replace(tzinfo=datetime.UTC)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=datetime.UTC)
        if from_dt <= now < end_dt:
            return event
    return None


def trapezoidal_delta_kwh(
    last_power_w: float,
    last_time: datetime.datetime,
    current_power_w: float,
    current_time: datetime.datetime,
) -> float | None:
    """Compute the delta kWh between two power samples via trapezoidal integration.

    Returns ``None`` when the average power between the samples is non-positive
    (no accumulation should happen).
    """
    dt_hours = (current_time - last_time).total_seconds() / 3600
    avg_w = (last_power_w + current_power_w) / 2
    if avg_w <= 0:
        return None
    return avg_w * dt_hours / 1000


def _find_window(
    forecast: list[dict[str, Any]],
    slot_count: int,
    is_better: Callable[[float, float], bool],
    earliest_start: datetime.datetime | None = None,
    latest_end: datetime.datetime | None = None,
) -> dict[str, Any] | None:
    """Find a contiguous slot window optimized by the supplied comparator.

    ``is_better(candidate_avg, current_best_avg)`` returns True when the
    candidate window should replace the current best.
    """
    if slot_count < 1 or len(forecast) < slot_count:
        return None

    best_avg: float | None = None
    best_start: datetime.datetime | None = None
    best_end: datetime.datetime | None = None

    for i in range(len(forecast) - slot_count + 1):
        window = forecast[i : i + slot_count]
        window_start = datetime.datetime.fromisoformat(window[0]["start"])
        window_end = datetime.datetime.fromisoformat(window[-1]["end"])

        if earliest_start is not None and window_start < earliest_start:
            continue
        if latest_end is not None and window_end > latest_end:
            continue

        avg = sum(s["price"] for s in window) / len(window)
        if best_avg is None or is_better(avg, best_avg):
            best_avg = avg
            best_start = window_start
            best_end = window_end

    # best_start / best_end are set in lockstep with best_avg, so this also
    # narrows them to non-None for the return below.
    if best_avg is None or best_start is None or best_end is None:
        return None

    return {
        "start": best_start.isoformat(),
        "end": best_end.isoformat(),
        "average_price": round(best_avg, 6),
        "slot_count": slot_count,
    }


def find_cheapest_window(
    forecast: list[dict[str, Any]],
    slot_count: int,
    earliest_start: datetime.datetime | None = None,
    latest_end: datetime.datetime | None = None,
) -> dict[str, Any] | None:
    """Find the cheapest contiguous window of ``slot_count`` 15-min slots."""
    return _find_window(
        forecast,
        slot_count,
        lambda candidate, best: candidate < best,
        earliest_start,
        latest_end,
    )


def find_most_expensive_window(
    forecast: list[dict[str, Any]],
    slot_count: int,
    earliest_start: datetime.datetime | None = None,
    latest_end: datetime.datetime | None = None,
) -> dict[str, Any] | None:
    """Find the most expensive contiguous window of ``slot_count`` 15-min slots."""
    return _find_window(
        forecast,
        slot_count,
        lambda candidate, best: candidate > best,
        earliest_start,
        latest_end,
    )


# Map 1KOMMA5° weather symbol IDs to Home Assistant WeatherEntity condition strings.
# Day variants are <100; night variants are day_id + 100. Library source:
# .venv/.../onekommafive/models.py (WEATHER_SYMBOLS).
_WEATHER_SYMBOL_TO_CONDITION: dict[int, str] = {
    1: "sunny",
    2: "sunny",
    3: "partlycloudy",
    4: "cloudy",
    5: "rainy",
    8: "rainy",
    15: "pouring",
    101: "clear-night",
    102: "clear-night",
    103: "partlycloudy",
    104: "cloudy",
    105: "rainy",
    108: "rainy",
    115: "pouring",
}


def weather_symbol_to_ha_condition(symbol_id: int | None) -> str | None:
    """Translate a 1KOMMA5° weather symbol ID to an HA WeatherEntity condition.

    Returns ``None`` for unknown IDs and for ``None`` input so the WeatherEntity
    falls back to its previous state instead of raising.
    """
    if symbol_id is None:
        return None
    return _WEATHER_SYMBOL_TO_CONDITION.get(symbol_id)
