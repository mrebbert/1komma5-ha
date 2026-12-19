"""Sensor platform for the 1KOMMA5° integration.

This file only wires descriptions to entities in ``async_setup_entry``.
Description dataclasses and the SENSORS tuples live in
``sensor_descriptions.py``; entity classes live in the ``sensor_entities/`` package.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from homeassistant.components.sensor import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.sensor import SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import slugify

from . import OneKomma5ConfigEntry, OneKomma5Data
from .const import (
    CONF_CHARGING_WINDOW_DURATION_MINUTES,
    CONF_FEED_IN_TARIFF,
    DEFAULT_CHARGING_WINDOW_DURATION_MINUTES,
    DEFAULT_FEED_IN_TARIFF,
)
from .entity import (
    apply_stable_entity_ids,
    attach_to_wallbox_sub_device,
    resolve_asset,
    resolve_assets_by_type,
)
from .helpers import supports_charging_sessions
from .sensor_descriptions import (
    BATTERY_SPLIT_DESCRIPTORS,
    CONSUMER_COST_SPECS,
    ENERGY_SENSOR_KEYS,
    EV_MONTHLY_SENSORS,
    EV_SENSORS,
    EV_SESSION_SENSORS,
    LIVE_SENSORS,
    OPTIMIZATION_SENSORS,
    PRICE_SENSORS,
    WEATHER_SENSORS,
    OneKomma5SensorDescription,
)
from .sensor_entities import (
    OneKomma5ActiveFeaturesSensor,
    OneKomma5ActiveSubscriptionsSensor,
    OneKomma5ApplianceLiveSensor,
    OneKomma5CheapestChargingWindowSensor,
    OneKomma5CheapestChargingWindowTomorrowSensor,
    OneKomma5ConsumerCostSensor,
    OneKomma5CostSensor,
    OneKomma5DailySavingsSensor,
    OneKomma5DayTotalSensor,
    OneKomma5DiagnosticSensor,
    OneKomma5DynamicPulsePriceGuaranteeSensor,
    OneKomma5EmpBackendSensor,
    OneKomma5EnergySensor,
    OneKomma5Enwg14aGridFeeCurrentSensor,
    OneKomma5Enwg14aModuleSensor,
    OneKomma5EVMonthlySensor,
    OneKomma5EVSensor,
    OneKomma5EVSessionSensor,
    OneKomma5FeedInRevenueSensor,
    OneKomma5GridFeeReductionSensor,
    OneKomma5LiveSensor,
    OneKomma5Module3SavingsSensor,
    OneKomma5NextPriceChangeSensor,
    OneKomma5OptimizationSensor,
    OneKomma5PriceSensor,
    OneKomma5StablePriceSensor,
    OneKomma5SubscriptionEligibilitySensor,
    OneKomma5SystemAgeDaysSensor,
    OneKomma5WallboxVehicleSocSensor,
    OneKomma5WeatherSensor,
)

# Coordinator-based reads; see binary_sensor.py for the rationale.
PARALLEL_UPDATES = 0

# FoxESS-style installs expose the battery as its own `BATTERY` asset
# separate from the inverter (`PV_SYSTEM`); Sungrow-style installs report
# a single `HYBRID` asset with the battery integrated. The battery-related
# power/energy sensors move to the dedicated `battery` sub-device only when
# the cloud reports a separate `BATTERY` asset, so single-`HYBRID` users
# don't grow an empty battery device.
_BATTERY_ENTITY_KEYS = frozenset(
    {
        "battery_power",
        "battery_soc",
        "battery_charge_power",
        "battery_discharge_power",
    }
)


@dataclass(frozen=True)
class _Site:
    """What the entity builders below read from the config entry."""

    data: OneKomma5Data
    options: Mapping[str, Any]
    system_id: str
    system_name: str
    currency: str
    # Empty while the system-status coordinator has no data yet (first-refresh
    # rate limit): entities then sit on the system parent until a later reload
    # picks the sub-devices up.
    assets_by_type: dict[str, Any]

    def asset(self, device_key: str | None) -> Any | None:
        """Return the asset behind a sub-device key, if the cloud reports one."""
        return resolve_asset(self.assets_by_type, device_key)

    def adapt(self, desc: OneKomma5SensorDescription) -> OneKomma5SensorDescription:
        """Move battery sensors to the battery sub-device when it exists."""
        if desc.key in _BATTERY_ENTITY_KEYS and "BATTERY" in self.assets_by_type:
            return replace(desc, device_key="battery")
        return desc


async def async_setup_entry(
    hass: HomeAssistant,
    entry: OneKomma5ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up sensor entities from a config entry."""
    data = entry.runtime_data
    site = _Site(
        data=data,
        options=entry.options,
        system_id=data.system.id(),
        system_name=data.system_name,
        currency=data.currency,
        assets_by_type=resolve_assets_by_type(data),
    )
    # The cost sensors read this price through a callable, so they do not hold
    # a reference to the entity itself.
    stable_price = OneKomma5StablePriceSensor(
        data.price_coordinator,
        site.system_id,
        site.system_name,
        currency=site.currency,
    )
    entities: list[SensorEntity] = [
        *_live_and_energy_entities(site),
        *_appliance_entities(site),
        *_price_entities(site, stable_price),
        *_cost_entities(site, stable_price),
        *_grid_fee_entities(site),
        *_optimization_and_weather_entities(site),
        *_ev_entities(site),
        *_ev_session_entities(site),
        *_account_entities(site),
        *_diagnostic_entities(site),
        *_system_info_entities(site),
    ]
    apply_stable_entity_ids(entities, SENSOR_DOMAIN)
    async_add_entities(entities)


