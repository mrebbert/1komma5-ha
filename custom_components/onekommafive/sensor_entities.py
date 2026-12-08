"""Sensor entity classes for the 1KOMMA5° integration.

The actual SENSORS configuration tuples and the platform's
``async_setup_entry`` live in ``sensor.py``.
"""

from __future__ import annotations

import datetime as _dt
import logging
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from onekommafive.ev_charger import EVCharger
    from onekommafive.models import (
        Asset,
        HeartbeatPriceWindow,
        Subscription,
        SubscriptionEligibility,
    )

    from . import OneKomma5Data
    from .coordinator import (
        OneKomma5HeartbeatPricesCoordinator,
        OneKomma5LiveCoordinator,
        OneKomma5PriceCoordinator,
        OneKomma5SystemStatusCoordinator,
    )

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfEnergy, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .coordinator import LiveData
from .entity import (
    OneKomma5EnergyEntity,
    OneKomma5Entity,
    OneKomma5EVEntity,
    OneKomma5HeartbeatPricesEntity,
    OneKomma5OptimizationEntity,
    OneKomma5PriceEntity,
    OneKomma5SystemStatusEntity,
    OneKomma5WeatherEntity,
    QuarterHourUpdateMixin,
    SystemEntityBase,
)

if TYPE_CHECKING:
    from homeassistant.helpers.update_coordinator import (
        CoordinatorEntity as _CoordEntBase,
    )

    _DescriptionSensorBase = _CoordEntBase[DataUpdateCoordinator[Any]]
else:
    _DescriptionSensorBase = object
from .helpers import (
    build_grid_fee_forecast,
    find_cheapest_window,
    get_current_price,
    trapezoidal_delta_kwh,
)
from .sensor_descriptions import (
    OneKomma5EVSensorDescription,
    OneKomma5OptimizationSensorDescription,
    OneKomma5PriceSensorDescription,
    OneKomma5SensorDescription,
    OneKomma5WeatherSensorDescription,
)

_LOGGER = logging.getLogger(__name__)


def currency_per_kwh(currency: str) -> str:
    """Build the native_unit_of_measurement string for per-kWh prices."""
    return f"{currency}/kWh"


class _DescriptionValueSensor(_DescriptionSensorBase):
    """Mixin: read native_value (and optional extra attrs) from the description.

    Coordinators that ship a `value_fn`-carrying SensorEntityDescription can
    reuse this instead of hand-rolling the same null-guard + call. Descriptions
    that also carry `attr_fn` (see Optimization) get extra_state_attributes for
    free; descriptions without one return None from that property.

    Typing note: at runtime this is a bare mixin, but under ``TYPE_CHECKING``
    it inherits from ``CoordinatorEntity`` so mypy resolves ``self.coordinator``
    without ``# type: ignore[attr-defined]``.
    """

    entity_description: Any  # SensorEntityDescription subclass with value_fn

    @property
    def native_value(self) -> Any:
        data = self.coordinator.data
        if data is None:
            return None
        return self.entity_description.value_fn(data)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        attr_fn = getattr(self.entity_description, "attr_fn", None)
        data = self.coordinator.data
        if attr_fn is None or data is None:
            return None
        return cast(dict[str, Any] | None, attr_fn(data))


class OneKomma5LiveSensor(_DescriptionValueSensor, OneKomma5Entity, SensorEntity):
    """Sensor for live energy data."""

    entity_description: OneKomma5SensorDescription

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        description: OneKomma5SensorDescription,
        *,
        asset: Any | None = None,
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            description.key,
            device_key=description.device_key,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self.entity_description = description


