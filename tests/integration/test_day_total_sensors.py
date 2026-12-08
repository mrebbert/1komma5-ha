"""Vendor day-total sensors read from the price payload (SDK 1.6.0)."""

from __future__ import annotations

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from onekommafive.models import DayCostBreakdown
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.onekommafive.const import (
    CONF_PASSWORD,
    CONF_SYSTEM_ID,
    CONF_USERNAME,
    DOMAIN,
)

_SUPPLY = DayCostBreakdown(
    without_vat=4.442988,
    with_vat=5.287156,
    with_grid_cost=8.055385,
    with_grid_cost_and_vat=9.585908,
    with_grid_fees=6.325867,
    with_levies=7.345282,
)
_FEED_IN = DayCostBreakdown(
    without_vat=1.5, with_vat=1.785, with_grid_cost=None, with_grid_cost_and_vat=None
)


def _prices(supply: DayCostBreakdown | None, feed_in: DayCostBreakdown | None):
    return MagicMock(
        prices_with_grid_costs_and_vat={},
        prices_with_grid_costs={},
        prices_with_vat={},
        enwg14a_grid_fee={},
        enwg14a_grid_fee_with_vat={},
        vat=0.19,
        grid_cost_energy_tax=0.0,
        grid_cost_purchasing=0.0,
        grid_cost_fixed_tariff=0.0,
        grid_cost_dynamic_markup=0.0,
        grid_cost_feed_in_remuneration_adj=0.0,
        average_price_all_in=None,
        lowest_price_all_in=None,
        highest_price_all_in=None,
        day_supply_cost_total=supply,
        day_feed_in_earnings_total=feed_in,
    )


async def _setup(hass: HomeAssistant, system: MagicMock) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="sys-1",
        data={CONF_USERNAME: "u@x.de", CONF_PASSWORD: "pw", CONF_SYSTEM_ID: "sys-1"},
    )
    entry.add_to_hass(hass)
    with (
        patch("onekommafive.systems.Systems") as mock_systems_cls,
        patch("onekommafive.client.Client"),
    ):
        mock_systems_cls.return_value.get_system = AsyncMock(return_value=system)
        mock_systems_cls.return_value.get_systems = AsyncMock(return_value=[system])
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()


def _state(hass: HomeAssistant, key: str):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, f"sys-1_{key}")
    assert entity_id is not None
    return hass.states.get(entity_id)


async def test_supply_total_state_and_breakdown(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """State is gross incl. grid costs; the other variants become attributes."""
    system = mock_system_factory(system_id="sys-1", prices=_prices(_SUPPLY, _FEED_IN))
    await _setup(hass, system)

    state = _state(hass, "electricity_cost_today_vendor")
    assert state.state == "9.59"
    assert state.attributes["device_class"] == SensorDeviceClass.MONETARY
    assert state.attributes["state_class"] == SensorStateClass.TOTAL
    assert state.attributes["unit_of_measurement"] == "EUR"
    assert state.attributes["without_vat"] == 4.44
    assert state.attributes["with_vat"] == 5.29
    assert state.attributes["with_grid_cost"] == 8.06
    assert state.attributes["with_grid_fees"] == 6.33
    assert state.attributes["with_levies"] == 7.35


async def test_feed_in_total_state_and_breakdown(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """Feed-in carries the gross value as state and the net value as attribute."""
    system = mock_system_factory(system_id="sys-1", prices=_prices(_SUPPLY, _FEED_IN))
    await _setup(hass, system)

    state = _state(hass, "feed_in_revenue_today_vendor")
    assert state.state == "1.78"
    assert state.attributes["without_vat"] == 1.5
    assert "with_levies" not in state.attributes


async def test_missing_day_totals_are_unknown(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """An API without ``dayTotals`` leaves both sensors unknown, no attributes."""
    system = mock_system_factory(system_id="sys-1", prices=_prices(None, None))
    await _setup(hass, system)

    for key in ("electricity_cost_today_vendor", "feed_in_revenue_today_vendor"):
        state = _state(hass, key)
        assert state.state == "unknown"
        assert "without_vat" not in state.attributes


async def test_last_reset_follows_payload_day(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """last_reset is the start of the day the payload belongs to, not of today."""
    from custom_components.onekommafive.sensor_entities import (
        OneKomma5DayTotalSensor,
    )

    yesterday = dt_util.now().date() - datetime.timedelta(days=1)
    sensor = OneKomma5DayTotalSensor.__new__(OneKomma5DayTotalSensor)
    sensor.coordinator = MagicMock(data=MagicMock(day=yesterday))
    assert sensor.last_reset == dt_util.start_of_local_day(yesterday)

    sensor.coordinator = MagicMock(data=None)
    assert sensor.last_reset == dt_util.start_of_local_day()
