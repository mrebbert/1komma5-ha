"""Sensors fed by the live, EV, optimization, weather and diagnostic coordinators."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from onekommafive.ev_charger import EVCharger

    from .. import OneKomma5Data
    from ..coordinator import (
        OneKomma5LiveCoordinator,
    )

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPower
from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from ..entity import (
    OneKomma5Entity,
    OneKomma5EVEntity,
    OneKomma5OptimizationEntity,
    OneKomma5WeatherEntity,
    SystemEntityBase,
)
from ..sensor_descriptions import (
    OneKomma5EVSensorDescription,
    OneKomma5OptimizationSensorDescription,
    OneKomma5SensorDescription,
    OneKomma5WeatherSensorDescription,
)
from .base import DescriptionValueSensor


class OneKomma5LiveSensor(DescriptionValueSensor, OneKomma5Entity, SensorEntity):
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


class OneKomma5OptimizationSensor(
    DescriptionValueSensor, OneKomma5OptimizationEntity, SensorEntity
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
    DescriptionValueSensor, OneKomma5WeatherEntity, SensorEntity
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
        object_id_suffix: str | None = None,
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
            object_id_suffix=object_id_suffix,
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


class OneKomma5WallboxVehicleSocSensor(OneKomma5Entity, SensorEntity):
    """State of charge of the vehicle plugged into one wallbox.

    Reads ``currentSoc`` (decimal 0-1) from the wallbox's per-device card in
    ``LiveOverview.ev_chargers`` and reports percent. The backend fills it
    only for wallboxes that read the vehicle's SoC themselves; everywhere
    else the card carries ``null`` and the sensor stays unknown. It differs
    from the manual "Fahrzeug-Akkustand" number, which holds the value the
    user entered for charge planning.
    """

    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_suggested_display_precision = 0
    _attr_translation_key = "wallbox_vehicle_soc"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        wallbox_id: str,
        *,
        device_info: DeviceInfo,
        object_id_suffix: str,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            f"wallbox_{wallbox_id}_vehicle_soc",
            device_key=None,
            object_id_suffix=object_id_suffix,
        )
        self._attr_device_info = device_info
        self._wallbox_id = wallbox_id

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data is None:
            return None
        for card in data.live_overview.ev_chargers or []:
            if card.appliance_id == self._wallbox_id:
                soc = card.current_soc
                return None if soc is None else round(soc * 100, 1)
        return None
