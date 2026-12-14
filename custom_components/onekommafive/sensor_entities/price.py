"""Price sensors: current price, charging windows, stable price and day totals."""

from __future__ import annotations

import datetime as _dt
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    pass

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from ..entity import (
    OneKomma5PriceEntity,
    QuarterHourUpdateMixin,
)
from ..helpers import (
    find_cheapest_window,
    get_current_price,
)
from ..sensor_descriptions import (
    OneKomma5PriceSensorDescription,
)
from .base import DescriptionValueSensor, currency_per_kwh

_LOGGER = logging.getLogger(__name__)


class OneKomma5PriceSensor(
    DescriptionValueSensor, QuarterHourUpdateMixin, OneKomma5PriceEntity, SensorEntity
):
    """Sensor for electricity market prices."""

    entity_description: OneKomma5PriceSensorDescription

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        description: OneKomma5PriceSensorDescription,
        *,
        currency: str = "EUR",
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, description.key)
        self.entity_description = description
        # Override the description's static EUR/kWh with the resolved currency.
        # Only set when the description carried a unit, keeps counters
        # (negative_price_slots_today/tomorrow) without an erroneous unit.
        if description.native_unit_of_measurement is not None:
            self._attr_native_unit_of_measurement = currency_per_kwh(currency)

    async def async_added_to_hass(self) -> None:
        """Register quarter-hour update for the dynamic current-price sensor."""
        await super().async_added_to_hass()
        if self.entity_description.key == "current_electricity_price":
            self._async_register_quarter_hour_update()

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the forecast + grid-cost breakdown on the current-price sensor."""
        if self.entity_description.key != "current_electricity_price":
            return None
        if self.coordinator.data is None:
            return None
        forecast = self.coordinator.data.forecast
        attrs: dict[str, Any] = {"forecast": forecast}
        if forecast:
            cheapest = min(forecast, key=lambda s: s["price"])
            attrs["cheapest_future_hour"] = cheapest["start"]
            attrs["cheapest_future_price"] = cheapest["price"]
        attrs.update(self._price_breakdown(self.coordinator.data))
        return attrs

    def _price_breakdown(self, data: Any) -> dict[str, Any]:
        """Decompose the current all-in price into spot + net grid costs + VAT.

        SDK's scalar ``grid_costs_total`` is VAT-inclusive; we expose the net
        adder so ``spot + grid_costs`` reconciles to the pre-VAT price. The
        ``dynamic_markup`` component is the vendor-billed scalar, the
        per-slot ``enwg14a_grid_fee`` dict is a Modul-3 forecast that the
        backend reports but does not yet bill, so it has its own sensor
        (`enwg14a_grid_fee_current`) rather than feeding the breakdown here.
        """
        mp = getattr(data, "market_prices", None)
        if mp is None:
            return {}
        spot = get_current_price(getattr(mp, "prices", None) or {})
        components = {
            "energy_tax": getattr(mp, "grid_cost_energy_tax", None),
            "purchasing": getattr(mp, "grid_cost_purchasing", None),
            "fixed_tariff": getattr(mp, "grid_cost_fixed_tariff", None),
            "dynamic_markup": getattr(mp, "grid_cost_dynamic_markup", None),
            "feed_in_remuneration_adjustment": getattr(
                mp, "grid_cost_feed_in_remuneration_adj", None
            ),
        }
        present = {k: v for k, v in components.items() if v is not None}
        return {
            "spot_price": round(spot, 6) if spot is not None else None,
            "grid_costs": round(sum(present.values()), 6) if present else None,
            "grid_cost_components": present,
            "vat_rate": getattr(mp, "vat", None),
            "uses_fallback_grid_costs": getattr(mp, "uses_fallback_grid_costs", None),
        }


class _ChargingWindowBase(OneKomma5PriceEntity, SensorEntity):
    """Shared plumbing for the today/tomorrow cheapest-window sensors.

    Subclasses set ``_attr_translation_key`` and implement ``_refresh_window``
    to populate ``self._window``.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:ev-station"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        unique_id_suffix: str,
        duration_minutes: int,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, unique_id_suffix)
        self._duration_minutes = duration_minutes
        self._slot_count = duration_minutes // 15
        self._window: dict[str, Any] | None = None

    def _refresh_window(self) -> None:
        raise NotImplementedError

    @callback
    def _handle_coordinator_update(self) -> None:
        self._refresh_window()
        super()._handle_coordinator_update()

    @property
    def native_value(self) -> datetime | None:
        if self._window is None:
            return None
        return datetime.fromisoformat(self._window["start"])

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._window is None:
            return None
        return {
            "start": self._window["start"],
            "end": self._window["end"],
            "average_price": self._window["average_price"],
            "duration_minutes": self._duration_minutes,
            "slot_count": self._window["slot_count"],
        }


