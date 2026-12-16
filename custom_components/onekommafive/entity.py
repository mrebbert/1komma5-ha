"""Base entity for the 1KOMMA5° integration."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, cast

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
)
from homeassistant.util import slugify

from .const import DOMAIN
from .coordinator import (
    OneKomma5EnergyCoordinator,
    OneKomma5HeartbeatPricesCoordinator,
    OneKomma5LiveCoordinator,
    OneKomma5OptimizationCoordinator,
    OneKomma5PriceCoordinator,
    OneKomma5SystemStatusCoordinator,
    OneKomma5WeatherCoordinator,
)
from .helpers import get_current_price

if TYPE_CHECKING:
    from onekommafive.ev_charger import EVCharger
    from onekommafive.models import Wallbox

    from . import OneKomma5Data

# HA ≥ 2026.7 deprecates DeviceInfo.via_device (tuple) in favour of
# via_device_id (device_registry id string). Prefer the new form when
# available; fall back cleanly on older HA installs.
_HAS_VIA_DEVICE_ID = "via_device_id" in DeviceInfo.__annotations__


def _via_kwargs(
    system_id: str,
    parent_device_id: str | None,
    *,
    parent_identifier: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """Return the via_device* keyword for the installed HA version.

    ``parent_identifier`` is the ``(DOMAIN, identifier-suffix)`` tuple of
    the parent sub-device. When HA lacks ``via_device_id`` (< 2026.7), it's
    used as ``via_device``; when HA supports ``via_device_id``, it's a
    fallback for the same reason. Without it the parent falls back to the
    system device, correct for asset sub-devices but wrong for vehicle
    sub-devices parented under a paired wallbox.

    Returned as constructor keywords: HA 2026.12 turned DeviceInfo into a
    dataclass and deprecates item assignment (removal in 2027.12), while HA
    before that still ships the TypedDict. Building DeviceInfo in one call
    works on both.
    """
    if _HAS_VIA_DEVICE_ID and parent_device_id is not None:
        return {"via_device_id": parent_device_id}
    if parent_identifier is not None:
        return {"via_device": parent_identifier}
    return {"via_device": (DOMAIN, system_id)}


def _device_info(**fields: Any) -> DeviceInfo:
    """Build DeviceInfo from keywords chosen at runtime (label, via_device*).

    The keys differ by HA version, which the TypedDict signature cannot
    express statically; the runtime constructor accepts them on both.
    """
    return cast(DeviceInfo, cast(Any, DeviceInfo)(**fields))


def device_info_kwargs(di: DeviceInfo) -> dict[str, Any]:
    """Return the set fields of ``di`` as keywords for ``async_get_or_create``.

    HA 2026.12+ DeviceInfo is a dataclass with ``as_dict()``; unpacking it
    with ``**`` is deprecated. Older HA ships a TypedDict, a plain dict.
    """
    as_dict = getattr(di, "as_dict", None)
    if callable(as_dict):
        return cast(dict[str, Any], as_dict())
    return dict(di)


def system_device_info(system_id: str, system_name: str) -> DeviceInfo:
    """Build the canonical DeviceInfo for a 1KOMMA5° system."""
    return DeviceInfo(
        identifiers={(DOMAIN, system_id)},
        name=system_name,
        manufacturer="1KOMMA5°",
        model="Heartbeat",
        configuration_url="https://app.1komma5grad.com",
    )


# Map from sub-device key (used in DeviceInfo identifier suffix and
# translation_key) to the SDK ``Asset.type`` strings that resolve to it.
# Some manufacturers (FoxESS) expose the inverter as two assets (BATTERY +
# PV_SYSTEM) instead of a single HYBRID; both variants map to the same
# `inverter` sub-device from an HA UX perspective. First-match wins in
# `_resolve_asset` so a HYBRID beats a PV_SYSTEM for the same install.
ASSET_TYPES_BY_DEVICE_KEY: dict[str, tuple[str, ...]] = {
    "inverter": ("HYBRID", "PV_SYSTEM"),
    "heat_pump": ("HEAT_PUMP",),
    "meter": ("METER",),
    "wallbox": ("EV_CHARGER",),
    "battery": ("BATTERY",),
}


def get_emp_type(details: Any) -> str | None:
    """Read ``SystemDetails.emp_type`` defensively (setup may skip the fetch)."""
    return getattr(details, "emp_type", None) if details else None


def is_1k5_backend(emp_type: str | None) -> bool:
    """True if this install runs on the 1k5-native (Heartbeat) backend.

    Whitespace-tolerant and case-insensitive so a future ``"1k5"`` or
    padded value still routes correctly.
    """
    return (emp_type or "").strip().upper() == "1K5"


def resolve_assets_by_type(data: Any) -> dict[str, Any]:
    """Return the ``assets_by_type`` map from the system-status coordinator.

    Empty dict when the coordinator's first refresh is still pending
    (rate-limit resilience). Downstream callers get a stable default so
    they don't need their own None guard.
    """
    status_data = getattr(data, "system_status_coordinator", None)
    status_data = status_data.data if status_data is not None else None
    return getattr(status_data, "assets_by_type", None) or {}


# Base fields that are always safe to surface from an Asset. Never includes
# `id`, `name`, `serial_number`, or `network_address` (PII / secrets).
_ASSET_SAFE_FIELDS: tuple[str, ...] = (
    "manufacturer",
    "model",
    "firmware",
    "connection_status",
)


def asset_redacted_dict(
    asset: Any, *, extra_keys: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Return a PII-safe dict view of ``asset`` for diagnostics / attributes.

    Always exposes ``manufacturer``, ``model``, ``firmware`` and
    ``connection_status``. Callers add non-secret extras like ``type`` or
    ``heat_pump_meter_type`` via ``extra_keys``. Secret / stable-id fields
    (``id``, ``name``, ``serial_number``, ``network_address``) are never
    included.
    """
    keys = (*_ASSET_SAFE_FIELDS, *extra_keys)
    return {k: getattr(asset, k, None) for k in keys}


