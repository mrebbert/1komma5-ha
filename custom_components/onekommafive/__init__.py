"""The 1KOMMA5° integration."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from onekommafive.client import Client
    from onekommafive.models import (
        DeviceGateway,
        Subscription,
        SubscriptionEligibility,
        SystemDetails,
        Wallbox,
    )
    from onekommafive.system import System

from .const import (
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SYSTEM_ID,
    CONF_USERNAME,
    DOMAIN,
)
from .coordinator import (
    OneKomma5EnergyCoordinator,
    OneKomma5HeartbeatPricesCoordinator,
    OneKomma5LiveCoordinator,
    OneKomma5NotificationsCoordinator,
    OneKomma5OptimizationCoordinator,
    OneKomma5PriceCoordinator,
    OneKomma5SystemStatusCoordinator,
    OneKomma5WeatherCoordinator,
)
from .entity import (
    asset_device_info,
    device_info_kwargs,
    get_emp_type,
    is_1k5_backend,
    system_device_info,
    wallbox_sub_device_key,
)
from .helpers import resolve_currency
from .helpers import sdk_version as _read_sdk_version
from .services import async_setup_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.CALENDAR,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.NUMBER,
    Platform.TIME,
    Platform.WEATHER,
]


@dataclass(frozen=True)
class PriceGuarantee:
    """DP price-guarantee snapshot; value normalized to EUR/kWh."""

    value_eur_per_kwh: float | None
    version: str | None


@dataclass
class OneKomma5Data:
    """Runtime data stored in the config entry."""

    live_coordinator: OneKomma5LiveCoordinator
    price_coordinator: OneKomma5PriceCoordinator
    optimization_coordinator: OneKomma5OptimizationCoordinator
    weather_coordinator: OneKomma5WeatherCoordinator
    system_status_coordinator: OneKomma5SystemStatusCoordinator
    energy_coordinator: OneKomma5EnergyCoordinator
    notifications_coordinator: OneKomma5NotificationsCoordinator
    heartbeat_prices_coordinator: OneKomma5HeartbeatPricesCoordinator
    system: System
    system_name: str  # resolved from ``system.info()`` at setup for entity DeviceInfo
    # Full SystemDetails captured once at setup. Used only for diagnostics —
    # never surfaced as entities. None if the call failed at setup.
    details: SystemDetails | None
    customer_id: str | None  # sliced off details for the system-status coordinator
    currency: str  # ISO 4217 code derived from details.address_country (default EUR)
    price_guarantee: PriceGuarantee | None
    co2_saved_kg: float | None  # lifetime CO2 saved (kg), captured once at setup
    # Subscriptions & add-on eligibility; captured once at setup. None marks a
    # fetch failure; [] a legitimately empty list. Never surfaced as raw —
    # entities whitelist PII-safe fields only.
    subscriptions: list[Subscription] | None
    subscription_eligibility: list[SubscriptionEligibility] | None
    system_device_id: (
        str  # device_registry ID of the system parent device (via_device_id)
    )
    emp_type: str | None  # SystemDetails.emp_type, e.g. "GRIDX" or "1K5"
    sdk_version: (
        str | None
    )  # installed onekommafive SDK version; cached to keep diag async-safe
    wallboxes: list[Wallbox]  # physical wallboxes, drives multi-wallbox sub-devices
    # {Wallbox.id: device_registry id}; used to via_device the paired EV
    wallbox_device_ids: dict[str, str]
    device_gateways: list[DeviceGateway]  # Heartbeat gateways, surfaces in diagnostics

    def named_coordinators(self) -> dict[str, DataUpdateCoordinator[Any]]:
        """Return the eight coordinators keyed by their service/diagnostics label.

        Single source of truth: adding a ninth coordinator now updates
        ``services.refresh_now``, the diagnostics dump and the system-health
        panel in one place.
        """
        return {
            "live": self.live_coordinator,
            "price": self.price_coordinator,
            "optimization": self.optimization_coordinator,
            "weather": self.weather_coordinator,
            "system_status": self.system_status_coordinator,
            "energy": self.energy_coordinator,
            "notifications": self.notifications_coordinator,
            "heartbeat_prices": self.heartbeat_prices_coordinator,
        }


type OneKomma5ConfigEntry = ConfigEntry[OneKomma5Data]


async def _safe_afetch[T](label: str, factory: Callable[[], Awaitable[T]]) -> T | None:
    """Await a setup-time SDK coroutine; log and swallow any failure."""
    try:
        return await factory()
    except Exception as err:
        _LOGGER.warning("%s fetch failed: %s", label, err)
        return None


def _token_cache_path(hass: HomeAssistant, entry_id: str) -> Path:
    """Per-entry SDK token cache under HA's storage dir.

    The SDK's ``token_cache`` is a file under a user-writable path; the HA
    ``.storage`` dir fits the bill and is already backed up as part of HA
    snapshots. One file per config entry prevents cross-entry bleed when
    an account holds multiple systems configured separately.
    """
    return Path(hass.config.path(".storage", f"onekommafive.token.{entry_id}"))


def _remove_token_cache(path: Path) -> None:
    """Delete a per-entry token cache file; a missing file is fine."""
    path.unlink(missing_ok=True)


async def _extract_co2_saved(system: System) -> float | None:
    """Return lifetime CO2 saved in kg from get_impact_overview, or None on failure."""
    impact = await _safe_afetch("Impact overview", system.get_impact_overview)
    if impact is None:
        return None
    value = getattr(impact, "co2_savings_kg", None)
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


async def _extract_price_guarantee(
    system: System, customer_id: str | None
) -> PriceGuarantee | None:
    """Return DP price-guarantee (ct/kWh → EUR/kWh) or None on any failure.

    Uses the SDK v1.0.1 ``get_price_guarantee`` endpoint which surfaces the DP
    subscription's guarantee directly. Value is normalised to EUR/kWh via the
    reported ``unit`` (``ct`` or ``ct/kWh`` scale by 1/100).
    """
    if customer_id is None:
        return None
    guarantee = await _safe_afetch(
        "Price guarantee", lambda: system.get_price_guarantee(customer_id)
    )
    if guarantee is None:
        return None
    raw_value = getattr(guarantee, "value", None)
    if raw_value is None:
        return None
    unit = (getattr(guarantee, "unit", None) or "").lower()
    version = getattr(guarantee, "version", None)
    try:
        value_eur_per_kwh = float(raw_value) / 100 if "ct" in unit else float(raw_value)
    except (TypeError, ValueError):
        return None
    return PriceGuarantee(value_eur_per_kwh=value_eur_per_kwh, version=version)


async def _extract_subscriptions(
    system: System, customer_id: str | None
) -> list[Subscription] | None:
    """Return the customer's subscription list, or None on fetch failure.

    Guarded by ``customer_id`` — the endpoint is customer-scoped.
    An empty list means the customer legitimately has no contracts and is
    distinct from ``None`` (fetch failed / endpoint unavailable).
    """
    if customer_id is None:
        return None
    result = await _safe_afetch(
        "Subscriptions", lambda: system.get_subscriptions(customer_id)
    )
    if result is None:
        return None
    return list(result.subscriptions)


async def _extract_subscription_eligibility(
    system: System,
) -> list[SubscriptionEligibility] | None:
    """Return 1KOMMA5°Care add-on eligibility list, or None on fetch failure.

    Site-scoped endpoint (SDK v1.1.4+). Each entry has a product type, an
    ``eligible`` flag, and a CRM-provided ``reason`` when gated.
    """
    result = await _safe_afetch(
        "Subscription eligibility", system.get_subscription_eligibility
    )
    if result is None:
        return None
    return list(result.subscriptions)


def _remove_stale_wallbox_devices(
    *,
    device_registry: dr.DeviceRegistry,
    entry_id: str,
    system_id: str,
    wallboxes: list[Wallbox],
) -> None:
    """Delete wallbox sub-devices whose id is no longer reported by the API.

    Covers three drift cases: (a) a physical wallbox was removed from the site,
    (b) the account transitioned from single-wallbox (identifier
    ``(DOMAIN, f"{system_id}_wallbox")``) to multi-wallbox
    (per-wb ``_wallbox_<id>``), (c) the reverse transition. Anything under this
    entry whose identifier starts with ``f"{system_id}_wallbox"`` but does not
    match one of the currently-valid keys is removed from the device registry.
    """
    keep = {
        f"{system_id}_{wallbox_sub_device_key(wb.id, len(wallboxes))}"
        for wb in wallboxes
        if getattr(wb, "id", None)
    }
    stale_prefix = f"{system_id}_wallbox"
    for device in dr.async_entries_for_config_entry(device_registry, entry_id):
        our_ids = [ident for ident in device.identifiers if ident[0] == DOMAIN]
        if not our_ids:
            continue
        suffix = our_ids[0][1]
        if not suffix.startswith(stale_prefix) or suffix in keep:
            continue
        _LOGGER.info("Removing stale wallbox sub-device %s", suffix)
        device_registry.async_remove_device(device.id)


def _setup_wallbox_sub_devices(
    *,
    device_registry: dr.DeviceRegistry,
    entry: OneKomma5ConfigEntry,
    system_id: str,
    parent_device_id: str,
    wallboxes: list[Wallbox],
    system_status_coordinator: OneKomma5SystemStatusCoordinator,
) -> dict[str, str]:
    """Pre-create one HA sub-device per wallbox; returns ``{Wallbox.id: device_id}``.

    Multi-wallbox setups get one sub-device per Wallbox with its own
    manufacturer / model / firmware and ``Wallbox.name`` as label. Single-
    wallbox setups keep the historical ``(DOMAIN, f"{system_id}_wallbox")``
    identifier and the translated ``device.wallbox.name`` label so existing
    area assignments and device_registry entries stay intact. The vehicle
    sub-devices (see ``OneKomma5EVEntity``) via_device onto the matching
    wallbox so HA renders "Vehicle under Wallbox" in the UI.
    """
    ev_charger_assets: list[Any] = []
    if system_status_coordinator.data is not None:
        ev_charger_assets = system_status_coordinator.data.assets_by_type_list.get(
            "EV_CHARGER", []
        )
    wallbox_device_ids: dict[str, str] = {}
    wallbox_count = len(wallboxes)
    for wallbox in wallboxes:
        wb_id = getattr(wallbox, "id", None)
        if not wb_id:
            continue
        # Multi-wallbox: name-match to enrich the sub-device with the
        # matching Asset's manufacturer/model/firmware. Single-wallbox: take
        # the one EV_CHARGER asset (implicit pairing, no name lookup).
        if wallbox_count > 1:
            matching_asset = next(
                (
                    a
                    for a in ev_charger_assets
                    if getattr(a, "name", None) == wallbox.name
                ),
                None,
            )
            explicit_name = wallbox.name
        else:
            matching_asset = ev_charger_assets[0] if ev_charger_assets else None
            explicit_name = None
        key = wallbox_sub_device_key(wb_id, wallbox_count)
        di = asset_device_info(
            system_id,
            key,
            matching_asset,
            parent_device_id,
            explicit_name=explicit_name,
        )
        wallbox_device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id, **device_info_kwargs(di)
        )
        wallbox_device_ids[wb_id] = wallbox_device.id
    return wallbox_device_ids


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Register integration-wide services once on HA startup."""
    async_setup_services(hass)
    return True


