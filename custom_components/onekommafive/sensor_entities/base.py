"""Shared helpers and base classes for the sensor entities."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    pass

from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

if TYPE_CHECKING:
    from homeassistant.helpers.update_coordinator import (
        CoordinatorEntity as _CoordEntBase,
    )

    _DescriptionSensorBase = _CoordEntBase[DataUpdateCoordinator[Any]]
else:
    _DescriptionSensorBase = object


def currency_per_kwh(currency: str) -> str:
    """Build the native_unit_of_measurement string for per-kWh prices."""
    return f"{currency}/kWh"


class DescriptionValueSensor(_DescriptionSensorBase):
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