class OneKomma5PriceSensor(
    _DescriptionValueSensor, QuarterHourUpdateMixin, OneKomma5PriceEntity, SensorEntity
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
        # Only set when the description carried a unit — keeps counters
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
        ``dynamic_markup`` component is the vendor-billed scalar — the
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
        this state was saved — discard the lock-in so the next refresh picks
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


class OneKomma5EVSensor(OneKomma5EVEntity, SensorEntity):
    """Sensor for EV vehicle data."""

    entity_description: OneKomma5EVSensorDescription

    def __init__(
        self,
        coordinator: OneKomma5LiveCoordinator,
        system_id: str,
        system_name: str,
        ev: EVCharger,
        description: OneKomma5EVSensorDescription,
        data: OneKomma5Data,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, ev, description.key, data)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        """Return the sensor value."""
        ev = self._get_ev()
        if ev is None:
            return None
        return self.entity_description.value_fn(ev)


class OneKomma5AccumulatingSensor(OneKomma5Entity, RestoreSensor):
    """Base class for accumulator sensors via trapezoidal power-signal integration.

    Subclasses provide:
    - ``_get_power_w(data)`` — the power value in W to integrate
    - ``_get_kwh_multiplier()`` — multiplier for delta_kWh (None to skip the sample)

    The accumulated value is persisted across restarts via RestoreSensor.
    """

    _accumulator_precision: int = 3

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        unique_id_suffix: str,
        *,
        device_key: str | None = None,
        asset: Any | None = None,
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            unique_id_suffix,
            device_key=device_key,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._accumulated: float = 0.0
        self._last_power: float | None = None
        self._last_time: datetime | None = None

    async def async_added_to_hass(self) -> None:
        """Restore accumulated value after HA restart."""
        await super().async_added_to_hass()
        restored = await self.async_get_last_sensor_data()
        # RestoreSensor may hand back date/Decimal/str — only accept numerics/strings
        # that survive ``float(...)`` cleanly.
        if restored is not None and isinstance(
            restored.native_value, (int, float, str)
        ):
            try:
                self._accumulated = float(restored.native_value)
            except (TypeError, ValueError):
                self._accumulated = 0.0

    def _get_power_w(self, data: LiveData) -> float | None:
        """Return the power signal (W) to integrate. Subclasses override."""
        raise NotImplementedError

    def _get_kwh_multiplier(self) -> float | None:
        """Return the multiplier applied to delta_kWh (None skips the sample)."""
        return 1.0

    @callback
    def _handle_coordinator_update(self) -> None:
        """Integrate power over elapsed time and accumulate."""
        if self.coordinator.data is None:
            return
        power_w = self._get_power_w(self.coordinator.data)
        if power_w is None:
            return
        now = dt_util.utcnow()
        if self._last_power is not None and self._last_time is not None:
            delta_kwh = trapezoidal_delta_kwh(
                self._last_power, self._last_time, power_w, now
            )
            if delta_kwh is not None:
                multiplier = self._get_kwh_multiplier()
                if multiplier is not None:
                    self._accumulated += delta_kwh * multiplier
        self._last_power = power_w
        self._last_time = now
        self.async_write_ha_state()

    @property
    def native_value(self) -> float:
        """Return the accumulated value rounded to the configured precision."""
        return round(self._accumulated, self._accumulator_precision)


class OneKomma5EnergySensor(OneKomma5AccumulatingSensor):
    """Energy sensor (kWh) derived from a power sensor via trapezoidal integration."""

    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_suggested_display_precision = 3
    _accumulator_precision = 3

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        description: OneKomma5SensorDescription,
        *,
        asset: Any | None = None,
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            f"{description.key}_energy",
            device_key=description.device_key,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._power_fn = description.value_fn
        self._attr_translation_key = f"{description.key}_energy"

    def _get_power_w(self, data: LiveData) -> float | None:
        return cast(float | None, self._power_fn(data))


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


class OneKomma5CostSensor(OneKomma5AccumulatingSensor):
    """Accumulated electricity cost sensor (€), grid-import power × dynamic price.

    Negative prices reduce the accumulated cost (you get paid for
    consuming electricity).  Accumulation is skipped when price is unavailable.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "electricity_cost"
    _attr_icon = "mdi:currency-eur"
    _accumulator_precision = 4

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        stable_price: Callable[[], float | None],
        *,
        currency: str = "EUR",
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "electricity_cost")
        self._attr_native_unit_of_measurement = currency
        self._stable_price = stable_price

    def _get_power_w(self, data: LiveData) -> float | None:
        return data.live_overview.grid_consumption_power

    def _get_kwh_multiplier(self) -> float | None:
        return self._stable_price()


class OneKomma5ConsumerCostSensor(OneKomma5AccumulatingSensor):
    """Per-consumer share of the grid-import cost.

    Allocates ``grid_consumption_power × stable_price × dt`` proportionally to
    the consumer's share of ``consumption_power``. The four instances
    therefore sum to ``electricity_cost``.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:currency-eur"
    _accumulator_precision = 4

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        stable_price: Callable[[], float | None],
        consumer_power_attr: str,
        translation_key: str,
        *,
        device_key: str | None = None,
        asset: Any | None = None,
        currency: str = "EUR",
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            translation_key,
            device_key=device_key,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._attr_native_unit_of_measurement = currency
        self._attr_translation_key = translation_key
        self._stable_price = stable_price
        self._consumer_power_attr = consumer_power_attr

    def _get_power_w(self, data: LiveData) -> float | None:
        lo = data.live_overview
        total = lo.consumption_power
        if total is None or total <= 0:
            return None
        consumer_power = getattr(lo, self._consumer_power_attr, None)
        grid = lo.grid_consumption_power
        if consumer_power is None or grid is None:
            return None
        return float(grid) * (float(consumer_power) / float(total))

    def _get_kwh_multiplier(self) -> float | None:
        return self._stable_price()


class OneKomma5FeedInRevenueSensor(OneKomma5AccumulatingSensor):
    """Accumulated feed-in revenue sensor (€), grid-export power × fixed tariff.

    The tariff is configurable via the integration's options flow and defaults
    to DEFAULT_FEED_IN_TARIFF.  The integration reloads on options change so
    the sensor always starts fresh with the updated tariff.
    """

    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_translation_key = "feed_in_revenue"
    _attr_icon = "mdi:transmission-tower-export"
    _accumulator_precision = 4
    _device_key = "meter"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        feed_in_tariff: float,
        *,
        asset: Any | None = None,
        currency: str = "EUR",
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "feed_in_revenue",
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._attr_native_unit_of_measurement = currency
        self._feed_in_tariff = feed_in_tariff

    def _get_power_w(self, data: LiveData) -> float | None:
        return data.live_overview.grid_feed_in_power

    def _get_kwh_multiplier(self) -> float | None:
        return self._feed_in_tariff if self._feed_in_tariff > 0 else None


class OneKomma5OptimizationSensor(
    _DescriptionValueSensor, OneKomma5OptimizationEntity, SensorEntity
):
    """Sensor for optimization event data."""

    entity_description: OneKomma5OptimizationSensorDescription

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        description: OneKomma5OptimizationSensorDescription,
        *,
        currency: str = "EUR",
    ) -> None:
        super().__init__(coordinator, system_id, system_name, description.key)
        self.entity_description = description
        if description.device_class == SensorDeviceClass.MONETARY:
            self._attr_native_unit_of_measurement = currency