def _live_and_energy_entities(site: _Site) -> list[SensorEntity]:
    """Live overview sensors plus the kWh sensors integrated from them."""
    data = site.data

    def build(
        cls: Callable[..., SensorEntity], desc: OneKomma5SensorDescription
    ) -> SensorEntity:
        return cls(
            data.live_coordinator,
            site.system_id,
            site.system_name,
            desc,
            asset=site.asset(desc.device_key),
            parent_device_id=data.system_device_id,
        )

    # Battery re-routing runs once per descriptor; the lists below reuse it.
    live = [site.adapt(d) for d in LIVE_SENSORS]
    battery_split = [site.adapt(d) for d in BATTERY_SPLIT_DESCRIPTORS]
    return [
        *(build(OneKomma5LiveSensor, d) for d in live),
        # Trapezoidal integration of the power sensors.
        *(build(OneKomma5EnergySensor, d) for d in live if d.key in ENERGY_SENSOR_KEYS),
        # Battery charge / discharge direction.
        *(build(OneKomma5EnergySensor, d) for d in battery_split),
    ]


def _appliance_entities(site: _Site) -> list[SensorEntity]:
    """Live power per wallbox and per heat pump, on multi-device sites only.

    With one wallbox or one heat pump the per-device card repeats the
    aggregate sensor. The vehicle SoC sensor is the exception: every wallbox
    gets one. The wallbox count must match the count the sub-devices were
    registered with. The unique_ids carry the API ids; the entity_ids read
    the device name instead.
    """
    data = site.data
    entities: list[SensorEntity] = []

    wallbox_count = len(data.wallboxes)
    multi = wallbox_count > 1
    for index, wallbox in enumerate(data.wallboxes, start=1):
        if not wallbox.id:
            continue
        device_info = attach_to_wallbox_sub_device(
            site.system_id, wallbox.id, wallbox_count
        )
        slug = (
            (slugify(wallbox.name or "") or f"wallbox_{index}") if multi else "wallbox"
        )
        # The vehicle SoC exists per wallbox, also on single-wallbox sites.
        entities.append(
            OneKomma5WallboxVehicleSocSensor(
                data.live_coordinator,
                site.system_id,
                site.system_name,
                wallbox.id,
                device_info=device_info,
                object_id_suffix=f"{slug}_vehicle_soc",
            )
        )
        if multi:
            entities.append(
                OneKomma5ApplianceLiveSensor(
                    data.live_coordinator,
                    site.system_id,
                    site.system_name,
                    "wallbox",
                    wallbox.id,
                    device_info=device_info,
                    object_id_suffix=f"{slug}_power",
                )
            )

    status_data = data.system_status_coordinator.data
    assets = status_data.assets_by_type_list if status_data is not None else {}
    heat_pumps = [a for a in assets.get("HEAT_PUMP", []) if getattr(a, "id", None)]
    if len(heat_pumps) > 1:
        for index, heat_pump in enumerate(heat_pumps, start=1):
            label = getattr(heat_pump, "name", None) or str(index)
            entities.append(
                OneKomma5ApplianceLiveSensor(
                    data.live_coordinator,
                    site.system_id,
                    site.system_name,
                    "heat_pump",
                    heat_pump.id,
                    asset=site.asset("heat_pump"),
                    parent_device_id=data.system_device_id,
                    label=label,
                    object_id_suffix=f"heat_pump_{slugify(label)}_power",
                )
            )
    return entities


