"""Binary sensor platform for the 1KOMMA5° integration."""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from onekommafive.models import Wallbox

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor.const import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import OneKomma5ConfigEntry, OneKomma5Data
from .const import DOMAIN
from .entity import (
    ASSET_TYPES_BY_DEVICE_KEY,
    OneKomma5Entity,
    OneKomma5OptimizationEntity,
    OneKomma5PriceEntity,
    OneKomma5SystemStatusEntity,
    QuarterHourUpdateMixin,
    apply_stable_entity_ids,
    asset_redacted_dict,
    attach_to_wallbox_sub_device,
    resolve_asset,
    resolve_assets_by_type,
)
from .helpers import active_optimization_event

# All entities read from the shared DataUpdateCoordinator instances built in
# ``async_setup_entry``; HA does not need to serialise per-platform update
# calls on top of that. Explicit declaration satisfies the Silver quality
# scale rule ``parallel-updates``.
PARALLEL_UPDATES = 0


@dataclass(frozen=True)
class _Site:
    """What the entity builders below read from the config entry."""

    data: OneKomma5Data
    system_id: str
    assets_by_type: dict[str, Any]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OneKomma5ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up binary sensor entities from a config entry."""
    data = entry.runtime_data
    site = _Site(
        data=data,
        system_id=data.system.id(),
        assets_by_type=resolve_assets_by_type(data),
    )
    entities: list[BinarySensorEntity] = [
        *_price_and_site_entities(site),
        *_asset_connectivity_entities(site),
        *_optimization_decision_entities(site),
        *_active_feature_entities(site),
        *_details_flag_entities(site),
        *_wallbox_connectivity_entities(site),
    ]
    # Cable-state sensors exist only for wallboxes that report a state. A
    # wallbox that starts reporting later gets its sensor on the next update.
    plugged_in_done: set[str] = set()
    entities.extend(_wallbox_plugged_in_entities(hass, site, plugged_in_done))
    apply_stable_entity_ids(entities, BINARY_SENSOR_DOMAIN)
    async_add_entities(entities)

    @callback
    def _add_new_plugged_in_sensors() -> None:
        new = _wallbox_plugged_in_entities(hass, site, plugged_in_done)
        if new:
            apply_stable_entity_ids(new, BINARY_SENSOR_DOMAIN)
            async_add_entities(new)

    entry.async_on_unload(
        data.live_coordinator.async_add_listener(_add_new_plugged_in_sensors)
    )


def _price_and_site_entities(site: _Site) -> list[BinarySensorEntity]:
    """Price markers and the site-wide connectivity sensor."""
    data = site.data
    return [
        OneKomma5CheapElectricitySensor(
            data.price_coordinator, site.system_id, data.system_name
        ),
        OneKomma5CheapestHourNowSensor(
            data.price_coordinator, site.system_id, data.system_name
        ),
        OneKomma5SiteConnectivitySensor(
            data.system_status_coordinator, site.system_id, data.system_name
        ),
    ]


def _asset_connectivity_entities(site: _Site) -> list[BinarySensorEntity]:
    """One connectivity sensor per asset type the cloud reports for the site.

    Skipping absent types avoids permanently unavailable sensors on systems
    without e.g. a heat pump.
    """
    data = site.data
    status_data = data.system_status_coordinator.data
    observed_types: set[str] = (
        {a.type for a in status_data.assets}
        if status_data and status_data.assets
        else set()
    )
    entities: list[BinarySensorEntity] = []
    for device_key, translation_key in ASSET_CONNECTIVITY_SENSORS:
        candidate_types = ASSET_TYPES_BY_DEVICE_KEY[device_key]
        matched_type = next((t for t in candidate_types if t in observed_types), None)
        if matched_type is not None:
            entities.append(
                OneKomma5AssetTypeConnectivitySensor(
                    data.system_status_coordinator,
                    site.system_id,
                    data.system_name,
                    matched_type,
                    translation_key,
                    device_key=device_key,
                    asset=site.assets_by_type.get(matched_type),
                    parent_device_id=data.system_device_id,
                )
            )
    return entities


def _optimization_decision_entities(site: _Site) -> list[BinarySensorEntity]:
    """One binary sensor per AI optimization decision."""
    data = site.data
    return [
        OneKomma5OptimizationDecisionSensor(
            data.optimization_coordinator,
            site.system_id,
            data.system_name,
            spec,
            asset=resolve_asset(site.assets_by_type, spec.device_key),
            parent_device_id=data.system_device_id,
        )
        for spec in OPTIMIZATION_DECISION_SENSORS
    ]


def _active_feature_entities(site: _Site) -> list[BinarySensorEntity]:
    """One Boolean per known feature flag in ``active_features``.

    Automations can gate on `binary_sensor.<sys>_dynamic_tariff_active` without
    parsing the ``active_features`` attribute list.
    """
    data = site.data
    return [
        OneKomma5ActiveFeatureBinarySensor(
            data.system_status_coordinator,
            site.system_id,
            data.system_name,
            feature_name,
            translation_key,
        )
        for feature_name, translation_key in ACTIVE_FEATURE_BINARY_SENSORS
    ]


def _details_flag_entities(site: _Site) -> list[BinarySensorEntity]:
    """Flag sensors read from the system details."""
    data = site.data
    return [
        OneKomma5DetailsFlagSensor(
            data.system_status_coordinator,
            site.system_id,
            data.system_name,
            data.details,
            attr,
            translation_key,
            icon,
        )
        for attr, translation_key, icon in DETAILS_FLAG_SENSORS
    ]


def _wallbox_connectivity_entities(site: _Site) -> list[BinarySensorEntity]:
    """Connectivity per wallbox, on multi-wallbox sites only.

    A single wallbox already has the aggregate `wallbox_connected`; an identical
    instance sensor would be noise. Automations can gate on
    `binary_sensor.<sys>_wallbox_<id>_connected`.
    """
    data = site.data
    wallboxes = list(data.wallboxes)
    if len(wallboxes) <= 1:
        return []
    return [
        OneKomma5WallboxConnectivitySensor(
            data.system_status_coordinator,
            site.system_id,
            data.system_name,
            wallbox,
            wallbox_count=len(wallboxes),
        )
        for wallbox in wallboxes
        if getattr(wallbox, "id", None)
    ]


class OneKomma5CheapElectricitySensor(
    QuarterHourUpdateMixin, OneKomma5PriceEntity, BinarySensorEntity
):
    """Binary sensor that is ON when the current price is below the daily average."""

    _attr_translation_key = "cheap_electricity"

    def __init__(self, coordinator: Any, system_id: str, system_name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, "cheap_electricity")

    async def async_added_to_hass(self) -> None:
        """Register quarter-hour update so the sensor reflects the active slot."""
        await super().async_added_to_hass()
        self._async_register_quarter_hour_update()

    @property
    def is_on(self) -> bool | None:
        """Return True when current price is below the daily average."""
        if self.coordinator.data is None:
            return None
        current = self._dynamic_current_price()
        average = self.coordinator.data.market_prices.average_price_all_in
        if current is None or average is None or average <= 0:
            return None
        return current < average

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose current price, average and their difference."""
        if self.coordinator.data is None:
            return None
        current = self._dynamic_current_price()
        average = self.coordinator.data.market_prices.average_price_all_in
        attrs: dict[str, Any] = {"current_price": current, "average_price": average}
        if current is not None and average is not None:
            attrs["difference"] = round(current - average, 6)
        return attrs