class OneKomma5WeatherSensor(
    _DescriptionValueSensor, OneKomma5WeatherEntity, SensorEntity
):
    """Sensor for weather coordinator data."""

    entity_description: OneKomma5WeatherSensorDescription

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        description: OneKomma5WeatherSensorDescription,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, description.key)
        self.entity_description = description


class OneKomma5DiagnosticSensor(
    SystemEntityBase[DataUpdateCoordinator[Any]], SensorEntity
):
    """Diagnostic sensor tracking the last successful coordinator update.

    Bound to the abstract ``DataUpdateCoordinator[Any]`` so one instance can
    be constructed per coordinator type (live / price / optimization /
    weather / system_status / energy) without a per-type subclass.
    """

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: DataUpdateCoordinator[Any],
        system_id: str,
        system_name: str,
        key: str,
    ) -> None:
        """Initialize the diagnostic sensor. ``key`` doubles as the translation key."""
        super().__init__(coordinator, system_id, system_name, key)
        self._attr_translation_key = key
        self._last_success: datetime | None = None

    @callback
    def _handle_coordinator_update(self) -> None:
        """Record timestamp on successful coordinator update."""
        if self.coordinator.last_update_success:
            self._last_success = dt_util.utcnow()
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | None:
        """Return the last successful update timestamp."""
        return self._last_success