def _price_entities(
    site: _Site, stable_price: OneKomma5StablePriceSensor
) -> list[SensorEntity]:
    """Price sensors, day totals, the stable price and the cheapest windows."""
    coordinator = site.data.price_coordinator
    # Duration is option-driven (default 60 min, multiples of 15).
    window_minutes = site.options.get(
        CONF_CHARGING_WINDOW_DURATION_MINUTES,
        DEFAULT_CHARGING_WINDOW_DURATION_MINUTES,
    )
    return [
        *(
            OneKomma5PriceSensor(
                coordinator,
                site.system_id,
                site.system_name,
                desc,
                currency=site.currency,
            )
            for desc in PRICE_SENSORS
        ),
        # Vendor-computed day totals, read from the price payload the
        # coordinator already fetches.
        *(
            OneKomma5DayTotalSensor(
                coordinator,
                site.system_id,
                site.system_name,
                kind,
                currency=site.currency,
            )
            for kind in ("supply", "feed_in")
        ),
        stable_price,
        OneKomma5CheapestChargingWindowSensor(
            coordinator, site.system_id, site.system_name, window_minutes
        ),
        OneKomma5CheapestChargingWindowTomorrowSensor(
            coordinator, site.system_id, site.system_name, window_minutes
        ),
    ]


def _cost_entities(
    site: _Site, stable_price: OneKomma5StablePriceSensor
) -> list[SensorEntity]:
    """Accumulated grid cost, per-consumer cost shares and feed-in revenue."""
    data = site.data

    def price() -> float | None:
        return stable_price.stable_price

    return [
        OneKomma5CostSensor(
            data.live_coordinator,
            site.system_id,
            site.system_name,
            price,
            currency=site.currency,
        ),
        # Proportional share of the grid-import cost. The four shares sum to
        # `electricity_cost` (invariant verified by tests).
        *(
            OneKomma5ConsumerCostSensor(
                data.live_coordinator,
                site.system_id,
                site.system_name,
                price,
                attr,
                key,
                device_key=device_key,
                asset=site.asset(device_key),
                currency=site.currency,
                parent_device_id=data.system_device_id,
            )
            for attr, key, device_key in CONSUMER_COST_SPECS
        ),
        OneKomma5FeedInRevenueSensor(
            data.live_coordinator,
            site.system_id,
            site.system_name,
            site.options.get(CONF_FEED_IN_TARIFF, DEFAULT_FEED_IN_TARIFF),
            asset=site.asset("meter"),
            currency=site.currency,
            parent_device_id=data.system_device_id,
        ),
    ]


def _grid_fee_entities(site: _Site) -> list[SensorEntity]:
    """§14a EnWG sensors, all parented to the meter sub-device."""
    data = site.data
    heartbeat_prices = data.heartbeat_prices_coordinator
    status = data.system_status_coordinator
    meter: dict[str, Any] = {
        "asset": site.asset("meter"),
        "parent_device_id": data.system_device_id,
    }
    return [
        # Modul 1: flat grid-fee reduction.
        OneKomma5GridFeeReductionSensor(
            heartbeat_prices,
            site.system_id,
            site.system_name,
            currency=site.currency,
            system_status_coordinator=status,
            **meter,
        ),
        # Modul 3: savings from the variable grid fees.
        OneKomma5Module3SavingsSensor(
            heartbeat_prices,
            site.system_id,
            site.system_name,
            currency=site.currency,
            system_status_coordinator=status,
            **meter,
        ),
        # Enrolment state from the site system-info endpoint (SDK 1.1.8+):
        # "none", "module_1", "module_3", or "unknown" when the fetch failed or
        # returned a slug we do not map yet. Always registers.
        OneKomma5Enwg14aModuleSensor(status, site.system_id, site.system_name, **meter),
        # Live grid fee per kWh for the active 15-min slot (SDK 1.2.1+).
        # Unavailable while the SDK returns no value (not enrolled, or the
        # region does not expose it yet).
        OneKomma5Enwg14aGridFeeCurrentSensor(
            data.price_coordinator,
            site.system_id,
            site.system_name,
            currency=site.currency,
            **meter,
        ),
    ]


def _optimization_and_weather_entities(site: _Site) -> list[SensorEntity]:
    """Optimization sensors and the sunshine forecast (extra to the weather entity)."""
    data = site.data
    return [
        *(
            OneKomma5OptimizationSensor(
                data.optimization_coordinator,
                site.system_id,
                site.system_name,
                desc,
                currency=site.currency,
            )
            for desc in OPTIMIZATION_SENSORS
        ),
        *(
            OneKomma5WeatherSensor(
                data.weather_coordinator, site.system_id, site.system_name, desc
            )
            for desc in WEATHER_SENSORS
        ),
    ]


