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
    OneKomma5EVMonthlySensorDescription,
    OneKomma5EVSensorDescription,
    OneKomma5EVSessionSensorDescription,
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


class OneKomma5EVSessionSensor(OneKomma5EVEntity, SensorEntity):
    """Sensor over the running charging session of one vehicle.

    Reads the session from ``LiveData.active_sessions`` by vehicle id. Without
    a running session the value is ``None`` (unknown), not zero. The session id
    rides along as an attribute.
    """

    entity_description: OneKomma5EVSessionSensorDescription

    def __init__(
        self,
        coordinator: OneKomma5LiveCoordinator,
        system_id: str,
        system_name: str,
        ev: EVCharger,
        description: OneKomma5EVSessionSensorDescription,
        data: OneKomma5Data,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, ev, description.key, data)
        self.entity_description = description

    def _active_session(self) -> Any | None:
        """Return this vehicle's running session, if any."""
        if self.coordinator.data is None:
            return None
        return next(
            (
                s
                for s in self.coordinator.data.active_sessions
                if s.ev_id == self._ev_id
            ),
            None,
        )

    @property
    def native_value(self) -> Any:
        """Return the value for the running session."""
        ev = self._get_ev()
        if ev is None or self.coordinator.data is None:
            return None
        return self.entity_description.value_fn(
            self._active_session(), self.coordinator.data.ev_detail(ev)
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the backend session id while a session runs."""
        session = self._active_session()
        return None if session is None else {"session_id": session.session_id}


class OneKomma5EVMonthlySensor(OneKomma5EVEntity, SensorEntity):
    """Charging total of one vehicle for the current month.

    The total resets with each month (``last_reset`` is the month's start).
    The cost sensor takes its unit from the backend's ``cost_currency`` and
    stays unknown while that is missing.
    """

    entity_description: OneKomma5EVMonthlySensorDescription

    def __init__(
        self,
        coordinator: OneKomma5LiveCoordinator,
        system_id: str,
        system_name: str,
        ev: EVCharger,
        description: OneKomma5EVMonthlySensorDescription,
        data: OneKomma5Data,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, ev, description.key, data)
        self.entity_description = description

    def _current_summary(self) -> Any | None:
        """Return the summary of the current month, if the backend has one."""
        if self.coordinator.data is None:
            return None
        history = self.coordinator.data.monthly_summaries.get(self._ev_id)
        if history is None:
            return None
        current = dt_util.now().strftime("%Y-%m")
        return next(
            (m for m in history.monthly_summaries if (m.month or "")[:7] == current),
            None,
        )

    @property
    def native_value(self) -> Any:
        """Return the month's total."""
        summary = self._current_summary()
        if summary is None:
            return None
        if self.entity_description.uses_cost_currency and not summary.cost_currency:
            return None
        return self.entity_description.value_fn(summary)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the energy unit, or the backend's currency for cost."""
        if not self.entity_description.uses_cost_currency:
            return self.entity_description.native_unit_of_measurement
        summary = self._current_summary()
        return None if summary is None else summary.cost_currency

    @property
    def last_reset(self) -> datetime | None:
        """Return the start of the month the total belongs to."""
        summary = self._current_summary()
        if summary is None or not summary.month:
            return None
        return dt_util.parse_datetime(summary.month)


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
    only for wallboxes that read the vehicle's SoC themselves. Where the card
    carries ``null``, the sensor falls back on the vehicle assigned to this
    wallbox: the SoC of its running charging session, else the last SoC its
    gateway reported (``EVCharger.latest_soc``, for example SMARTCAR). It differs from the manual
    "Fahrzeug-Akkustand" number, which holds the value the user entered for
    charge planning.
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
            if card.appliance_id == self._wallbox_id and card.current_soc is not None:
                return round(card.current_soc * 100, 1)
        return self._vehicle_gateway_soc(data)

    def _vehicle_gateway_soc(self, data: Any) -> float | None:
        """Return the gateway SoC of the vehicle assigned to this wallbox."""
        wallbox = next((w for w in data.wallboxes if w.id == self._wallbox_id), None)
        assigned = None if wallbox is None else wallbox.assigned_ev_id
        if assigned is None:
            return None
        session = next((s for s in data.active_sessions if s.ev_id == assigned), None)
        soc = None if session is None else session.current_soc
        if soc is None:
            ev = next((e for e in data.ev_chargers if e.id() == assigned), None)
            soc = None if ev is None else data.ev_detail(ev).latest_soc()
        return None if soc is None else round(soc, 1)