class OneKomma5SystemAgeDaysSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Days since the earliest measurement on this 1KOMMA5° system.

    Derived from `SystemDetails.earliest_measurement` (ISO date `YYYY-MM-DD`).
    The value is rebuilt on every coordinator update (15 min) so it advances
    by 1 within minutes of midnight without a special timer.
    """

    _attr_translation_key = "system_age_days"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "d"
    _attr_icon = "mdi:calendar-clock"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        details: Any | None,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "system_age_days")
        self._details = details

    @property
    def native_value(self) -> int | None:
        if self._details is None:
            return None
        earliest = getattr(self._details, "earliest_measurement", None)
        if not earliest:
            return None
        try:
            start = datetime.fromisoformat(earliest).date()
        except ValueError:
            _LOGGER.debug("Invalid earliest_measurement: %r", earliest)
            return None
        delta = (dt_util.now().date() - start).days
        return max(delta, 0)


class OneKomma5ActiveFeaturesSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor exposing the customer's enabled feature flags.

    State is the number of active features; the full list lives in the
    ``features`` attribute. Hidden from the main device card by default
    via ``entity_category=DIAGNOSTIC``.
    """

    _attr_translation_key = "active_features"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:feature-search-outline"

    def __init__(self, coordinator: Any, system_id: str, system_name: str) -> None:
        super().__init__(coordinator, system_id, system_name, "active_features")

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self.coordinator.data.active_features)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {"features": list(self.coordinator.data.active_features)}


class OneKomma5DailySavingsSensor(OneKomma5EnergyEntity, SensorEntity):
    """Today's cloud-computed energy savings (€), from ``EnergyData.savings_eur``.

    A daily running total that resets at local midnight when the API rolls over
    to a new day. Modelled as ``state_class=TOTAL`` with ``last_reset`` pinned to
    the start of the local day so Long-Term Statistics records one cycle per day.
    Monetary → TOTAL (not TOTAL_INCREASING, which is incompatible with the
    monetary device class).
    """

    _attr_translation_key = "daily_savings"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:piggy-bank-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        *,
        currency: str = "EUR",
        co2_saved_kg: float | None = None,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "daily_savings")
        self._attr_native_unit_of_measurement = currency
        self._co2_saved_kg = co2_saved_kg

    @property
    def last_reset(self) -> datetime | None:
        """Local midnight — the API resets the daily savings total each day."""
        return dt_util.start_of_local_day()

    @property
    def native_value(self) -> float | None:
        if self.coordinator.data is None:
            return None
        savings = getattr(self.coordinator.data.energy, "savings_eur", None)
        if savings is None:
            return None
        return round(float(savings), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._co2_saved_kg is None:
            return None
        return {"co2_saved_kg": self._co2_saved_kg}


class OneKomma5DynamicPulsePriceGuaranteeSensor(
    OneKomma5SystemStatusEntity, SensorEntity
):
    """DP price-guarantee (currency/kWh) — static value from get_subscriptions.

    Interpretation is undocumented by the SDK: magnitude empirically matches
    the flat grid-cost component of the all-in price, not a max total price.
    Compare with current_electricity_price attributes before wiring automations.
    """

    _attr_translation_key = "dynamic_pulse_price_guarantee"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:shield-check-outline"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        value_eur_per_kwh: float,
        version: str | None,
        *,
        currency: str = "EUR",
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "dynamic_pulse_price_guarantee"
        )
        self._attr_native_unit_of_measurement = currency_per_kwh(currency)
        self._value = value_eur_per_kwh
        self._version = version

    @property
    def native_value(self) -> float:
        return self._value

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self._version is None:
            return None
        return {"version": self._version}


# Fields of a Subscription that are safe to surface on the active-subscriptions
# sensor's attribute dict. All other fields (id, site_id, customer_id,
# electricity_contract_number, market_location_id, terms_and_conditions_url,
# raw) stay out — they are PII or carry the full raw CRM record.
_SUBSCRIPTION_PII_SAFE_FIELDS: tuple[str, ...] = (
    "type",
    "status",
    "start_date",
    "end_date",
    "signed_date",
    "notice_period_number",
    "notice_period_interval",
    "renewal",
    "billing_frequency",
    "price_eur",
    "currency",
    "payment_method",
    "country_code",
)

# Fields of an AgreedTerm revision that are safe to surface alongside the
# contract. ``id`` and ``product_subscription_id`` are UUIDs that re-identify
# the contract/revision pair and stay out; ``terms_and_conditions`` carries
# document links and stays with the raw record.
_AGREED_TERM_PII_SAFE_FIELDS: tuple[str, ...] = (
    "revision",
    "reason",
    "price_amount_minor",
    "price_currency",
    "billing_frequency",
    "renewal",
    "notice_period_interval",
    "notice_period_number",
    "effective_from",
    "effective_until",
)