def resolve_asset(assets_by_type: dict[str, Any], device_key: str | None) -> Any | None:
    """Return the first matching asset for ``device_key`` or ``None``.

    Iterates the tuple of candidate asset types (e.g. HYBRID, PV_SYSTEM
    for the inverter sub-device) — first match wins.
    """
    if device_key is None:
        return None
    for asset_type in ASSET_TYPES_BY_DEVICE_KEY.get(device_key, ()):
        if (asset := assets_by_type.get(asset_type)) is not None:
            return asset
    return None


def asset_device_info(
    system_id: str,
    device_key: str,
    asset: Any | None,
    parent_device_id: str | None = None,
    *,
    explicit_name: str | None = None,
) -> DeviceInfo:
    """Build a DeviceInfo for an asset sub-device.

    ``device_key`` is the stable identifier suffix
    (``inverter`` / ``heat_pump`` / ``meter`` / ``wallbox`` /
    ``wallbox_<Wallbox.id>``). For the canonical single-instance keys the
    translated label comes from ``device.<device_key>.name`` in
    ``strings.json`` and ``explicit_name`` stays ``None``. For instance-
    specific keys (multi-wallbox setups) pass ``explicit_name`` — the
    ``Wallbox.name`` from the cloud — because no translation exists.

    ``asset`` is the matching :class:`onekommafive.models.sites.Asset` from
    the SystemStatusCoordinator's ``assets_by_type`` map. When the asset is
    ``None`` (asset not yet fetched / not present), manufacturer / model /
    firmware fall back to ``None`` so HA shows only the translated label.

    ``parent_device_id`` is the device_registry id of the system parent
    device (captured at setup time on ``OneKomma5Data.system_device_id``);
    used to set ``via_device_id`` instead of the deprecated ``via_device``
    identifier tuple.

    PII contract: only ``manufacturer``, ``model`` and ``firmware`` from the
    asset payload are exposed — never ``id``, ``serial_number``,
    ``network_address`` or asset ``name``.
    """
    label: dict[str, Any] = (
        {"name": explicit_name}
        if explicit_name is not None
        else {"translation_key": device_key}
    )
    return _device_info(
        identifiers={(DOMAIN, f"{system_id}_{device_key}")},
        manufacturer=getattr(asset, "manufacturer", None) if asset else None,
        model=getattr(asset, "model", None) if asset else None,
        sw_version=getattr(asset, "firmware", None) if asset else None,
        **label,
        **_via_kwargs(system_id, parent_device_id),
    )


