"""Sensors for the grid-fee reduction (par. 14a EnWG) and module 3 savings."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from onekommafive.models import (
        Asset,
        HeartbeatPriceWindow,
    )

    from ..coordinator import (
        OneKomma5HeartbeatPricesCoordinator,
        OneKomma5PriceCoordinator,
        OneKomma5SystemStatusCoordinator,
    )

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import EntityCategory

from ..entity import (
    OneKomma5HeartbeatPricesEntity,
    OneKomma5PriceEntity,
    OneKomma5SystemStatusEntity,
    QuarterHourUpdateMixin,
)
from ..helpers import (
    build_grid_fee_forecast,
    get_current_price,
)
from .base import currency_per_kwh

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
    sites (flat annual rebate) and on non-§14a sites, Modul 1 has no per-slot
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
