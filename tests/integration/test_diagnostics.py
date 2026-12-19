"""Tier-2 tests for the diagnostics platform.

The diagnostics download is what bug reporters attach to issues, so the
contract here is:
1. credentials and the system_id must NOT appear in the output
2. all five coordinators are summarised
3. the dict is JSON-serialisable
4. PII / device secrets from the new ``system`` block stay redacted
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.onekommafive.const import (
    CONF_PASSWORD,
    CONF_SYSTEM_ID,
    CONF_USERNAME,
    DOMAIN,
)
from custom_components.onekommafive.diagnostics import (
    async_get_config_entry_diagnostics,
)


async def _setup(hass: HomeAssistant, system) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="sys-secret-42",
        data={
            CONF_USERNAME: "secret@example.com",
            CONF_PASSWORD: "topsecret",
            CONF_SYSTEM_ID: "sys-secret-42",
        },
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
    return entry


async def test_diagnostics_redacts_credentials_and_system_id(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """Credentials and system_id must not leak into the diagnostics dump."""
    system = mock_system_factory(system_id="sys-secret-42")
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    serialised = json.dumps(diag)
    assert "secret@example.com" not in serialised
    assert "topsecret" not in serialised
    assert "sys-secret-42" not in serialised


async def test_diagnostics_includes_all_coordinators(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """All eight coordinator summaries are present with shape we expect."""
    system = mock_system_factory(system_id="sys-1")
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    assert set(diag["coordinators"]) == {
        "live",
        "price",
        "optimization",
        "weather",
        "system_status",
        "energy",
        "notifications",
        "heartbeat_prices",
    }
    for snap in diag["coordinators"].values():
        assert "last_update_success" in snap
        assert "update_interval_seconds" in snap
        assert "summary" in snap


async def test_diagnostics_system_block_excludes_pii_and_secrets(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """The new ``system`` block must never expose PII or device-coupling secrets.

    Specifically: customer name/email, addresses, lat/lon, gateway gridx
    start codes / serial numbers / IDs, asset serial numbers, asset network
    IPs, and asset opaque IDs all must be absent from the JSON dump.
    """
    customer = MagicMock(
        first_name="Erika",
        last_name="Mustermann-Should-Not-Leak",
        email="leaky@example.com",
    )
    gateway = MagicMock(
        id="gw-uuid-leak",
        gridx_start_code="hex-secret-leak",
        serial_number="I000-000-000-000-000-X-X-leak",
        installation_date="2024-01-15",
    )
    details = MagicMock(
        customer_id="cust-uuid-1",
        customer=customer,
        emp_type="GRIDX",
        status="ACTIVE",
        dynamic_pulse_compatible=True,
        energy_trader_active=True,
        electricity_contract_active=True,
        has_third_party_smart_meter=None,
        earliest_measurement="2024-01-15",
        created_at="2024-01-10T00:00:00Z",
        updated_at="2026-05-01T00:00:00Z",
        device_gateways=[gateway],
        address_line1="Musterstrasse 1 - leak",
        address_city="Hamburg-Leaky",
        address_longitude=53.123,
        address_latitude=9.987,
    )
    asset = MagicMock(
        id="asset-id-leak",
        type="EV_CHARGER",
        emp_type="GRIDX",
        name="Wallbox-Address-In-Name-leak",
        connection_status="CONNECTED",
        manufacturer="go-e",
        model="HOMEfix 11kW",
        serial_number="ev-serial-leak",
        firmware="55.6",
        network_address="192.168.13.37",
        heat_pump_meter_type=None,
    )
    system = mock_system_factory(
        system_id="sys-1",
        details=details,
        assets=[asset],
        active_features=["DYNAMIC_TARIFF"],
    )
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)
    serialised = json.dumps(diag)

    # System block exists with both details and status_and_assets.
    assert "system" in diag
    assert diag["system"]["details"]["emp_type"] == "GRIDX"
    assert diag["system"]["details"]["earliest_measurement"] == "2024-01-15"
    assert diag["system"]["status_and_assets"]["site_status"] == "CONNECTED"
    assert diag["system"]["status_and_assets"]["active_features"] == ["DYNAMIC_TARIFF"]
    assets_out = diag["system"]["status_and_assets"]["assets"]
    assert len(assets_out) == 1
    assert assets_out[0]["manufacturer"] == "go-e"
    assert assets_out[0]["model"] == "HOMEfix 11kW"
    assert assets_out[0]["firmware"] == "55.6"

    # Everything sensitive must be filtered out of the serialised dump.
    for needle in (
        "Erika",
        "Mustermann-Should-Not-Leak",
        "leaky@example.com",
        "Musterstrasse 1 - leak",
        "Hamburg-Leaky",
        "53.123",
        "9.987",
        "gw-uuid-leak",
        "hex-secret-leak",
        "I000-000-000-000-000-X-X-leak",
        "asset-id-leak",
        "Wallbox-Address-In-Name-leak",
        "ev-serial-leak",
        "192.168.13.37",
    ):
        assert needle not in serialised, f"sensitive value leaked: {needle!r}"


async def test_diagnostics_is_json_serialisable(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """HA serialises diagnostics to JSON when the user downloads them."""
    system = mock_system_factory(system_id="sys-1")
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    # Must not raise.
    json.dumps(diag)
    assert diag["sdk_version"]  # version() returns a string for the installed SDK


async def test_diagnostics_1k5_native_wallbox_30401_hint(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """A 1K5-backend install with no gateways and a 30401 wallbox error must
    surface ``emp_type_1k5_native_hint=True`` — the flag that tells support
    the SDK's wallbox endpoint routing did not settle for this account.

    The Wallbox endpoint is site-scoped since SDK 0.2.0 and normally succeeds
    on 1K5 too; the hint is our safety net for the rare exception.
    """
    details = MagicMock(
        customer_id="cust-1",
        emp_type="1K5",  # 1K5 backend
        status="ACTIVE",
        dynamic_pulse_compatible=True,
        energy_trader_active=True,
        electricity_contract_active=True,
        has_third_party_smart_meter=None,
        earliest_measurement="2024-01-15",
        created_at=None,
        updated_at=None,
        device_gateways=[],  # no gateways → cloud-native install
        address_country="DE",
    )
    system = mock_system_factory(system_id="sys-1", details=details, device_gateways=[])
    entry = await _setup(hass, system)

    # Setup succeeded with the default empty-list get_wallboxes; the 30401
    # branch triggers only when the diagnostics call itself hits the error.
    system.get_wallboxes.side_effect = RuntimeError(
        "HTTP 400 - error 30401 - endpoint not available"
    )
    diag = await async_get_config_entry_diagnostics(hass, entry)

    wallboxes = diag["system"]["wallboxes"]
    assert wallboxes and len(wallboxes) == 1
    entry_snapshot = wallboxes[0]
    assert entry_snapshot["emp_type"] == "1K5"
    assert entry_snapshot["device_gateway_count"] == 0
    assert entry_snapshot.get("emp_type_1k5_native_hint") is True


async def test_async_remove_config_entry_device_allows_removal(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """The remove-device handler returns True so orphaned sub-devices can be
    deleted via the HA UI. Reload after a delete recreates the sub-device.
    """
    from custom_components.onekommafive import async_remove_config_entry_device

    system = mock_system_factory(system_id="sys-1")
    entry = await _setup(hass, system)

    # Pick any device the integration owns.
    from homeassistant.helpers import device_registry as dr

    dev_reg = dr.async_get(hass)
    devices = dr.async_entries_for_config_entry(dev_reg, entry.entry_id)
    assert devices, "expected the integration to have registered at least one device"

    allowed = await async_remove_config_entry_device(hass, entry, devices[0])
    assert allowed is True


async def test_diagnostics_lists_the_session_gating_fields_per_vehicle(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """Each vehicle shows what decides its session sensors; the gateway id stays out."""
    from onekommafive.models import ChargingMode

    ev = MagicMock()
    ev.id.return_value = "ev-1"
    ev.manufacturer.return_value = "Maker"
    ev.model.return_value = "Model"
    ev.charging_mode.return_value = ChargingMode.SOLAR_CHARGE
    ev.target_soc.return_value = 80.0
    ev.capacity_wh.return_value = 75000.0
    ev.primary_schedule_departure_soc.return_value = 80.0
    ev.primary_schedule_departure_time.return_value = "06:00"
    ev.ev_charging_sessions_supported.return_value = None
    ev.gateway_id.return_value = "SMARTCAR:secret-gateway-id"
    ev.data_source.return_value = "AUTOMATED"
    ev.latest_soc.return_value = 61.5
    wallbox = MagicMock(id="wb1", assigned_ev_id="ev-1")
    wallbox.name = "Wallbox"
    system = mock_system_factory(
        system_id="sys-1", ev_chargers=[ev], wallboxes=[wallbox]
    )
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    [summary] = diag["coordinators"]["live"]["summary"]["evs"]
    assert summary == {
        "detail_profile_loaded": False,
        "ev_charging_sessions_supported": None,
        "session_sensors_enabled": True,
        "data_source": "AUTOMATED",
        "gateway_kind": "SMARTCAR",
        "latest_soc": 61.5,
        "assigned_to_a_wallbox": True,
    }
    assert "secret-gateway-id" not in json.dumps(diag)


async def test_diagnostics_reads_the_detail_profile_when_loaded(
    hass: HomeAssistant, mock_system_factory
) -> None:
    from onekommafive.models import ChargingMode

    def _ev(supported, gateway, soc):
        ev = MagicMock()
        ev.id.return_value = "ev-1"
        ev.manufacturer.return_value = "Maker"
        ev.model.return_value = "Model"
        ev.charging_mode.return_value = ChargingMode.SOLAR_CHARGE
        ev.target_soc.return_value = 80.0
        ev.capacity_wh.return_value = 75000.0
        ev.primary_schedule_departure_soc.return_value = 80.0
        ev.primary_schedule_departure_time.return_value = "06:00"
        ev.ev_charging_sessions_supported.return_value = supported
        ev.gateway_id.return_value = gateway
        ev.data_source.return_value = "AUTOMATED"
        ev.latest_soc.return_value = soc
        return ev

    system = mock_system_factory(system_id="sys-1", ev_chargers=[_ev(None, None, None)])
    system.get_ev_charger_by_id = AsyncMock(
        return_value=_ev(True, "SMARTCAR:hidden-id", 33.0)
    )
    entry = await _setup(hass, system)

    diag = await async_get_config_entry_diagnostics(hass, entry)

    [summary] = diag["coordinators"]["live"]["summary"]["evs"]
    assert summary["detail_profile_loaded"] is True
    assert summary["ev_charging_sessions_supported"] is True
    assert summary["gateway_kind"] == "SMARTCAR"
    assert summary["latest_soc"] == 33.0
    assert "hidden-id" not in json.dumps(diag)