def wallbox_sub_device_key(wallbox_id: str | None, wallbox_count: int) -> str:
    """Return the sub-device identifier suffix for a wallbox.

    Compat-frontier: single-wallbox setups (the historical case) keep the
    static ``wallbox`` key so existing ``(DOMAIN, f"{system_id}_wallbox")``
    device_registry entries, area assignments and downstream references stay
    intact. Multi-wallbox setups get one instance-scoped key per hardware.
    ``wallbox_id`` may be ``None`` (fallback), in which case the caller
    treats it as the single-wallbox slot.
    """
    if wallbox_count <= 1 or wallbox_id is None:
        return "wallbox"
    return f"wallbox_{wallbox_id}"


def wallbox_identifier(
    system_id: str, wallbox_id: str | None, wallbox_count: int
) -> tuple[str, str]:
    """Return the wallbox sub-device's ``(DOMAIN, identifier)`` tuple.

    Single source of truth for the identifier that ``_setup_wallbox_sub_devices``
    registers and that per-wallbox entities re-declare. Uses
    :func:`wallbox_sub_device_key` under the hood so the single-wallbox
    compat frontier lives in one place.
    """
    return (DOMAIN, f"{system_id}_{wallbox_sub_device_key(wallbox_id, wallbox_count)}")


def attach_to_wallbox_sub_device(
    system_id: str, wallbox_id: str | None, wallbox_count: int
) -> DeviceInfo:
    """Return DeviceInfo that re-attaches an entity to an existing wallbox sub-device.

    The wallbox sub-device is already registered by
    ``_setup_wallbox_sub_devices`` with its own name / manufacturer / model /
    firmware and correct ``via_device_id``; a per-wallbox entity only needs
    to declare the identifier so HA attaches it to that existing device. Do
    not add ``via_device`` here — that would raise
    ``HomeAssistantError: A device can not be its own via device``.
    """
    return DeviceInfo(
        identifiers={wallbox_identifier(system_id, wallbox_id, wallbox_count)}
    )


def ev_wallbox_parent(
    ev: EVCharger, data: OneKomma5Data
) -> tuple[str | None, tuple[str, str] | None]:
    """Return the paired wallbox sub-device's ``(device_id, identifier)``.

    Vehicle entities pass both to :class:`OneKomma5EVEntity` so the
    via_device works on modern HA (via_device_id) and on HA versions
    without that TypedDict key (via_device fallback). ``(None, None)`` is
    returned for unpaired vehicles, missing wallbox inventory, or when
    the wallbox has no id — every EV-platform setup falls back cleanly
    to the system parent in that case.
    """
    wallboxes = getattr(data, "wallboxes", None) or []
    wallbox_device_ids = getattr(data, "wallbox_device_ids", None) or {}
    wallbox = resolve_wallbox_for_ev(ev, wallboxes)
    if wallbox is None:
        return (None, None)
    wallbox_id = getattr(wallbox, "id", None)
    if not wallbox_id:
        return (None, None)
    device_id = wallbox_device_ids.get(wallbox_id)
    system = getattr(data, "system", None)
    system_id = system.id() if system is not None else None
    if system_id is None:
        return (device_id, None)
    return (device_id, wallbox_identifier(system_id, wallbox_id, len(wallboxes)))


