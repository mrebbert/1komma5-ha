"""Per-device live power for multi-wallbox / multi-heat-pump sites (SDK 1.6.0)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from unittest.mock import MagicMock

from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from onekommafive.models import LiveEvCharger, LiveHeatPump
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.onekommafive.const import DOMAIN

Setup = Callable[..., Awaitable[MockConfigEntry]]


def _live(
    *, ev_chargers: list[LiveEvCharger], heat_pumps: list[LiveHeatPump]
) -> MagicMock:
    return MagicMock(
        pv_power=0.0,
        battery_power=0.0,
        battery_soc=0,
        grid_power=0.0,
        grid_consumption_power=0.0,
        grid_feed_in_power=0.0,
        consumption_power=0.0,
        household_power=0.0,
        ev_chargers_power=sum(c.power or 0.0 for c in ev_chargers),
        heat_pumps_power=sum(h.power or 0.0 for h in heat_pumps),
        acs_power=0.0,
        self_sufficiency=0.0,
        ev_chargers=ev_chargers,
        heat_pumps=heat_pumps,
    )


def _wallbox(id_: str, name: str) -> MagicMock:
    wallbox = MagicMock(id=id_, assigned_ev_id=None)
    wallbox.name = name
    return wallbox


def _asset(asset_type: str, *, id_: str, name: str | None = None) -> MagicMock:
    asset = MagicMock(
        id=id_,
        type=asset_type,
        connection_status="CONNECTED",
        manufacturer=None,
        model=None,
        firmware=None,
        serial_number=None,
        network_address=None,
        heat_pump_meter_type=None,
    )
    asset.name = name
    return asset


def _entity_id(hass: HomeAssistant, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id)


async def test_two_wallboxes_get_one_power_sensor_each(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """Each wallbox reads its own card and sits on its own sub-device."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage"), _wallbox("wb2", "Carport")],
        live_overview=_live(
            ev_chargers=[
                LiveEvCharger("wb1", 10666.8, None, None),
                LiveEvCharger("wb2", 0.0, None, None),
            ],
            heat_pumps=[],
        ),
    )
    await setup_integration(system)

    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    for wb_id, expected in (("wb1", "10666.8"), ("wb2", "0.0")):
        entity_id = _entity_id(hass, f"system-uuid-1_wallbox_{wb_id}_power")
        assert entity_id is not None
        state = hass.states.get(entity_id)
        assert state is not None
        assert state.state == expected
        assert state.attributes["unit_of_measurement"] == "W"
        assert state.attributes["device_class"] == "power"
        entry = entity_registry.async_get(entity_id)
        assert entry is not None and entry.device_id is not None
        device = device_registry.async_get(entry.device_id)
        assert device is not None
        assert (DOMAIN, f"system-uuid-1_wallbox_{wb_id}") in device.identifiers


async def test_single_devices_get_no_per_device_sensor(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """One wallbox and one heat pump: the aggregate sensors cover them."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage")],
        assets=[_asset("EV_CHARGER", id_="wb1"), _asset("HEAT_PUMP", id_="hp1")],
        live_overview=_live(
            ev_chargers=[LiveEvCharger("wb1", 7000.0, None, None)],
            heat_pumps=[LiveHeatPump("hp1", 3100.0)],
        ),
    )
    await setup_integration(system)

    assert _entity_id(hass, "system-uuid-1_wallbox_wb1_power") is None
    assert _entity_id(hass, "system-uuid-1_heat_pump_hp1_power") is None


async def test_two_heat_pumps_get_named_power_sensors(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """Heat pumps match by Asset.id; a missing card reads as unknown."""
    system = mock_system_factory(
        assets=[
            _asset("HEAT_PUMP", id_="hp1", name="Haus"),
            _asset("HEAT_PUMP", id_="hp2"),
        ],
        live_overview=_live(ev_chargers=[], heat_pumps=[LiveHeatPump("hp1", 3100.0)]),
    )
    await setup_integration(system)

    first = _entity_id(hass, "system-uuid-1_heat_pump_hp1_power")
    second = _entity_id(hass, "system-uuid-1_heat_pump_hp2_power")
    assert first is not None and second is not None

    first_state = hass.states.get(first)
    assert first_state is not None
    assert first_state.state == "3100.0"
    assert "Haus" in first_state.attributes["friendly_name"]

    second_state = hass.states.get(second)
    assert second_state is not None
    assert second_state.state == STATE_UNKNOWN
    # No asset name: the placeholder falls back to the 1-based position.
    assert "2" in second_state.attributes["friendly_name"]


async def test_vehicle_soc_reads_percent_per_wallbox(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """The decimal currentSoc shows as percent; a missing value reads unknown."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage"), _wallbox("wb2", "Carport")],
        live_overview=_live(
            ev_chargers=[
                LiveEvCharger("wb1", 7000.0, 0.634, None),
                LiveEvCharger("wb2", 0.0, None, None),
            ],
            heat_pumps=[],
        ),
    )
    await setup_integration(system)

    first = _entity_id(hass, "system-uuid-1_wallbox_wb1_vehicle_soc")
    second = _entity_id(hass, "system-uuid-1_wallbox_wb2_vehicle_soc")
    assert first is not None and second is not None
    first_state = hass.states.get(first)
    assert first_state is not None
    assert first_state.state == "63.4"
    assert first_state.attributes["unit_of_measurement"] == "%"
    assert first_state.attributes["device_class"] == "battery"
    second_state = hass.states.get(second)
    assert second_state is not None
    assert second_state.state == STATE_UNKNOWN