def _agreed_terms_pii_safe(sub: Subscription) -> list[dict[str, Any]]:
    """Return the PII-safe revision list for a Subscription.

    Older backend responses predate the field and :attr:`Subscription.agreed_terms`
    is then an empty list, which this helper surfaces as ``[]`` on the attribute
    so dashboards stay consistent.
    """
    return [
        {field: getattr(term, field) for field in _AGREED_TERM_PII_SAFE_FIELDS}
        for term in getattr(sub, "agreed_terms", []) or []
    ]


def _next_price_change(subscriptions: list[Subscription]) -> dict[str, Any] | None:
    """Earliest future price revision across all ACTIVE contracts.

    Returns ``None`` when no ACTIVE contract carries a revision whose
    ``effective_from`` lies after now. On a tie the earliest wins; when the
    chosen revision has no predecessor (rare, backend only publishes the
    current revision) the ``current_price_*`` fields are ``None``.
    """
    now = dt_util.utcnow()
    best: tuple[datetime, Subscription, Any] | None = None
    for sub in subscriptions:
        if sub.status != "ACTIVE":
            continue
        for term in getattr(sub, "agreed_terms", []) or []:
            raw = term.effective_from
            if not raw:
                continue
            try:
                parsed = dt_util.parse_datetime(raw)
            except (TypeError, ValueError):
                parsed = None
            if parsed is None or parsed <= now:
                continue
            if best is None or parsed < best[0]:
                best = (parsed, sub, term)
    if best is None:
        return None
    effective, sub, term = best
    predecessors = [
        t
        for t in (sub.agreed_terms or [])
        if t.effective_from
        and (parsed := dt_util.parse_datetime(t.effective_from)) is not None
        and parsed <= now
    ]
    predecessors.sort(key=lambda t: t.effective_from or "")
    current = predecessors[-1] if predecessors else None
    return {
        "effective_from": effective,
        "subscription_type": sub.type,
        "next_price_amount_minor": term.price_amount_minor,
        "next_price_currency": term.price_currency,
        "next_billing_frequency": term.billing_frequency,
        "current_price_amount_minor": current.price_amount_minor if current else None,
        "current_price_currency": current.price_currency if current else None,
    }


class OneKomma5ActiveSubscriptionsSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: number of active contracts; PII-safe contract list.

    State is the count of subscriptions with ``status == "ACTIVE"``. The full
    PII-redacted contract list sits on the ``contracts`` attribute for
    dashboards. Setup-time captured — subscriptions change on contract events,
    not during normal runtime.
    """

    _attr_translation_key = "active_subscriptions"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:file-document-check-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        subscriptions: list[Subscription],
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "active_subscriptions")
        self._subscriptions = subscriptions

    @property
    def native_value(self) -> int:
        return sum(1 for s in self._subscriptions if s.status == "ACTIVE")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "contracts": [
                {
                    **{
                        field: getattr(sub, field)
                        for field in _SUBSCRIPTION_PII_SAFE_FIELDS
                    },
                    "agreed_terms": _agreed_terms_pii_safe(sub),
                }
                for sub in self._subscriptions
            ]
        }


class OneKomma5SubscriptionEligibilitySensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: 1KOMMA5°Care add-on eligibility.

    State is the number of add-ons the account qualifies for. Attributes list
    the eligible product types and the gated ones with the CRM-provided reason.
    """

    _attr_translation_key = "subscription_eligibility"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:gift-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        eligibility: list[SubscriptionEligibility],
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "subscription_eligibility"
        )
        self._eligibility = eligibility

    @property
    def native_value(self) -> int:
        return sum(1 for item in self._eligibility if item.eligible)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "eligible": [item.type for item in self._eligibility if item.eligible],
            "ineligible": [
                {"type": item.type, "reason": item.reason}
                for item in self._eligibility
                if not item.eligible
            ],
        }