@dataclass(frozen=True)
class _SetupSnapshot:
    """Rarely-changing system data fetched once per config-entry setup."""

    system: System
    name: str
    details: SystemDetails | None
    customer_id: str | None
    price_guarantee: PriceGuarantee | None
    co2_saved_kg: float | None
    subscriptions: list[Subscription] | None
    subscription_eligibility: list[SubscriptionEligibility] | None
    sdk_version: str | None
    wallboxes: list[Wallbox]
    device_gateways: list[DeviceGateway]


@dataclass(frozen=True)
class _Coordinators:
    """The eight coordinators of one config entry."""

    live: OneKomma5LiveCoordinator
    price: OneKomma5PriceCoordinator
    optimization: OneKomma5OptimizationCoordinator
    weather: OneKomma5WeatherCoordinator
    system_status: OneKomma5SystemStatusCoordinator
    energy: OneKomma5EnergyCoordinator
    notifications: OneKomma5NotificationsCoordinator
    heartbeat_prices: OneKomma5HeartbeatPricesCoordinator


async def _async_create_client(
    hass: HomeAssistant, entry: OneKomma5ConfigEntry
) -> Client:
    """Build the SDK client from the entry's refresh token or password."""
    from onekommafive.client import Client

    username: str = entry.data[CONF_USERNAME]
    refresh_token: str | None = entry.data.get(CONF_REFRESH_TOKEN)
    session = async_get_clientsession(hass)
    # SDK 1.4.0 routes through the vendor's BFF gateway by default, the
    # route its web app uses. ``ONEKOMMAFIVE_GATEWAY=direct`` reverts to the
    # per-service hosts for triage.
    if refresh_token:
        # Refresh-token entries skip the Auth0 password flow entirely. The
        # vendor put a Cloudflare Turnstile captcha on the login page in
        # 2026-12, so the token comes from a browser login done once with
        # ``onekommafive-login`` (see docs/refresh-token-import.md). The
        # explicit token replaces whatever an older cache file holds, so a
        # reauth with a fresh token cannot fall back to a dead one. The SDK
        # reads and writes the cache off the event loop.
        return Client.from_refresh_token(
            username,
            refresh_token,
            session=session,
            token_cache=_token_cache_path(hass, entry.entry_id),
        )
    # A password entry never reads the token cache; drop a file left over
    # from an earlier refresh-token setup so no stale credential stays.
    await hass.async_add_executor_job(
        _remove_token_cache, _token_cache_path(hass, entry.entry_id)
    )
    return Client(username, entry.data.get(CONF_PASSWORD) or "", session=session)


