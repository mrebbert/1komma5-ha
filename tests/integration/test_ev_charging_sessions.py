"""EV charging-session sensors, monthly totals and the sessions service (SDK 1.8)."""

from __future__ import annotations

import datetime
from collections.abc import Awaitable, Callable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from onekommafive.models import (
    ChargingMode,
    CompletedChargingSession,
    LiveEvCharger,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.onekommafive.const import DOMAIN

Setup = Callable[..., Awaitable[MockConfigEntry]]


def _ev(*, supported: bool | None = True, latest_soc: float | None = 77.0) -> MagicMock:
    ev = MagicMock()
    ev.id.return_value = "ev-1"
    ev.manufacturer.return_value = "Tesla"
    ev.model.return_value = "Model 3"
    ev.charging_mode.return_value = ChargingMode.SOLAR_CHARGE
    ev.target_soc.return_value = 80.0
    ev.capacity_wh.return_value = 75000.0
    ev.primary_schedule_departure_soc.return_value = 80.0
    ev.primary_schedule_departure_time.return_value = "06:00"
    if supported is not None:
        ev.ev_charging_sessions_supported.return_value = supported
    ev.latest_soc.return_value = latest_soc
    ev.get_monthly_summaries = AsyncMock(return_value=_history([]))
    return ev


def _session(**overrides: Any) -> MagicMock:
    values: dict[str, Any] = {
        "session_id": "sess-1",
        "ev_id": "ev-1",
        "plug_state": "PLUGGED_IN",
        "charging_state": "CHARGING",
        "power_source": "PV",
        "current_soc": 55.0,
        "power_w": 7400.0,
        "energy_delivered_wh": 12345.0,
        "estimated_reach_at": "2026-12-19T18:30:00+00:00",
    }
    return MagicMock(**{**values, **overrides})


def _summary(month: str, wh: float | None, cost: float | None, cur: str | None):
    return MagicMock(
        month=f"{month}-01T00:00:00Z",
        energy_delivered_wh=wh,
        total_cost=cost,
        cost_currency=cur,
    )


def _history(summaries: list[MagicMock]) -> MagicMock:
    return MagicMock(monthly_summaries=summaries)


def _this_month() -> str:
    return dt_util.now().strftime("%Y-%m")


def _entity(hass: HomeAssistant, suffix: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"sys-1_ev-1_{suffix}"
    )


def _state(hass: HomeAssistant, suffix: str):
    entity_id = _entity(hass, suffix)
    assert entity_id is not None, suffix
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _setup(
    mock_system_factory,
    setup_integration: Setup,
    ev: MagicMock,
    *,
    sessions: list[MagicMock] | None = None,
    detail: MagicMock | None = None,
    **factory: Any,
) -> MagicMock:
    system = mock_system_factory(system_id="sys-1", ev_chargers=[ev], **factory)
    system.get_active_ev_charging_sessions = AsyncMock(return_value=sessions or [])
    if detail is not None:
        system.get_ev_charger_by_id = AsyncMock(return_value=detail)
    await setup_integration(system)
    return system


async def test_running_session_fills_the_live_sensors(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    await _setup(mock_system_factory, setup_integration, _ev(), sessions=[_session()])

    power = _state(hass, "ev_session_power")
    assert power.state == "7.4"
    assert power.attributes["unit_of_measurement"] == "kW"
    assert power.attributes["session_id"] == "sess-1"
    assert _state(hass, "ev_session_energy").state == "12.345"
    assert _state(hass, "ev_session_plug_state").state == "PLUGGED_IN"
    assert _state(hass, "ev_session_charging_state").state == "CHARGING"
    assert _state(hass, "ev_session_power_source").state == "PV"
    assert (
        _state(hass, "ev_session_estimated_reach").state == "2026-12-19T18:30:00+00:00"
    )


async def test_no_running_session_reads_unknown_not_zero(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    await _setup(mock_system_factory, setup_integration, _ev(), sessions=[])

    for suffix in (
        "ev_session_power",
        "ev_session_energy",
        "ev_session_plug_state",
        "ev_session_estimated_reach",
    ):
        assert _state(hass, suffix).state == STATE_UNKNOWN
    assert "session_id" not in _state(hass, "ev_session_power").attributes


async def test_session_of_another_vehicle_is_ignored(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    other = _session(ev_id="ev-other", power_w=1000.0)
    await _setup(mock_system_factory, setup_integration, _ev(), sessions=[other])

    assert _state(hass, "ev_session_power").state == STATE_UNKNOWN


@pytest.mark.parametrize("supported", [False, None])
async def test_unsupported_vehicle_gets_no_session_entities(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup, supported
) -> None:
    """GridX vehicles (False) and look-alike mocks (not a real bool) get none."""
    system = await _setup(
        mock_system_factory, setup_integration, _ev(supported=supported)
    )

    assert _entity(hass, "ev_session_power") is None
    assert _entity(hass, "ev_monthly_energy") is None
    system.get_active_ev_charging_sessions.assert_not_called()


@pytest.mark.parametrize(
    ("gateway", "entities"), [("SMARTCAR:abc", True), ("GRIDX:abc", False)]
)
async def test_missing_flag_falls_back_on_the_gateway_kind(
    hass: HomeAssistant,
    mock_system_factory,
    setup_integration: Setup,
    gateway: str,
    entities: bool,
) -> None:
    """A response without the flag (``None``) decides by gateway id prefix."""
    ev = _ev(supported=None)
    ev.ev_charging_sessions_supported.return_value = None
    ev.gateway_id.return_value = gateway
    await _setup(mock_system_factory, setup_integration, ev, sessions=[_session()])

    assert (_entity(hass, "ev_session_power") is not None) is entities


async def test_flag_false_wins_over_the_gateway(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev(supported=False)
    ev.gateway_id.return_value = "SMARTCAR:abc"
    await _setup(mock_system_factory, setup_integration, ev)

    assert _entity(hass, "ev_session_power") is None


async def test_vehicle_soc_prefers_the_running_session(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    await _setup(mock_system_factory, setup_integration, _ev(), sessions=[_session()])
    assert _state(hass, "ev_vehicle_soc").state == "55.0"


async def test_vehicle_soc_uses_the_last_gateway_value_without_a_session(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    await _setup(mock_system_factory, setup_integration, _ev(latest_soc=77.0))
    assert _state(hass, "ev_vehicle_soc").state == "77.0"


async def test_detail_profile_decides_the_gating_and_the_soc(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """The list entry has no flag and no SoC; the detail profile carries both."""
    listed = _ev(supported=None, latest_soc=None)
    listed.ev_charging_sessions_supported.return_value = None
    listed.gateway_id.return_value = None
    detail = _ev(supported=True, latest_soc=48.0)
    system = await _setup(mock_system_factory, setup_integration, listed, detail=detail)

    system.get_ev_charger_by_id.assert_awaited_once_with("ev-1")
    assert _state(hass, "ev_vehicle_soc").state == "48.0"


async def test_detail_flag_false_beats_the_list_entry(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    listed = _ev(supported=True)
    detail = _ev(supported=False)
    await _setup(mock_system_factory, setup_integration, listed, detail=detail)

    assert _entity(hass, "ev_session_power") is None


async def test_failed_detail_call_falls_back_on_the_list_entry(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = await _setup(mock_system_factory, setup_integration, _ev())
    system.get_ev_charger_by_id = AsyncMock(side_effect=RuntimeError("boom"))
    coordinator = hass.config_entries.async_entries(DOMAIN)[
        0
    ].runtime_data.live_coordinator
    coordinator._ev_details_at = None
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert _state(hass, "ev_vehicle_soc").state == "77.0"


async def test_detail_profiles_refresh_hourly_and_keep_the_last_on_error(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    detail = _ev(latest_soc=40.0)
    system = await _setup(mock_system_factory, setup_integration, _ev(), detail=detail)
    coordinator = hass.config_entries.async_entries(DOMAIN)[
        0
    ].runtime_data.live_coordinator

    await coordinator.async_refresh()
    assert system.get_ev_charger_by_id.await_count == 1  # cached within the hour

    coordinator._ev_details_at -= datetime.timedelta(hours=2)
    system.get_ev_charger_by_id.side_effect = RuntimeError("boom")
    await coordinator.async_refresh()
    assert system.get_ev_charger_by_id.await_count == 2
    assert coordinator.data.ev_details["ev-1"] is detail


async def test_monthly_sensors_read_the_current_month(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev()
    ev.get_monthly_summaries = AsyncMock(
        return_value=_history(
            [
                _summary("2026-01", 999000.0, 1.0, "CHF"),
                _summary(_this_month(), 123400.0, 41.5, "CHF"),
            ]
        )
    )
    await _setup(mock_system_factory, setup_integration, ev)

    energy = _state(hass, "ev_monthly_energy")
    assert energy.state == "123.4"
    assert energy.attributes["unit_of_measurement"] == "kWh"
    assert energy.attributes["last_reset"].startswith(_this_month())
    cost = _state(hass, "ev_monthly_cost")
    assert cost.state == "41.5"
    assert cost.attributes["unit_of_measurement"] == "CHF"


async def test_monthly_cost_is_unknown_without_a_currency(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev()
    ev.get_monthly_summaries = AsyncMock(
        return_value=_history([_summary(_this_month(), 5000.0, 2.0, None)])
    )
    await _setup(mock_system_factory, setup_integration, ev)

    assert _state(hass, "ev_monthly_cost").state == STATE_UNKNOWN
    assert _state(hass, "ev_monthly_energy").state == "5.0"


async def test_monthly_sensors_are_unknown_without_a_current_month(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev()
    ev.get_monthly_summaries = AsyncMock(
        return_value=_history([_summary("2020-01", 1000.0, 1.0, "EUR")])
    )
    await _setup(mock_system_factory, setup_integration, ev)

    assert _state(hass, "ev_monthly_energy").state == STATE_UNKNOWN
    assert _state(hass, "ev_monthly_cost").state == STATE_UNKNOWN


async def test_monthly_summaries_refresh_at_most_hourly_and_survive_errors(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev()
    ev.get_monthly_summaries = AsyncMock(
        return_value=_history([_summary(_this_month(), 1000.0, 1.0, "EUR")])
    )
    await _setup(mock_system_factory, setup_integration, ev)
    coordinator = hass.config_entries.async_entries(DOMAIN)[
        0
    ].runtime_data.live_coordinator

    await coordinator.async_refresh()
    assert ev.get_monthly_summaries.await_count == 1

    # An hour later the fetch fails: the last totals stay.
    coordinator._monthly_summaries_at -= datetime.timedelta(hours=2)
    ev.get_monthly_summaries.side_effect = RuntimeError("boom")
    await coordinator.async_refresh()
    assert ev.get_monthly_summaries.await_count == 2
    assert coordinator.data.monthly_summaries["ev-1"].monthly_summaries
    assert _state(hass, "ev_monthly_energy").state == "1.0"


async def test_failing_session_endpoint_degrades_to_no_session(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = await _setup(
        mock_system_factory, setup_integration, _ev(), sessions=[_session()]
    )
    system.get_active_ev_charging_sessions.side_effect = RuntimeError("boom")
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    await entry.runtime_data.live_coordinator.async_refresh()
    await hass.async_block_till_done()

    assert entry.runtime_data.live_coordinator.last_update_success
    assert _state(hass, "ev_session_power").state == STATE_UNKNOWN


def _wallbox_entity(hass: HomeAssistant) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, "sys-1_wallbox_wb1_vehicle_soc"
    )
    assert entity_id is not None
    return entity_id


def _wallbox_site(
    mock_system_factory, ev: MagicMock, card_soc: float | None
) -> MagicMock:
    wallbox = MagicMock(id="wb1", assigned_ev_id="ev-1")
    wallbox.name = "Garage"
    live = MagicMock(
        pv_power=0.0,
        battery_power=0.0,
        battery_soc=0,
        grid_power=0.0,
        grid_consumption_power=0.0,
        grid_feed_in_power=0.0,
        consumption_power=0.0,
        household_power=0.0,
        ev_chargers_power=0.0,
        heat_pumps_power=0.0,
        acs_power=0.0,
        self_sufficiency=0.0,
        ev_chargers=[LiveEvCharger("wb1", 0.0, card_soc, None)],
        heat_pumps=[],
    )
    return mock_system_factory(
        system_id="sys-1", ev_chargers=[ev], wallboxes=[wallbox], live_overview=live
    )


async def test_wallbox_soc_falls_back_on_the_vehicle_gateway(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """Card ``currentSoc`` is null (Enphase + Tesla): use the vehicle's own SoC."""
    system = _wallbox_site(mock_system_factory, _ev(latest_soc=64.24), None)
    system.get_active_ev_charging_sessions = AsyncMock(return_value=[])
    await setup_integration(system)

    assert hass.states.get(_wallbox_entity(hass)).state == "64.2"


async def test_wallbox_soc_uses_the_running_session_before_the_last_reading(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = _wallbox_site(mock_system_factory, _ev(latest_soc=64.0), None)
    system.get_active_ev_charging_sessions = AsyncMock(
        return_value=[_session(current_soc=71.0)]
    )
    await setup_integration(system)

    assert hass.states.get(_wallbox_entity(hass)).state == "71.0"


async def test_wallbox_soc_reads_the_detail_profile(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = _wallbox_site(mock_system_factory, _ev(latest_soc=None), None)
    system.get_active_ev_charging_sessions = AsyncMock(return_value=[])
    system.get_ev_charger_by_id = AsyncMock(return_value=_ev(latest_soc=52.3))
    await setup_integration(system)

    assert hass.states.get(_wallbox_entity(hass)).state == "52.3"


async def test_wallbox_soc_prefers_the_card(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = _wallbox_site(mock_system_factory, _ev(latest_soc=64.0), 0.5)
    system.get_active_ev_charging_sessions = AsyncMock(return_value=[])
    await setup_integration(system)

    assert hass.states.get(_wallbox_entity(hass)).state == "50.0"


async def test_wallbox_soc_stays_unknown_without_any_source(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    system = _wallbox_site(mock_system_factory, _ev(latest_soc=None), None)
    system.get_active_ev_charging_sessions = AsyncMock(return_value=[])
    await setup_integration(system)

    assert hass.states.get(_wallbox_entity(hass)).state == STATE_UNKNOWN


def _month(sessions: list[CompletedChargingSession]) -> MagicMock:
    return MagicMock(
        ev_id="ev-1",
        ev_display_name="My Car",
        month="2026-12-01T00:00:00Z",
        total_energy_delivered_wh=30000.0,
        total_cost=9.5,
        cost_currency="SEK",
        sessions=sessions,
    )


def _completed(**overrides: Any) -> CompletedChargingSession:
    values: dict[str, Any] = {
        "session_id": "s1",
        "status": "COMPLETED",
        "started_at": "2026-12-03T08:00:00Z",
        "ended_at": "2026-12-03T10:00:00Z",
        "charger_id": None,
        "charger_display_name": None,
        "energy_delivered_wh": 15000.0,
        "total_cost": 4.75,
        "cost_currency": "SEK",
        "energy_from_pv_wh": 9000.0,
        "energy_from_grid_wh": 6000.0,
        "energy_from_battery_wh": 0.0,
        "average_grid_price_per_kwh": 1.2,
        "average_price_per_kwh": 0.9,
        "start_soc": 20.0,
        "start_soc_source": None,
        "end_soc": 40.0,
        "end_soc_source": None,
        "delta_soc": 20.0,
        "delta_soc_source": None,
        "assigned_ev_onboarding_type": None,
        "rated_capacity_wh": None,
        "data_quality_issues": ["pv_direct_out_of_range"],
        "raw": {"secret": "x"},
    }
    return CompletedChargingSession(**{**values, **overrides})


async def test_service_returns_the_months_sessions(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    ev = _ev()
    ev.get_charging_sessions_for_month = AsyncMock(return_value=_month([_completed()]))
    await _setup(mock_system_factory, setup_integration, ev)

    response = await hass.services.async_call(
        DOMAIN,
        "get_charging_sessions_for_month",
        {"ev_id": "ev-1", "month": "2026-12"},
        blocking=True,
        return_response=True,
    )

    ev.get_charging_sessions_for_month.assert_awaited_once_with("2026-12")
    assert response["total_cost"] == 9.5
    assert response["cost_currency"] == "SEK"
    [session] = response["sessions"]
    assert session["energy_from_pv_wh"] == 9000.0
    assert session["data_quality_issues"] == ["pv_direct_out_of_range"]
    assert "raw" not in session


async def test_service_rejects_unknown_vehicle_and_bad_month(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    await _setup(mock_system_factory, setup_integration, _ev())

    with pytest.raises(HomeAssistantError) as unknown:
        await hass.services.async_call(
            DOMAIN,
            "get_charging_sessions_for_month",
            {"ev_id": "nope", "month": "2026-12"},
            blocking=True,
            return_response=True,
        )
    assert unknown.value.translation_key == "vehicle_not_found"

    with pytest.raises(Exception, match="month"):
        await hass.services.async_call(
            DOMAIN,
            "get_charging_sessions_for_month",
            {"ev_id": "ev-1", "month": "2026-13"},
            blocking=True,
            return_response=True,
        )


def _plug_entity(hass: HomeAssistant, wallbox_id: str = "wb1") -> str | None:
    return er.async_get(hass).async_get_entity_id(
        "binary_sensor", DOMAIN, f"sys-1_wallbox_{wallbox_id}_plugged_in"
    )


@pytest.mark.parametrize(
    ("raw", "state"),
    [("PLUGGED_IN", "on"), ("UNPLUGGED", "off"), ("SOMETHING_NEW", "off")],
)
async def test_plugged_in_sensor_reads_the_wallbox_state(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup, raw, state
) -> None:
    wallbox = MagicMock(id="wb1", assigned_ev_id=None, plugged_in_state=raw)
    wallbox.name = "Garage"
    system = mock_system_factory(system_id="sys-1", wallboxes=[wallbox])
    await setup_integration(system)

    entity_id = _plug_entity(hass)
    assert entity_id is not None
    assert entity_id.endswith("_wallbox_plugged_in")
    current = hass.states.get(entity_id)
    assert current.state == state
    assert current.attributes["device_class"] == "plug"
    assert current.attributes["plugged_in_state"] == raw


async def test_wallbox_without_a_cable_state_gets_no_plugged_in_sensor(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    wallbox = MagicMock(id="wb1", assigned_ev_id=None, plugged_in_state=None)
    wallbox.name = "Garage"
    system = mock_system_factory(system_id="sys-1", wallboxes=[wallbox])
    await setup_integration(system)

    assert _plug_entity(hass) is None


async def test_plugged_in_sensor_appears_when_the_wallbox_starts_reporting(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    wallbox = MagicMock(id="wb1", assigned_ev_id=None, plugged_in_state=None)
    wallbox.name = "Garage"
    system = mock_system_factory(system_id="sys-1", wallboxes=[wallbox])
    entry = await setup_integration(system)
    assert _plug_entity(hass) is None

    wallbox.plugged_in_state = "PLUGGED_IN"
    await entry.runtime_data.live_coordinator.async_refresh()
    await hass.async_block_till_done()

    entity_id = _plug_entity(hass)
    assert entity_id is not None
    assert hass.states.get(entity_id).state == "on"


async def test_registered_plugged_in_sensor_survives_a_missing_state(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """A sensor that existed before keeps living when the state drops out."""
    er.async_get(hass).async_get_or_create(
        "binary_sensor", DOMAIN, "sys-1_wallbox_wb1_plugged_in"
    )
    wallbox = MagicMock(id="wb1", assigned_ev_id=None, plugged_in_state=None)
    wallbox.name = "Garage"
    system = mock_system_factory(system_id="sys-1", wallboxes=[wallbox])
    await setup_integration(system)

    entity_id = _plug_entity(hass)
    assert entity_id is not None
    assert hass.states.get(entity_id).state == STATE_UNKNOWN


async def test_plugged_in_sensor_per_wallbox_uses_the_wallbox_name(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    boxes = []
    for id_, name, raw in (
        ("wb1", "Garage", "PLUGGED_IN"),
        ("wb2", "Carport", "UNPLUGGED"),
    ):
        box = MagicMock(id=id_, assigned_ev_id=None, plugged_in_state=raw)
        box.name = name
        boxes.append(box)
    system = mock_system_factory(system_id="sys-1", wallboxes=boxes)
    await setup_integration(system)

    garage = _plug_entity(hass, "wb1")
    carport = _plug_entity(hass, "wb2")
    assert garage is not None and garage.endswith("_garage_plugged_in")
    assert carport is not None and carport.endswith("_carport_plugged_in")
    assert hass.states.get(garage).state == "on"
    assert hass.states.get(carport).state == "off"


async def test_only_the_wallbox_with_a_cable_state_gets_a_sensor(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    boxes = []
    for id_, name, raw in (("wb1", "Garage", "PLUGGED_IN"), ("wb2", "Carport", None)):
        box = MagicMock(id=id_, assigned_ev_id=None, plugged_in_state=raw)
        box.name = name
        boxes.append(box)
    system = mock_system_factory(system_id="sys-1", wallboxes=boxes)
    await setup_integration(system)

    garage = _plug_entity(hass, "wb1")
    assert garage is not None and garage.endswith("_garage_plugged_in")
    assert _plug_entity(hass, "wb2") is None