class OneKomma5CheapestChargingWindowSensor(_ChargingWindowBase, RestoreSensor):
    """Cheapest N-min charging window that still ends today (local time).

    Duration is set via the options flow (default 60 min, must be a multiple
    of 15). Locked-in: once a window is chosen, it stays as state until its
    end has passed (or the day rolls over). Restored across HA restarts.
    After the locked window ends, the sensor re-locks the next-cheapest
    window of the remaining day; once less than the configured duration
    remains today, state is ``unknown`` until midnight.
    """

    _attr_translation_key = "cheapest_charging_window_today"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        duration_minutes: int,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "cheapest_charging_window_today",
            duration_minutes,
        )

    async def async_added_to_hass(self) -> None:
        """Restore the previous window (if still valid), then evaluate."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None and last_state.state not in (
            None,
            "",
            "unknown",
            "unavailable",
        ):
            self._window = self._restore_window_from_state(last_state)
        self._refresh_window()

    def _restore_window_from_state(self, last_state: Any) -> dict[str, Any] | None:
        """Reconstruct a window dict from a restored State, validated for today.

        If the persisted ``slot_count`` differs from the currently-configured
        slot count, the user has changed the charging-window duration since
        this state was saved, discard the lock-in so the next refresh picks
        a fresh window with the new duration.
        """
        try:
            end_iso = last_state.attributes.get("end")
            avg_price = last_state.attributes.get("average_price")
            slot_count = int(last_state.attributes.get("slot_count", self._slot_count))
            if not end_iso or avg_price is None:
                return None
            if slot_count != self._slot_count:
                return None
            return self._validate_window(
                {
                    "start": last_state.state,
                    "end": end_iso,
                    "average_price": float(avg_price),
                    "slot_count": slot_count,
                }
            )
        except (ValueError, TypeError, AttributeError):
            return None

    def _validate_window(self, window: dict[str, Any]) -> dict[str, Any] | None:
        """Return the window unchanged if its lock-in is still valid; else None."""
        try:
            now_local = dt_util.now()
            start_dt = datetime.fromisoformat(window["start"])
            end_dt = datetime.fromisoformat(window["end"])
        except (ValueError, KeyError):
            return None
        # End passed → re-lock for the rest of today.
        if end_dt <= dt_util.as_utc(now_local):
            return None
        # Day rolled over → previous day's window no longer applies.
        if start_dt.astimezone(now_local.tzinfo).date() != now_local.date():
            return None
        return window

    def _refresh_window(self) -> None:
        """Discard expired/wrong-day windows and lock in a fresh one if missing."""
        if self._window is not None:
            self._window = self._validate_window(self._window)
        if self._window is not None:
            return
        if self.coordinator.data is None or not self.coordinator.data.forecast:
            return
        now_local = dt_util.now()
        end_of_today_local = now_local.replace(
            hour=23, minute=59, second=59, microsecond=999999
        )
        self._window = find_cheapest_window(
            self.coordinator.data.forecast,
            self._slot_count,
            earliest_start=dt_util.as_utc(now_local),
            latest_end=dt_util.as_utc(end_of_today_local),
        )


class OneKomma5CheapestChargingWindowTomorrowSensor(_ChargingWindowBase):
    """Cheapest N-min window in tomorrow's forecast (HA-local time, no lock-in)."""

    _attr_translation_key = "cheapest_charging_window_tomorrow"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        duration_minutes: int,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "cheapest_charging_window_tomorrow",
            duration_minutes,
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._refresh_window()

    def _refresh_window(self) -> None:
        self._window = None
        if self.coordinator.data is None or not self.coordinator.data.forecast:
            return
        start_of_tomorrow = dt_util.start_of_local_day() + _dt.timedelta(days=1)
        end_of_tomorrow = start_of_tomorrow + _dt.timedelta(days=1, microseconds=-1)
        self._window = find_cheapest_window(
            self.coordinator.data.forecast,
            self._slot_count,
            earliest_start=dt_util.as_utc(start_of_tomorrow),
            latest_end=dt_util.as_utc(end_of_tomorrow),
        )