def resolve_wallbox_for_ev(ev: EVCharger, wallboxes: list[Wallbox]) -> Wallbox | None:
    """Match an :class:`EVCharger` (vehicle profile) to its physical wallbox.

    Uses the cloud-side pairing ``EVCharger.assigned_charger_id ==
    Wallbox.id``. Returns ``None`` when the vehicle is unpaired or the
    wallbox inventory hasn't been fetched yet.
    """
    charger_id = getattr(ev, "assigned_charger_id", None)
    if not charger_id:
        return None
    for wallbox in wallboxes:
        if getattr(wallbox, "id", None) == charger_id:
            return wallbox
    return None


class SystemEntityBase[C: DataUpdateCoordinator[Any]](CoordinatorEntity[C]):
    """Generic base for all entities tied to a 1KOMMA5° system device.

    The five typed `OneKomma5*Entity` aliases below just bind the coordinator
    type parameter — same idiom as `OneKomma5BaseCoordinator[T]`.

    Entities sit on the system parent device by default. To re-parent an
    entity to an asset sub-device (inverter / heat_pump / meter / wallbox),
    pass ``device_key=`` to ``__init__`` (or set ``_device_key`` as a
    class-var) and pass the matching ``asset=`` resolved against the
    SystemStatusCoordinator's ``assets_by_type`` map.
    """

    _attr_has_entity_name = True
    _device_key: str | None = None  # subclasses may override

    def __init__(
        self,
        coordinator: C,
        system_id: str,
        system_name: str,
        unique_id_suffix: str,
        *,
        device_key: str | None = None,
        asset: Any | None = None,
        parent_device_id: str | None = None,
        object_id_suffix: str | None = None,
    ) -> None:
        """Initialize the entity.

        ``object_id_suffix`` replaces ``unique_id_suffix`` in the entity_id
        when the unique_id carries an API id that reads badly there.
        """
        super().__init__(coordinator)
        self._system_id = system_id
        self._attr_unique_id = f"{system_id}_{unique_id_suffix}"
        self._stable_object_id = (
            f"{slugify(system_name)}_{object_id_suffix or unique_id_suffix}"
        )
        key = device_key if device_key is not None else self._device_key
        if key is not None and asset is not None:
            self._attr_device_info = asset_device_info(
                system_id, key, asset, parent_device_id
            )
        else:
            self._attr_device_info = system_device_info(system_id, system_name)
            # Asked for a sub-device but the hardware isn't reported by the
            # cloud → hide by default so the device list stays clean.
            if key is not None:
                self._attr_entity_registry_enabled_default = False


class OneKomma5Entity(SystemEntityBase[OneKomma5LiveCoordinator]):
    """Base entity for live-data entities."""


class OneKomma5PriceEntity(SystemEntityBase[OneKomma5PriceCoordinator]):
    """Base entity for price-data entities."""

    def _dynamic_current_price(self) -> float | None:
        """Look up the current price using the dynamic helper if available."""
        if self.coordinator.data is None:
            return None
        if self.coordinator.data.all_in_prices:
            return get_current_price(self.coordinator.data.all_in_prices)
        return self.coordinator.data.current_price


class OneKomma5OptimizationEntity(SystemEntityBase[OneKomma5OptimizationCoordinator]):
    """Base entity for optimization-data entities."""


class OneKomma5SystemStatusEntity(SystemEntityBase[OneKomma5SystemStatusCoordinator]):
    """Base entity for system-status entities (connectivity, active features)."""


class OneKomma5WeatherEntity(SystemEntityBase[OneKomma5WeatherCoordinator]):
    """Base entity for sensors backed by the weather coordinator."""


class OneKomma5EnergyEntity(SystemEntityBase[OneKomma5EnergyCoordinator]):
    """Base entity for sensors backed by the energy (today) coordinator."""


class OneKomma5HeartbeatPricesEntity(
    SystemEntityBase[OneKomma5HeartbeatPricesCoordinator]
):
    """Base entity for sensors backed by the heartbeat-prices coordinator."""