class OneKomma5NextPriceChangeSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic sensor: next planned subscription price change.

    State is the ISO-timestamp of the earliest future ``effective_from`` across
    all ACTIVE contract revisions, or ``None`` when no future revision exists.
    The attribute dict carries the subscription type, the next price (minor
    units + currency + billing frequency) and the current revision's price for
    comparison. Setup-time captured, same lifecycle as ``active_subscriptions``.
    """

    _attr_translation_key = "next_subscription_price_change"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:cash-clock"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        subscriptions: list[Subscription],
    ) -> None:
        super().__init__(
            coordinator, system_id, system_name, "next_subscription_price_change"
        )
        self._subscriptions = subscriptions

    @property
    def native_value(self) -> datetime | None:
        info = _next_price_change(self._subscriptions)
        return info["effective_from"] if info else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = _next_price_change(self._subscriptions)
        if not info:
            return {}
        return {
            "subscription_type": info["subscription_type"],
            "next_price_amount_minor": info["next_price_amount_minor"],
            "next_price_currency": info["next_price_currency"],
            "next_billing_frequency": info["next_billing_frequency"],
            "current_price_amount_minor": info["current_price_amount_minor"],
            "current_price_currency": info["current_price_currency"],
        }


# ENUM option keys for the EMP backend sensor. Lowercase + ASCII-only to
# satisfy hassfest's translation-key pattern [a-z0-9-_]+; translations map
# each key to the display-cased label ("gridx" → "GridX", "1k5" → "1KOMMA5°").
_EMP_BACKEND_OPTIONS: tuple[str, ...] = ("gridx", "1k5", "unknown")


class OneKomma5EmpBackendSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """Diagnostic ENUM sensor exposing the account's EMP backend ("gridx" / "1k5")."""

    _attr_translation_key = "emp_backend"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(_EMP_BACKEND_OPTIONS)
    _attr_icon = "mdi:server-outline"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        emp_type: str | None,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, "emp_backend")
        key = (emp_type or "").lower()
        self._emp_type = key if key in _EMP_BACKEND_OPTIONS else "unknown"

    @property
    def native_value(self) -> str:
        return self._emp_type


# ENUM option keys for the authoritative §14a-EnWG enrolment sensor. The SDK
# returns the raw slug (`"module-1"` observed, `"module-3"` hypothesis) with a
# hyphen; hassfest's translation-key pattern [a-z0-9-_]+ accepts both, but HA
# ENUM options conventionally use underscores, and we keep the mapping tight.
_ENWG14A_MODULE_OPTIONS: tuple[str, ...] = ("none", "module_1", "module_3", "unknown")
_ENWG14A_SDK_TO_OPTION: dict[str, str] = {
    "module-1": "module_1",
    "module-3": "module_3",
}


class OneKomma5Enwg14aModuleSensor(OneKomma5SystemStatusEntity, SensorEntity):
    """§14a EnWG enrolment ENUM sensor backed by the authoritative site-info endpoint."""

    _attr_translation_key = "enwg14a_module"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(_ENWG14A_MODULE_OPTIONS)
    _attr_icon = "mdi:gavel"
    _device_key = "meter"

    def __init__(
        self,
        coordinator: OneKomma5SystemStatusCoordinator,
        system_id: str,
        system_name: str,
        *,
        asset: Asset | None = None,
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "enwg14a_module",
            asset=asset,
            parent_device_id=parent_device_id,
        )

    @property
    def native_value(self) -> str:
        data = self.coordinator.data
        if data is None or data.system_info is None:
            return "unknown"
        module = data.system_info.enwg14a_module
        if module is None:
            return "none"
        value = module.value or ""
        return _ENWG14A_SDK_TO_OPTION.get(value, "unknown")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        data = self.coordinator.data
        if data is None or data.system_info is None:
            return None
        module = data.system_info.enwg14a_module
        if module is None:
            return {"valid_from_date": None}
        return {"valid_from_date": module.valid_from_date}


# Working-Hypothesis basis string surfaced as the `basis` attribute on the
# Modul-1 sensor. Pending a second-grid-area data point for confirmation.
_MODULE1_BASIS = "§14a EnWG Modul 1 (BNetzA BK6-22-300); working hypothesis, net figure"
# German consumer VAT; the API value is net, published tariff tables are gross.
_GERMAN_VAT_MULTIPLIER = 1.19