async def test_vehicle_soc_exists_on_single_wallbox_site(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """A single wallbox gets the sensor too, on the historical sub-device."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage")],
        live_overview=_live(
            ev_chargers=[LiveEvCharger("wb1", 0.0, 0.5, None)], heat_pumps=[]
        ),
    )
    await setup_integration(system)

    entity_id = _entity_id(hass, "system-uuid-1_wallbox_wb1_vehicle_soc")
    assert entity_id is not None
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "50.0"
    entry = er.async_get(hass).async_get(entity_id)
    assert entry is not None and entry.device_id is not None
    device = dr.async_get(hass).async_get(entry.device_id)
    assert device is not None
    assert (DOMAIN, "system-uuid-1_wallbox") in device.identifiers


async def test_entity_ids_read_names_not_api_ids(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """The unique_id keeps the API id; the entity_id uses the device name."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage"), _wallbox("wb2", "Carport")],
        assets=[
            _asset("HEAT_PUMP", id_="hp1", name="Haus"),
            _asset("HEAT_PUMP", id_="hp2"),
        ],
        live_overview=_live(
            ev_chargers=[
                LiveEvCharger("wb1", 1.0, 0.5, None),
                LiveEvCharger("wb2", 2.0, 0.6, None),
            ],
            heat_pumps=[LiveHeatPump("hp1", 3.0), LiveHeatPump("hp2", 4.0)],
        ),
    )
    await setup_integration(system)

    registry = er.async_get(hass)
    expected = {
        "system-uuid-1_wallbox_wb1_vehicle_soc": "garage_vehicle_soc",
        "system-uuid-1_wallbox_wb2_power": "carport_power",
        "system-uuid-1_heat_pump_hp1_power": "heat_pump_haus_power",
        "system-uuid-1_heat_pump_hp2_power": "heat_pump_2_power",
    }
    for unique_id, suffix in expected.items():
        entity_id = _entity_id(hass, unique_id)
        assert entity_id is not None, unique_id
        assert entity_id.endswith(f"_{suffix}"), entity_id
        assert "wb1" not in entity_id and "hp1" not in entity_id
        assert registry.async_get(entity_id) is not None


async def test_single_wallbox_entity_id_has_no_api_id(
    hass: HomeAssistant, mock_system_factory, setup_integration: Setup
) -> None:
    """A single wallbox gets ``<system>_wallbox_vehicle_soc``."""
    system = mock_system_factory(
        wallboxes=[_wallbox("wb1", "Garage")],
        live_overview=_live(
            ev_chargers=[LiveEvCharger("wb1", 0.0, 0.5, None)], heat_pumps=[]
        ),
    )
    await setup_integration(system)

    entity_id = _entity_id(hass, "system-uuid-1_wallbox_wb1_vehicle_soc")
    assert entity_id is not None
    assert entity_id.endswith("_wallbox_vehicle_soc")