class OneKomma5CheapestHourNowSensor(
    QuarterHourUpdateMixin, OneKomma5PriceEntity, BinarySensorEntity
):
    """Binary sensor ON when the current 15-min slot is cheapest in the next 24h."""

    _attr_translation_key = "cheapest_hour_now"

    def __init__(self, coordinator: Any, system_id: str, system_name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, system_id, system_name, "cheapest_hour_now")

    async def async_added_to_hass(self) -> None:
        """Register quarter-hour update so the sensor reflects the active slot."""
        await super().async_added_to_hass()
        self._async_register_quarter_hour_update()

    def _forecast_within_24h(self) -> list[dict[str, Any]]:
        """Return forecast slots starting within the next 24h.

        The price coordinator fetches today + tomorrow (up to 30h), so without
        this filter the sensor would compare against a slot on the next day
        and almost never flip ON.
        """
        if self.coordinator.data is None or not self.coordinator.data.forecast:
            return []
        horizon = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=24)
        return [
            s
            for s in self.coordinator.data.forecast
            if datetime.datetime.fromisoformat(s["start"]) < horizon
        ]

    def _min_forecast_price(self) -> float | None:
        """Return the minimum price among slots starting within the next 24h."""
        slots = self._forecast_within_24h()
        return min((s["price"] for s in slots), default=None)

    @property
    def is_on(self) -> bool | None:
        """Return True if the current slot price equals the cheapest in the forecast."""
        current = self._dynamic_current_price()
        cheapest = self._min_forecast_price()
        if current is None or cheapest is None:
            return None
        # Use a small tolerance to handle float comparison
        return abs(current - cheapest) < 1e-9

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose current price, cheapest price and the cheapest slot start."""
        if self.coordinator.data is None:
            return None
        current = self._dynamic_current_price()
        slots = self._forecast_within_24h()
        if not slots:
            return {"current_price": current}
        cheapest = min(slots, key=lambda s: s["price"])
        return {
            "current_price": current,
            "cheapest_price": cheapest["price"],
            "cheapest_slot_start": cheapest["start"],
        }


@dataclass(frozen=True)
class OptimizationDecisionSpec:
    """Spec for one ``OneKomma5OptimizationDecisionSensor``.

    ``asset`` is the SDK optimization-event asset string ("BATTERY" / "HEATPUMP");
    ``decision`` is the exact decision-string that flips this sensor ON. ``key``
    doubles as translation key and unique_id suffix. Icons live in
    ``icons.json``, keyed by ``key``.
    """

    key: str
    asset: str
    decision: str
    device_key: str
    include_soc: bool = False


OPTIMIZATION_DECISION_SENSORS: tuple[OptimizationDecisionSpec, ...] = (
    OptimizationDecisionSpec(
        key="optimization_battery_grid_charge",
        asset="BATTERY",
        decision="BATTERY_CHARGE_FROM_GRID",
        device_key="inverter",
        include_soc=True,
    ),
    OptimizationDecisionSpec(
        key="optimization_battery_grid_discharge",
        asset="BATTERY",
        decision="BATTERY_DISCHARGE_TO_GRID",
        device_key="inverter",
        include_soc=True,
    ),
    OptimizationDecisionSpec(
        key="optimization_battery_no_charge",
        asset="BATTERY",
        decision="BATTERY_NO_CHARGE",
        device_key="inverter",
        include_soc=True,
    ),
    OptimizationDecisionSpec(
        key="optimization_battery_no_discharge",
        asset="BATTERY",
        decision="BATTERY_NO_DISCHARGE",
        device_key="inverter",
        include_soc=True,
    ),
    OptimizationDecisionSpec(
        key="optimization_ev_grid_charge",
        asset="EV",
        decision="EV_CHARGE_FROM_GRID",
        device_key="wallbox",
    ),
    OptimizationDecisionSpec(
        key="optimization_heat_pump_recommended",
        asset="HEATPUMP",
        decision="HEATPUMP_RECOMMEND_ON",
        device_key="heat_pump",
    ),
)


class OneKomma5OptimizationDecisionSensor(
    QuarterHourUpdateMixin, OneKomma5OptimizationEntity, BinarySensorEntity
):
    """ON when the currently active optimization event for the configured
    asset (BATTERY / HEATPUMP) matches the configured decision string."""

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        spec: OptimizationDecisionSpec,
        *,
        asset: Any | None = None,
        parent_device_id: str | None = None,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(
            coordinator,
            system_id,
            system_name,
            spec.key,
            device_key=spec.device_key,
            asset=asset,
            parent_device_id=parent_device_id,
        )
        self._spec = spec
        self._attr_translation_key = spec.key

    async def async_added_to_hass(self) -> None:
        """Register quarter-hour update so the sensor flips at slot ends."""
        await super().async_added_to_hass()
        self._async_register_quarter_hour_update()

    def _active_event(self) -> Any | None:
        if self.coordinator.data is None:
            return None
        return active_optimization_event(
            self.coordinator.data.events,
            asset=self._spec.asset,
            now=datetime.datetime.now(tz=datetime.UTC),
        )

    @property
    def is_on(self) -> bool | None:
        """Return True only when the configured decision is currently active."""
        if self.coordinator.data is None:
            return None
        event = self._active_event()
        if event is None:
            return False
        return bool(event.decision == self._spec.decision)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose the active decision details, if any."""
        event = self._active_event()
        if event is None:
            return None
        attrs: dict[str, Any] = {
            "decision": event.decision,
            "from": event.from_time,
            "to": event.to_time,
            "market_price": event.market_price,
        }
        if self._spec.include_soc:
            attrs["state_of_charge"] = event.state_of_charge
        return attrs