class OneKomma5GridFeeReductionSensor(OneKomma5HeartbeatPricesEntity, SensorEntity):
    """§14a EnWG Modul 1 annual net grid-fee reduction (EUR/year)."""

    _attr_translation_key = "module1_grid_fee_reduction_annual"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:transmission-tower"
    _device_key = "meter"

    def __init__(
        self,
        coordinator: OneKomma5HeartbeatPricesCoordinator,
        system_id: str,
        system_name: str,
        *,
        asset: Asset | None = None,
        currency: str = "EUR",
        parent_device_id: str | None = None,
        system_status_coordinator: OneKomma5SystemStatusCoordinator | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "module1_grid_fee_reduction_annual",
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._attr_native_unit_of_measurement = currency
        self._system_status_coordinator = system_status_coordinator

    def _window(self) -> HeartbeatPriceWindow | None:
        prices = self.coordinator.data
        if prices is None:
            return None
        return prices.year

    def _enwg14a_valid_from(self) -> str | None:
        if self._system_status_coordinator is None:
            return None
        data = self._system_status_coordinator.data
        if data is None or data.system_info is None:
            return None
        module = data.system_info.enwg14a_module
        if module is None:
            return None
        return module.valid_from_date

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        window = self._window()
        return window is not None and window.module1_provisioning_date is not None

    @property
    def native_value(self) -> float | None:
        window = self._window()
        if window is None:
            return None
        return window.module1_savings_per_year_eur

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        window = self._window()
        if window is None:
            return None
        base = window.module1_savings_per_year_eur
        gross = round(base * _GERMAN_VAT_MULTIPLIER, 2) if base is not None else None
        return {
            "provisioning_date": window.module1_provisioning_date,
            "enwg14a_module_valid_from": self._enwg14a_valid_from(),
            "gross_estimate_eur_assumption": gross,
            "basis": _MODULE1_BASIS,
        }


# §14a-Modul-3 bundle (variable Netzentgelte HT/NT per BK6-22-300). Backend
# started returning the fields on `/api/v3/heartbeat-prices` in 2026-10; the
# SDK maps them from v1.1.6 onward. Values are `None` until the site opts in.
_MODULE3_BASIS = (
    "§14a EnWG Modul 3 (BNetzA BK6-22-300, variable Netzentgelte HT/NT); net figure"
)


class OneKomma5Module3SavingsSensor(OneKomma5HeartbeatPricesEntity, SensorEntity):
    """§14a EnWG Modul 3 annual net grid-fee savings from variable HT/NT (EUR/year)."""

    _attr_translation_key = "module3_grid_fee_savings_annual"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_state_class = SensorStateClass.TOTAL
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 2
    _attr_icon = "mdi:transmission-tower-export"
    _device_key = "meter"

    def __init__(
        self,
        coordinator: OneKomma5HeartbeatPricesCoordinator,
        system_id: str,
        system_name: str,
        *,
        asset: Asset | None = None,
        currency: str = "EUR",
        parent_device_id: str | None = None,
        system_status_coordinator: OneKomma5SystemStatusCoordinator | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "module3_grid_fee_savings_annual",
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._attr_native_unit_of_measurement = currency
        self._system_status_coordinator = system_status_coordinator

    def _window(self) -> HeartbeatPriceWindow | None:
        prices = self.coordinator.data
        if prices is None:
            return None
        return prices.year

    def _enwg14a_valid_from(self) -> str | None:
        if self._system_status_coordinator is None:
            return None
        data = self._system_status_coordinator.data
        if data is None or data.system_info is None:
            return None
        module = data.system_info.enwg14a_module
        if module is None:
            return None
        return module.valid_from_date

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        window = self._window()
        return window is not None and window.module3_total_savings_eur is not None

    @property
    def native_value(self) -> float | None:
        window = self._window()
        if window is None:
            return None
        return window.module3_total_savings_eur

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        window = self._window()
        if window is None:
            return None
        base = window.module3_total_savings_eur
        gross = round(base * _GERMAN_VAT_MULTIPLIER, 2) if base is not None else None
        return {
            "comparison_grid_fee_eur_per_kwh": window.comparison_grid_fee_eur_per_kwh,
            "comparison_grid_fees_total_eur": window.comparison_grid_fees_total_eur,
            "variable_grid_fee_eur_per_kwh": window.variable_grid_fee_eur_per_kwh,
            "variable_grid_fees_total_eur": window.variable_grid_fees_total_eur,
            "enwg14a_total_savings_eur": window.enwg14a_total_savings_eur,
            "enwg14a_module_valid_from": self._enwg14a_valid_from(),
            "gross_estimate_eur_assumption": gross,
            "basis": _MODULE3_BASIS,
        }


class OneKomma5Enwg14aGridFeeCurrentSensor(
    QuarterHourUpdateMixin, OneKomma5PriceEntity, SensorEntity
):
    """Live §14a-EnWG-Netzentgelt per kWh for the active 15-minute slot.

    Sources the per-slot ``enwg14a_grid_fee`` dict added to ``MarketPrices``
    in SDK 1.2.1. State is the net value; the VAT-inclusive counterpart is
    exposed as the ``price_with_vat`` attribute so automations can key off
    either number.

    Populated for §14a **Modul 3** sites (variable Netzentgelte HT/NT); the
    time-of-day rate is the point of Modul 3. Stays unavailable on **Modul 1**
    sites (flat annual rebate) and on non-§14a sites — Modul 1 has no per-slot
    component, so the backend returns an empty dict. The annual Modul-1-rebate
    is covered by ``module1_grid_fee_reduction_annual``.
    """

    _attr_translation_key = "enwg14a_grid_fee_current"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 4
    _attr_icon = "mdi:transmission-tower-import"
    _device_key = "meter"

    def __init__(
        self,
        coordinator: OneKomma5PriceCoordinator,
        system_id: str,
        system_name: str,
        *,
        asset: Asset | None = None,
        currency: str = "EUR",
        parent_device_id: str | None = None,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            "enwg14a_grid_fee_current",
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._attr_native_unit_of_measurement = currency_per_kwh(currency)

    async def async_added_to_hass(self) -> None:
        """Re-render at every :00/:15/:30/:45 to track the active slot."""
        await super().async_added_to_hass()
        self._async_register_quarter_hour_update()

    def _grid_fees(self) -> dict[str, float] | None:
        if self.coordinator.data is None:
            return None
        return getattr(self.coordinator.data.market_prices, "enwg14a_grid_fee", None)

    def _grid_fees_with_vat(self) -> dict[str, float] | None:
        if self.coordinator.data is None:
            return None
        return getattr(
            self.coordinator.data.market_prices, "enwg14a_grid_fee_with_vat", None
        )

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        fees = self._grid_fees()
        return bool(fees)

    @property
    def native_value(self) -> float | None:
        return get_current_price(self._grid_fees() or {})

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        with_vat = get_current_price(self._grid_fees_with_vat() or {})
        if with_vat is None:
            return None
        attrs: dict[str, Any] = {"price_with_vat": with_vat}
        data = self.coordinator.data
        net = getattr(data, "enwg14a_grid_fee", None) or {}
        gross = getattr(data, "enwg14a_grid_fee_with_vat", None) or {}
        if net and gross:
            # 30 h HT/NT forecast so Lovelace cards can plot the rate alongside
            # the spot-price curve. Horizon mirrors current_electricity_price.
            attrs["forecast"] = build_grid_fee_forecast(net, gross, horizon_hours=30)
        return attrs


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


class OneKomma5ApplianceLiveSensor(OneKomma5Entity, SensorEntity):
    """Live power of one wallbox or heat pump on a multi-device site.

    Reads the per-device card from ``LiveOverview.ev_chargers`` /
    ``heat_pumps`` (SDK 1.6.0, ``summaryCards``) whose ``applianceId`` equals
    the wallbox's ``Wallbox.id`` and the heat pump's ``Asset.id``. Only
    created when a site has more than one device of the kind: with a single
    device the card repeats the aggregate ``ev_chargers_power`` /
    ``heat_pumps_power`` sensor.
    """

    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_suggested_display_precision = 0

    # kind -> (LiveOverview list attribute, translation key)
    _KINDS: dict[str, tuple[str, str]] = {
        "wallbox": ("ev_chargers", "wallbox_power"),
        "heat_pump": ("heat_pumps", "heat_pump_power_named"),
    }

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        kind: str,
        appliance_id: str,
        *,
        device_info: DeviceInfo | None = None,
        asset: Any | None = None,
        parent_device_id: str | None = None,
        label: str | None = None,
    ) -> None:
        list_attr, translation_key = self._KINDS[kind]
        super().__init__(
            coordinator,
            system_id,
            system_name,
            f"{kind}_{appliance_id}_power",
            device_key=None if device_info is not None else kind,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        if device_info is not None:
            self._attr_device_info = device_info
        self._attr_translation_key = translation_key
        if label is not None:
            self._attr_translation_placeholders = {"name": label}
        self._list_attr = list_attr
        self._appliance_id = appliance_id

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        for card in getattr(data.live_overview, self._list_attr, None) or []:
            if card.appliance_id == self._appliance_id:
                return cast(float | None, card.power)
        return None