class OneKomma5EVEntity(CoordinatorEntity[OneKomma5LiveCoordinator]):
    """Base entity for EV (vehicle) entities.

    The vehicle is a sub-device under the system parent, named consistently
    with the asset sub-devices: a translated label ("Elektrofahrzeug" /
    "Vehicle") plus the real manufacturer and model from the EV profile.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: OneKomma5LiveCoordinator,
        system_id: str,
        system_name: str,
        ev: EVCharger,
        unique_id_suffix: str,
        data: OneKomma5Data,
    ) -> None:
        """Initialize the entity.

        ``data`` is ``entry.runtime_data``; the base resolves the vehicle's
        paired wallbox sub-device from it via :func:`ev_wallbox_parent` so
        each platform setup does not need to compute the pairing itself.
        Unpaired vehicles or missing wallbox inventory fall back to the
        system parent.
        """
        super().__init__(coordinator)
        self._system_id = system_id
        self._ev_id = ev.id()
        self._attr_unique_id = f"{system_id}_{self._ev_id}_{unique_id_suffix}"
        # ev_id in the object_id so multi-vehicle installs don't collide.
        self._stable_object_id = (
            f"{slugify(system_name)}_{slugify(self._ev_id)}_{unique_id_suffix}"
        )
        wallbox_device_id, wallbox_parent_identifier = ev_wallbox_parent(ev, data)
        via_device_id = (
            wallbox_device_id
            if wallbox_device_id is not None
            else data.system_device_id
        )
        self._attr_device_info = _device_info(
            identifiers={(DOMAIN, f"{system_id}_{self._ev_id}")},
            translation_key="vehicle",
            manufacturer=ev.manufacturer(),
            model=ev.model(),
            **_via_kwargs(
                system_id,
                via_device_id,
                parent_identifier=wallbox_parent_identifier,
            ),
        )

    def _get_ev(self) -> EVCharger | None:
        """Return the current EV charger object from coordinator data."""
        if self.coordinator.data is None:
            return None
        for ev in self.coordinator.data.ev_chargers:
            if ev.id() == self._ev_id:
                return ev
        return None


def apply_stable_entity_ids(entities: Any, platform: str) -> None:
    """Force each entity's ``entity_id`` to ``<platform>.<stable_object_id>``.

    Called from every platform's ``async_setup_entry`` just before
    ``async_add_entities`` so fresh-install entity_ids stay
    ``<platform>.<system_slug>_<code_suffix>`` regardless of HA language or
    sub-device parenting (see issue #8). Existing entries are preserved —
    HA's entity_registry looks up by ``unique_id`` first, and the object_id
    passed at add-time is only a hint used for fresh registrations.
    """
    for entity in entities:
        entity.entity_id = f"{platform}.{entity._stable_object_id}"


if TYPE_CHECKING:
    from homeassistant.helpers.entity import Entity

    _MixinBase = Entity
else:
    _MixinBase = object


class QuarterHourUpdateMixin(_MixinBase):
    """Mixin: subscribe an entity to quarter-hour boundary state updates.

    Use ``self._async_register_quarter_hour_update()`` from
    ``async_added_to_hass`` after the parent ``super().async_added_to_hass()``
    call. The entity's ``async_write_ha_state`` is invoked at :00/:15/:30/:45.

    Useful for entities whose state depends on the active 15-minute price
    slot but whose data coordinator updates less frequently.

    Typing note: the mixin only exists on classes that also inherit from HA's
    ``Entity`` (via ``CoordinatorEntity``). Declaring ``Entity`` as the mixin
    base under ``TYPE_CHECKING`` gives mypy the ``hass`` / ``async_on_remove``
    / ``async_write_ha_state`` bindings without changing runtime MRO.
    """

    def _async_register_quarter_hour_update(self) -> None:
        self.async_on_remove(
            async_track_time_change(
                self.hass,
                self._quarter_hour_update,
                minute=[0, 15, 30, 45],
                second=[0],
            )
        )

    @callback
    def _quarter_hour_update(self, _now: datetime) -> None:
        """Re-evaluate state at quarter-hour boundaries."""
        self.async_write_ha_state()