async def _async_fetch_snapshot(
    hass: HomeAssistant, client: Client, system_id: str
) -> _SetupSnapshot:
    """Fetch the system and its setup-time metadata, mapping SDK errors to HA's."""
    from onekommafive.errors import AuthenticationError, RequestError
    from onekommafive.systems import Systems

    try:
        system = await Systems(client).get_system(system_id)
        info = await system.info()
        name = (
            info.name
            or (f"1KOMMA5° {info.address_city}" if info.address_city else None)
            or f"1KOMMA5° {system.id()[:8]}"
        )
        # SystemDetails is rarely-changing metadata — fetched once at setup
        # and cached. Failure is non-fatal: it only means the diagnostics
        # dump lacks the extra fields and the active-features endpoint
        # is skipped (customer_id is required for that call).
        details = await _safe_afetch("System details", system.get_details)
        customer_id = getattr(details, "customer_id", None) if details else None
        price_guarantee = await _extract_price_guarantee(system, customer_id)
        co2_saved_kg = await _extract_co2_saved(system)
        subscriptions = await _extract_subscriptions(system, customer_id)
        subscription_eligibility = await _extract_subscription_eligibility(system)
        # importlib.metadata reads distribution files — stays in the executor.
        sdk_version = await hass.async_add_executor_job(_read_sdk_version)
        # Wallbox inventory rarely changes; reload picks up hardware
        # additions. Failure is non-fatal (e.g. transient upstream error);
        # empty list means multi-wallbox sub-devices are skipped this run.
        wallboxes = await _safe_afetch("Wallboxes", system.get_wallboxes) or []
        # Heartbeat gateways (SDK v0.4.0+). 1K5-backend installs return
        # an empty list here; GRIDX installs return one gateway per
        # HEMS box. Non-fatal on failure.
        device_gateways = (
            await _safe_afetch("Device gateways", system.get_device_gateways) or []
        )
    except AuthenticationError as err:
        raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err
    except RequestError as err:
        raise ConfigEntryNotReady(f"Cannot connect to 1KOMMA5° API: {err}") from err
    return _SetupSnapshot(
        system=system,
        name=name,
        details=details,
        customer_id=customer_id,
        price_guarantee=price_guarantee,
        co2_saved_kg=co2_saved_kg,
        subscriptions=subscriptions,
        subscription_eligibility=subscription_eligibility,
        sdk_version=sdk_version,
        wallboxes=wallboxes,
        device_gateways=device_gateways,
    )


