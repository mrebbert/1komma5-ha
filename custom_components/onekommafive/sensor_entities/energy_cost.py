"""Accumulating energy and cost sensors plus the daily savings sensor."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    pass

from homeassistant.components.sensor import (
    RestoreSensor,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfEnergy
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from ..coordinator import LiveData
from ..entity import (
    OneKomma5EnergyEntity,
    OneKomma5Entity,
)
from ..helpers import (
    trapezoidal_delta_kwh,
)
from ..sensor_descriptions import (
    OneKomma5SensorDescription,
)


class OneKomma5AccumulatingSensor(OneKomma5Entity, RestoreSensor):
    """Base class for accumulator sensors via trapezoidal power-signal integration.

    Subclasses provide:
    - ``_get_power_w(data)``: the power value in W to integrate
    - ``_get_kwh_multiplier()``: multiplier for delta_kWh (None to skip the sample)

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
        # RestoreSensor may hand back date/Decimal/str, only accept numerics/strings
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
        """Local midnight, the API resets the daily savings total each day."""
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