class OneKomma5SiteConnectivitySensor(OneKomma5SystemStatusEntity, BinarySensorEntity):
    """Binary sensor: whether the 1KOMMA5° API sees the site as CONNECTED."""

    _attr_translation_key = "site_connected"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(self, coordinator: Any, system_id: str, system_name: str) -> None:
        super().__init__(coordinator, system_id, system_name, "site_connected")

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None or self.coordinator.data.site_status is None:
            return None
        return self.coordinator.data.site_status == "CONNECTED"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {
            "site_status": self.coordinator.data.site_status,
            "asset_count": len(self.coordinator.data.assets),
        }


class OneKomma5AssetTypeConnectivitySensor(
    OneKomma5SystemStatusEntity, BinarySensorEntity
):
    """Per-asset-type connectivity binary sensor.

    AND-logic: ``is_on`` is True only when **every** asset of the configured
    type reports ``connection_status == "CONNECTED"``. A single offline device
    flips the sensor OFF.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        asset_type: str,
        translation_key: str,
        *,
        device_key: str | None = None,
        asset: Any | None = None,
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
        self._asset_type = asset_type
        self._attr_translation_key = translation_key

    def _assets(self) -> list[Any]:
        if self.coordinator.data is None:
            return []
        return [a for a in self.coordinator.data.assets if a.type == self._asset_type]

    @property
    def is_on(self) -> bool | None:
        assets = self._assets()
        if not assets:
            return None
        return all(a.connection_status == "CONNECTED" for a in assets)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        assets = self._assets()
        if not assets:
            return None
        return {
            "count": len(assets),
            "connected_count": sum(
                1 for a in assets if a.connection_status == "CONNECTED"
            ),
            "assets": [asset_redacted_dict(a) for a in assets],
        }


ASSET_CONNECTIVITY_SENSORS = (
    ("inverter", "inverter_connected"),
    ("heat_pump", "heat_pump_connected"),
    ("meter", "meter_connected"),
    ("wallbox", "wallbox_connected"),
)


def _wallbox_plugged_in_entities(
    hass: HomeAssistant, site: _Site, done: set[str]
) -> list[BinarySensorEntity]:
    """Cable-state sensors for wallboxes that report a state.

    A wallbox qualifies when the live data carries a cable state for it, or
    when its sensor already sits in the entity registry (so a wallbox with no
    state right now keeps the sensor it had). ``done`` collects the wallbox
    ids handled so far; each wallbox gets its sensor once.
    """
    data = site.data
    live = data.live_coordinator.data
    states = {w.id: w.plugged_in_state for w in (live.wallboxes if live else [])}
    registry = er.async_get(hass)
    wallbox_count = len(data.wallboxes)
    multi = wallbox_count > 1
    entities: list[BinarySensorEntity] = []
    for index, wallbox in enumerate(data.wallboxes, start=1):
        if not wallbox.id or wallbox.id in done:
            continue
        registered = registry.async_get_entity_id(
            BINARY_SENSOR_DOMAIN,
            DOMAIN,
            f"{site.system_id}_wallbox_{wallbox.id}_plugged_in",
        )
        if states.get(wallbox.id) is None and registered is None:
            continue
        done.add(wallbox.id)
        slug = (
            (slugify(wallbox.name or "") or f"wallbox_{index}") if multi else "wallbox"
        )
        entities.append(
            OneKomma5WallboxPluggedInSensor(
                data.live_coordinator,
                site.system_id,
                data.system_name,
                wallbox.id,
                device_info=attach_to_wallbox_sub_device(
                    site.system_id, wallbox.id, wallbox_count
                ),
                object_id_suffix=f"{slug}_plugged_in",
            )
        )
    return entities


class OneKomma5WallboxPluggedInSensor(OneKomma5Entity, BinarySensorEntity):
    """Whether a vehicle is plugged into one wallbox.

    Reads ``Wallbox.plugged_in_state`` from the live data. ``PLUGGED_IN`` is
    on; any other value is off. The API leaves the field out on some
    firmwares; the sensor then reads unknown. The raw value rides along as an
    attribute because the set of values is open.
    """

    _attr_device_class = BinarySensorDeviceClass.PLUG
    _attr_translation_key = "wallbox_plugged_in"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        wallbox_id: str,
        *,
        device_info: Any,
        object_id_suffix: str,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            f"wallbox_{wallbox_id}_plugged_in",
            device_key=None,
            object_id_suffix=object_id_suffix,
        )
        self._attr_device_info = device_info
        self._wallbox_id = wallbox_id

    def _state(self) -> str | None:
        data = self.coordinator.data
        if data is None:
            return None
        for wallbox in data.wallboxes:
            if wallbox.id == self._wallbox_id:
                return wallbox.plugged_in_state
        return None

    @property
    def is_on(self) -> bool | None:
        state = self._state()
        return None if state is None else state == "PLUGGED_IN"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        state = self._state()
        return None if state is None else {"plugged_in_state": state}


class OneKomma5WallboxConnectivitySensor(
    OneKomma5SystemStatusEntity, BinarySensorEntity
):
    """Per-wallbox connectivity sensor (only on multi-wallbox setups).

    Reflects the connection status of one specific physical wallbox — matched
    to its :class:`EV_CHARGER` asset by ``Wallbox.name``. Complements the
    aggregate ``wallbox_connected`` sensor, which is AND over all wallboxes.
    Automations that need to react to a single wallbox going offline (e.g.
    to notify per garage / carport) can gate on
    ``binary_sensor.<sys>_wallbox_<id>_connected``.
    """

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_translation_key = "wallbox_connected"

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        wallbox: Wallbox,
        *,
        wallbox_count: int,
    ) -> None:
        super().__init__(
            coordinator,
            system_id,
            system_name,
            f"wallbox_{wallbox.id}_connected",
        )
        self._wallbox_id = wallbox.id
        # Name-based match to the EV_CHARGER Asset; kept as a plain string so
        # `_matching_asset` can look up the current status on every state read.
        self._wallbox_name = wallbox.name
        # Re-attach to the wallbox sub-device that setup pre-registered; that
        # device carries the manufacturer / model / firmware / via_device
        # already, so we just declare its identifier.
        self._attr_device_info = attach_to_wallbox_sub_device(
            system_id, wallbox.id, wallbox_count
        )

    def _matching_asset(self) -> Any | None:
        if self.coordinator.data is None:
            return None
        for asset in self.coordinator.data.assets_by_type_list.get("EV_CHARGER", []):
            if getattr(asset, "name", None) == self._wallbox_name:
                return asset
        return None

    @property
    def is_on(self) -> bool | None:
        asset = self._matching_asset()
        if asset is None:
            return None
        return bool(asset.connection_status == "CONNECTED")

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        asset = self._matching_asset()
        if asset is None:
            return None
        return {
            "wallbox_name": self._wallbox_name,
            "asset": asset_redacted_dict(asset),
        }


class OneKomma5ActiveFeatureBinarySensor(
    OneKomma5SystemStatusEntity, BinarySensorEntity
):
    """Binary sensor reflecting whether a specific feature flag is active.

    Splits the `aktive_funktionen` counter sensor (which exposes only a list
    via attributes) into a Boolean entity per feature, so automations can
    gate on `condition: state binary_sensor.X is on` without parsing
    attribute lists.
    """

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        feature_name: str,
        translation_key: str,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, translation_key)
        self._feature_name = feature_name
        self._attr_translation_key = translation_key

    @property
    def is_on(self) -> bool | None:
        if self.coordinator.data is None:
            return None
        return self._feature_name in self.coordinator.data.active_features


# (feature flag in the SDK, translation key in strings.json / locales)
ACTIVE_FEATURE_BINARY_SENSORS = (
    ("DYNAMIC_TARIFF", "dynamic_tariff_active"),
    ("TIME_OF_USE_OPTIMIZATION", "time_of_use_active"),
    ("SMART_CHARGING", "smart_charging_active"),
)


# (SystemDetails attribute, translation key, icon). Both flags surface as
# ``binary_sensor.<system>_<translation_key>``; key doubles as the unique_id
# suffix so registry entries stay stable.
DETAILS_FLAG_SENSORS: tuple[tuple[str, str, str], ...] = (
    ("energy_trader_active", "energy_trader_active", "mdi:transmission-tower"),
    ("dynamic_pulse_compatible", "dynamic_pulse_compatible", "mdi:flash"),
)


class OneKomma5DetailsFlagSensor(OneKomma5SystemStatusEntity, BinarySensorEntity):
    """Binary sensor exposing one Boolean attribute of ``SystemDetails``."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        coordinator: Any,
        system_id: str,
        system_name: str,
        details: Any | None,
        attr: str,
        translation_key: str,
        icon: str,
    ) -> None:
        super().__init__(coordinator, system_id, system_name, translation_key)
        self._details = details
        self._details_attr = attr
        self._attr_translation_key = translation_key
        self._attr_icon = icon

    @property
    def is_on(self) -> bool | None:
        if self._details is None:
            return None
        return getattr(self._details, self._details_attr, None)