def _create_coordinators(
    hass: HomeAssistant, entry: OneKomma5ConfigEntry, snapshot: _SetupSnapshot
) -> _Coordinators:
    """Instantiate the coordinators; no network access yet."""
    system = snapshot.system
    return _Coordinators(
        live=OneKomma5LiveCoordinator(
            hass,
            system,
            is_1k5=is_1k5_backend(get_emp_type(snapshot.details)),
            entry_id=entry.entry_id,
        ),
        price=OneKomma5PriceCoordinator(hass, system),
        optimization=OneKomma5OptimizationCoordinator(hass, system),
        weather=OneKomma5WeatherCoordinator(hass, system),
        system_status=OneKomma5SystemStatusCoordinator(
            hass, system, snapshot.customer_id
        ),
        energy=OneKomma5EnergyCoordinator(hass, system),
        notifications=OneKomma5NotificationsCoordinator(hass, system, entry.entry_id),
        heartbeat_prices=OneKomma5HeartbeatPricesCoordinator(hass, system),
    )


async def _async_first_refresh(coordinators: _Coordinators) -> None:
    """Refresh every coordinator once; only the live one can fail setup."""
    await coordinators.live.async_config_entry_first_refresh()

    # Only the live coordinator is critical for setup. The rest are non-critical:
    # async_refresh() logs failures and never raises here, so a rate-limited or
    # temporarily-unavailable first fetch just leaves those entities unavailable
    # until the next scheduled interval — setup proceeds regardless.
    for coordinator in (
        coordinators.price,
        coordinators.optimization,
        coordinators.weather,
        coordinators.system_status,
        coordinators.energy,
        coordinators.notifications,
        coordinators.heartbeat_prices,
    ):
        await coordinator.async_refresh()