class OneKomma5StablePriceSensor(
    QuarterHourUpdateMixin, OneKomma5PriceEntity, RestoreSensor
):
    """Stable electricity price sensor with hold-last-valid logic.

    Exposes the last known valid electricity price, surviving unavailable/zero
    API responses across coordinator updates and HA restarts.
    """

    _attr_translation_key = "stable_electricity_price"
    _attr_icon = "mdi:currency-eur"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        *,
        currency: str = "EUR",
    ) -> None:
        """Initialize the stable price sensor."""
        super().__init__(
            coordinator, system_id, system_name, "stable_electricity_price"
        )
        self._attr_native_unit_of_measurement = currency_per_kwh(currency)
        self._stable_price: float | None = None
        if coordinator.data is not None:
            price = self._dynamic_current_price()
            if price is not None:
                self._stable_price = price

    @property
    def stable_price(self) -> float | None:
        """Return the last known valid electricity price."""
        return self._stable_price

    async def async_added_to_hass(self) -> None:
        """Subscribe to coordinator; fall back to restored state if no price yet."""
        await super().async_added_to_hass()
        restored = await self.async_get_last_sensor_data()
        if (
            self._stable_price is None
            and restored is not None
            and isinstance(restored.native_value, (int, float, str))
        ):
            try:
                self._stable_price = float(restored.native_value)
                self.async_write_ha_state()
            except (TypeError, ValueError) as err:
                _LOGGER.debug(
                    "Could not parse restored stable price %r: %s",
                    restored.native_value,
                    err,
                )
        self._async_register_quarter_hour_update()

    @callback
    def _quarter_hour_update(self, _now: datetime) -> None:
        """Override mixin handler: refresh the stable price (not just the state)."""
        self._update_stable_price()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update stable price if the new value is valid."""
        self._update_stable_price()

    def _update_stable_price(self) -> None:
        """Update stable price from current dynamic price."""
        price = self._dynamic_current_price()
        if price is not None:
            self._stable_price = price
        self.async_write_ha_state()

    @property
    def native_value(self) -> float | None:
        """Return the stable electricity price."""
        if self._stable_price is None:
            return None
        return round(self._stable_price, 6)


class OneKomma5DayTotalSensor(OneKomma5PriceEntity, SensorEntity):
    """Vendor-computed day total for supply cost or feed-in earnings (EUR).

    Read from ``MarketPrices.day_supply_cost_total`` /
    ``day_feed_in_earnings_total`` (SDK 1.6.0), which the price coordinator
    already fetches for today, so the sensor costs no extra API call. The
    running total restarts each local day: ``state_class=TOTAL`` with
    ``last_reset`` at the start of the day the payload belongs to.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2

    # kind -> (translation key, MarketPrices attribute, state field, attribute fields)
    _KINDS: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
        "supply": (
            "electricity_cost_today_vendor",
            "day_supply_cost_total",
            "with_grid_cost_and_vat",
            (
                "without_vat",
                "with_vat",
                "with_grid_cost",
                "with_grid_fees",
                "with_levies",
            ),
        ),
        "feed_in": (
            "feed_in_revenue_today_vendor",
            "day_feed_in_earnings_total",
            "with_vat",
            ("without_vat",),
        ),
    }

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        kind: str,
        *,
        currency: str = "EUR",
    ) -> None:
        key, source, state_field, attr_fields = self._KINDS[kind]
        super().__init__(coordinator, system_id, system_name, key)
        self._attr_translation_key = key
        self._attr_icon = "mdi:cash-multiple" if kind == "supply" else "mdi:cash-plus"
        self._attr_native_unit_of_measurement = currency
        self._source = source
        self._state_field = state_field
        self._attr_fields = attr_fields

    def _breakdown(self) -> Any:
        data = self.coordinator.data
        if data is None:
            return None
        return getattr(data.market_prices, self._source, None)

    @property
    def last_reset(self) -> datetime | None:
        """Start of the local day the day totals belong to."""
        data = self.coordinator.data
        day = getattr(data, "day", None) if data is not None else None
        if day is None:
            return dt_util.start_of_local_day()
        return dt_util.start_of_local_day(day)

    @property
    def native_value(self) -> float | None:
        value = getattr(self._breakdown(), self._state_field, None)
        return None if value is None else round(float(value), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        breakdown = self._breakdown()
        if breakdown is None:
            return None
        attrs: dict[str, Any] = {}
        for name in self._attr_fields:
            value = getattr(breakdown, name, None)
            if value is not None:
                attrs[name] = round(float(value), 2)
        return attrs or None