def _ev_entities(site: _Site) -> list[SensorEntity]:
    """One sensor set per vehicle.

    Each set hangs under the paired wallbox sub-device when the cloud reports
    a pairing, otherwise under the system parent (unpaired vehicle or
    single-wallbox setup).
    """
    data = site.data
    live = data.live_coordinator
    if not live.data:
        return []
    return [
        OneKomma5EVSensor(live, site.system_id, site.system_name, ev, desc, data)
        for ev in live.data.ev_chargers
        for desc in EV_SENSORS
    ]


def _ev_session_entities(site: _Site) -> list[SensorEntity]:
    """Session and monthly sensors for vehicles whose gateway records sessions.

    Created at setup only for vehicles whose gateway records sessions (the flag
    of the vehicle's detail profile, or a SMARTCAR gateway id when the flag is
    missing); other vehicles get none, so no sensor sits unknown forever.
    """
    data = site.data
    live = data.live_coordinator
    if not live.data:
        return []
    entities: list[SensorEntity] = []
    for ev in live.data.ev_chargers:
        if not supports_charging_sessions(live.data.ev_detail(ev)):
            continue
        entities.extend(
            OneKomma5EVSessionSensor(
                live, site.system_id, site.system_name, ev, desc, data
            )
            for desc in EV_SESSION_SENSORS
        )
        entities.extend(
            OneKomma5EVMonthlySensor(
                live, site.system_id, site.system_name, ev, desc, data
            )
            for desc in EV_MONTHLY_SENSORS
        )
    return entities


def _account_entities(site: _Site) -> list[SensorEntity]:
    """Daily savings and, for Dynamic Pulse accounts, the price guarantee."""
    data = site.data
    entities: list[SensorEntity] = [
        OneKomma5DailySavingsSensor(
            data.energy_coordinator,
            site.system_id,
            site.system_name,
            currency=site.currency,
            co2_saved_kg=data.co2_saved_kg,
        )
    ]
    # Only created when the account has a DYNAMIC_PULSE subscription and the
    # guarantee is populated, so other accounts get no unavailable sensor.
    guarantee = data.price_guarantee
    if guarantee is not None and guarantee.value_eur_per_kwh is not None:
        entities.append(
            OneKomma5DynamicPulsePriceGuaranteeSensor(
                data.system_status_coordinator,
                site.system_id,
                site.system_name,
                guarantee.value_eur_per_kwh,
                guarantee.version,
                currency=site.currency,
            )
        )
    return entities


def _diagnostic_entities(site: _Site) -> list[SensorEntity]:
    """Last successful update per coordinator."""
    data = site.data
    return [
        OneKomma5DiagnosticSensor(coordinator, site.system_id, site.system_name, key)
        for coordinator, key in (
            (data.live_coordinator, "diag_live_update"),
            (data.price_coordinator, "diag_price_update"),
            (data.optimization_coordinator, "diag_optimization_update"),
            (data.weather_coordinator, "diag_weather_update"),
            (data.system_status_coordinator, "diag_system_status_update"),
            (data.energy_coordinator, "diag_energy_update"),
            (data.notifications_coordinator, "diag_notification_update"),
            (data.heartbeat_prices_coordinator, "diag_heartbeat_prices_update"),
        )
    ]


def _system_info_entities(site: _Site) -> list[SensorEntity]:
    """System-status and contract overview, taken from setup-time snapshots.

    ``subscriptions`` and ``subscription_eligibility`` are skipped when the
    setup fetch failed; ``emp_backend`` always registers (falls back to
    ``UNKNOWN``).
    """
    data = site.data
    status = data.system_status_coordinator
    entities: list[SensorEntity] = [
        OneKomma5ActiveFeaturesSensor(status, site.system_id, site.system_name)
    ]
    if data.subscriptions is not None:
        entities.append(
            OneKomma5ActiveSubscriptionsSensor(
                status, site.system_id, site.system_name, data.subscriptions
            )
        )
        entities.append(
            OneKomma5NextPriceChangeSensor(
                status, site.system_id, site.system_name, data.subscriptions
            )
        )
    if data.subscription_eligibility is not None:
        entities.append(
            OneKomma5SubscriptionEligibilitySensor(
                status, site.system_id, site.system_name, data.subscription_eligibility
            )
        )
    entities.append(
        OneKomma5EmpBackendSensor(
            status, site.system_id, site.system_name, data.emp_type
        )
    )
    entities.append(
        OneKomma5SystemAgeDaysSensor(
            status, site.system_id, site.system_name, data.details
        )
    )
    return entities