async def async_setup_entry(hass: HomeAssistant, entry: OneKomma5ConfigEntry) -> bool:
    """Set up 1KOMMA5° from a config entry."""
    system_id: str = entry.data[CONF_SYSTEM_ID]
    client = await _async_create_client(hass, entry)
    snapshot = await _async_fetch_snapshot(hass, client, system_id)
    coordinators = _create_coordinators(hass, entry, snapshot)
    await _async_first_refresh(coordinators)

    # Pre-create the system parent device so child DeviceInfo entries can link
    # via `via_device_id` (device_registry id string) instead of the deprecated
    # `via_device` (identifier tuple). Deprecation removes the tuple form in
    # HA 2027.8; this migration keeps the log clean now.
    device_registry = dr.async_get(hass)
    parent_device = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        **device_info_kwargs(system_device_info(system_id, snapshot.name)),
    )
    wallbox_device_ids = _setup_wallbox_sub_devices(
        device_registry=device_registry,
        entry=entry,
        system_id=system_id,
        parent_device_id=parent_device.id,
        wallboxes=snapshot.wallboxes,
        system_status_coordinator=coordinators.system_status,
    )
    _remove_stale_wallbox_devices(
        device_registry=device_registry,
        entry_id=entry.entry_id,
        system_id=system_id,
        wallboxes=snapshot.wallboxes,
    )

    entry.runtime_data = OneKomma5Data(
        live_coordinator=coordinators.live,
        price_coordinator=coordinators.price,
        optimization_coordinator=coordinators.optimization,
        weather_coordinator=coordinators.weather,
        system_status_coordinator=coordinators.system_status,
        energy_coordinator=coordinators.energy,
        notifications_coordinator=coordinators.notifications,
        heartbeat_prices_coordinator=coordinators.heartbeat_prices,
        system=snapshot.system,
        system_name=snapshot.name,
        details=snapshot.details,
        customer_id=snapshot.customer_id,
        currency=resolve_currency(
            getattr(snapshot.details, "address_country", None)
            if snapshot.details
            else None
        ),
        price_guarantee=snapshot.price_guarantee,
        co2_saved_kg=snapshot.co2_saved_kg,
        subscriptions=snapshot.subscriptions,
        subscription_eligibility=snapshot.subscription_eligibility,
        system_device_id=parent_device.id,
        emp_type=get_emp_type(snapshot.details),
        sdk_version=snapshot.sdk_version,
        wallboxes=snapshot.wallboxes,
        wallbox_device_ids=wallbox_device_ids,
        device_gateways=snapshot.device_gateways,
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: OneKomma5ConfigEntry
) -> None:
    """Reload the integration on options change so option-driven entities re-init."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: OneKomma5ConfigEntry) -> None:
    """Delete the entry's token cache so no refresh token stays on disk."""
    await hass.async_add_executor_job(
        _remove_token_cache, _token_cache_path(hass, entry.entry_id)
    )


async def async_unload_entry(hass: HomeAssistant, entry: OneKomma5ConfigEntry) -> bool:
    """Unload a 1KOMMA5° config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: OneKomma5ConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Let the user delete sub-devices from the HA devices view.

    Live sub-devices (system parent, inverter / heat pump / meter / wallbox /
    battery / vehicle) get re-created on the next reload, so deleting one by
    accident is safe. Orphaned sub-devices from earlier releases (like the
    empty gateway sub-device from a pre-v0.1.60 build) simply stay gone.
    """
    return True
