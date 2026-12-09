"""Refresh-token entries against the real SDK ``Client`` (SDK 1.6.2).

The config-flow tests elsewhere replace ``Client`` with a mock. These tests
keep the real class, patch only ``Systems``, and check what the integration
hands to the SDK: the explicit token wins over a stale cache, the cache file
does not outlive the entry, and diagnostics never print the token.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.onekommafive.const import (
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SYSTEM_ID,
    CONF_USERNAME,
    DOMAIN,
)
from custom_components.onekommafive.diagnostics import (
    async_get_config_entry_diagnostics,
)

USERNAME = "u@x.de"
NEW_TOKEN = "new-refresh-token"
STALE_TOKEN = "stale-refresh-token"


def _cache_path(hass: HomeAssistant, entry: MockConfigEntry) -> Path:
    return Path(hass.config.path(".storage", f"onekommafive.token.{entry.entry_id}"))


def _write_stale_cache(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "refresh_token": STALE_TOKEN,
                "access_token": "stale-access-token",
                "_username": USERNAME,
            }
        )
    )


def _entry(**data: str) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id="sys-1",
        data={CONF_USERNAME: USERNAME, CONF_SYSTEM_ID: "sys-1", **data},
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry, system: MagicMock):
    """Set the entry up with the real ``Client``; return the ``Systems`` mock."""
    entry.add_to_hass(hass)
    with patch("onekommafive.systems.Systems") as mock_systems_cls:
        mock_systems_cls.return_value.get_system = AsyncMock(return_value=system)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return mock_systems_cls


async def test_explicit_token_wins_over_stale_cache(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """A reauth token replaces the dead token an older cache file still holds."""
    entry = _entry(**{CONF_REFRESH_TOKEN: NEW_TOKEN})
    _write_stale_cache(_cache_path(hass, entry))

    systems_cls = await _setup(hass, entry, mock_system_factory())

    client = systems_cls.call_args.args[0]
    assert client.refresh_token == NEW_TOKEN


async def test_refresh_token_entry_never_stores_a_password(
    hass: HomeAssistant, mock_system_factory
) -> None:
    entry = _entry(**{CONF_REFRESH_TOKEN: NEW_TOKEN})

    systems_cls = await _setup(hass, entry, mock_system_factory())

    client = systems_cls.call_args.args[0]
    assert client._password == ""  # noqa: SLF001
    assert CONF_PASSWORD not in entry.data


async def test_password_entry_drops_a_leftover_token_cache(
    hass: HomeAssistant, mock_system_factory
) -> None:
    """Switching back to a password leaves no refresh token on disk."""
    entry = _entry(**{CONF_PASSWORD: "pw"})
    cache = _cache_path(hass, entry)
    _write_stale_cache(cache)

    await _setup(hass, entry, mock_system_factory())

    assert not cache.exists()


async def test_removing_the_entry_deletes_its_token_cache(
    hass: HomeAssistant, mock_system_factory
) -> None:
    entry = _entry(**{CONF_REFRESH_TOKEN: NEW_TOKEN})
    cache = _cache_path(hass, entry)
    await _setup(hass, entry, mock_system_factory())
    _write_stale_cache(cache)

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert not cache.exists()


async def test_diagnostics_redacts_the_refresh_token(
    hass: HomeAssistant, mock_system_factory
) -> None:
    entry = _entry(**{CONF_REFRESH_TOKEN: NEW_TOKEN})
    await _setup(hass, entry, mock_system_factory())

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)

    assert NEW_TOKEN not in json.dumps(diagnostics)
    assert diagnostics["entry"]["data"][CONF_REFRESH_TOKEN] == "**REDACTED**"


async def test_config_flow_validates_with_the_public_sdk_api(
    hass: HomeAssistant,
    mock_system_factory,
    setup_integration: Callable[..., Awaitable[MockConfigEntry]],
) -> None:
    """The flow builds the client with ``from_refresh_token`` and a stripped token."""
    system = mock_system_factory(system_id="sys-1", name="Test Home")
    with patch("onekommafive.systems.Systems") as mock_systems_cls:
        mock_systems_cls.return_value.get_systems = AsyncMock(return_value=[system])
        mock_systems_cls.return_value.get_system = AsyncMock(return_value=system)
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "refresh_token"}
        )
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_USERNAME: USERNAME, CONF_REFRESH_TOKEN: f"  {NEW_TOKEN}\n"},
        )
        await hass.async_block_till_done()

    assert result["type"] == "create_entry"
    assert result["data"][CONF_REFRESH_TOKEN] == NEW_TOKEN
    assert CONF_PASSWORD not in result["data"]
    client = mock_systems_cls.call_args_list[0].args[0]
    assert client.refresh_token == NEW_TOKEN
