"""Config flow for the 1KOMMA5° integration."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.aiohttp_client import async_get_clientsession

if TYPE_CHECKING:
    from onekommafive.system import System

from .const import (
    CONF_CHARGING_WINDOW_DURATION_MINUTES,
    CONF_FEED_IN_TARIFF,
    CONF_PASSWORD,
    CONF_REFRESH_TOKEN,
    CONF_SYSTEM_ID,
    CONF_USERNAME,
    DEFAULT_CHARGING_WINDOW_DURATION_MINUTES,
    DEFAULT_FEED_IN_TARIFF,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

STEP_PASSWORD_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
    }
)

STEP_REFRESH_TOKEN_DATA_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_REFRESH_TOKEN): str,
    }
)


@dataclass(frozen=True)
class _SystemEntry:
    """System with pre-fetched title. ``system_id`` is captured up front so
    later steps do not have to touch the SDK for identity lookups.
    """

    system: Any
    system_id: str
    title: str


class OneKomma5ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for 1KOMMA5°."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: Any) -> OneKomma5OptionsFlow:
        """Return the options flow handler."""
        return OneKomma5OptionsFlow(config_entry)

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._username: str = ""
        self._password: str = ""
        self._refresh_token: str = ""
        self._systems: list[_SystemEntry] = []
        self._pending_entry_data: dict[str, Any] = {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Entry point: let the user pick password or refresh-token auth.

        The vendor's Auth0 tenant began serving a Cloudflare Turnstile
        captcha on the login page in 2026-12, so password-based login
        from a headless client (HA) breaks for new setups. Existing
        entries keep working via the refresh token already in the
        token cache; new entries need the token imported from a
        browser login. See docs/refresh-token-import.md.
        """
        return self.async_show_menu(
            step_id="user",
            menu_options=["password", "refresh_token"],
        )

    async def async_step_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Legacy credentials form.

        Kept for completeness; will typically fail with ``invalid_auth``
        until the vendor removes the captcha or exposes the device-code
        grant.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            self._username = user_input[CONF_USERNAME]
            self._password = user_input[CONF_PASSWORD]

            try:
                self._systems = await self._async_get_systems_password(
                    self._username, self._password
                )
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during login")
                errors["base"] = "unknown"
            else:
                return await self._async_finalize_setup(
                    data={
                        CONF_USERNAME: self._username,
                        CONF_PASSWORD: self._password,
                    },
                )

        return self.async_show_form(
            step_id="password",
            data_schema=STEP_PASSWORD_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_refresh_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Token-import form: user pastes a refresh_token from browser login.

        The 1KOMMA5° web app stores a long-lived refresh token after a
        successful browser login (which solves the captcha interactively).
        Pasting that token here lets the SDK run refresh-only from then
        on; no password is stored in the config entry.
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            self._username = user_input[CONF_USERNAME]
            self._refresh_token = user_input[CONF_REFRESH_TOKEN].strip()

            try:
                self._systems = await self._async_get_systems_refresh(
                    self._username, self._refresh_token
                )
            except InvalidAuth:
                errors["base"] = "invalid_refresh_token"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during refresh-token import")
                errors["base"] = "unknown"
            else:
                return await self._async_finalize_setup(
                    data={
                        CONF_USERNAME: self._username,
                        CONF_REFRESH_TOKEN: self._refresh_token,
                    },
                )

        return self.async_show_form(
            step_id="refresh_token",
            data_schema=STEP_REFRESH_TOKEN_DATA_SCHEMA,
            errors=errors,
        )

    async def _async_finalize_setup(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Create the config entry, or route to system-picker on multi-system."""
        if len(self._systems) == 1:
            entry = self._systems[0]
            await self.async_set_unique_id(entry.system_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=entry.title,
                data={**data, CONF_SYSTEM_ID: entry.system_id},
            )
        self._pending_entry_data = data
        return await self.async_step_system()

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        """Handle re-authentication when credentials become invalid."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick re-authentication method (password or refresh-token)."""
        if user_input is None:
            return self.async_show_menu(
                step_id="reauth_confirm",
                menu_options=["reauth_password", "reauth_refresh_token"],
            )
        return await self.async_step_reauth_password(user_input)

    async def async_step_reauth_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-auth: password form."""
        return await self._async_password_credentials_step(
            entry=self._get_reauth_entry(),
            step_id="reauth_password",
            user_input=user_input,
            log_label="reauth",
        )

    async def async_step_reauth_refresh_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Re-auth: refresh-token form."""
        return await self._async_refresh_token_credentials_step(
            entry=self._get_reauth_entry(),
            step_id="reauth_refresh_token",
            user_input=user_input,
            log_label="reauth",
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick reconfigure method (password or refresh-token)."""
        if user_input is None:
            return self.async_show_menu(
                step_id="reconfigure",
                menu_options=["reconfigure_password", "reconfigure_refresh_token"],
            )
        return await self.async_step_reconfigure_password(user_input)

    async def async_step_reconfigure_password(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reconfigure: password form."""
        return await self._async_password_credentials_step(
            entry=self._get_reconfigure_entry(),
            step_id="reconfigure_password",
            user_input=user_input,
            log_label="reconfigure",
        )

    async def async_step_reconfigure_refresh_token(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Reconfigure: refresh-token form."""
        return await self._async_refresh_token_credentials_step(
            entry=self._get_reconfigure_entry(),
            step_id="reconfigure_refresh_token",
            user_input=user_input,
            log_label="reconfigure",
        )

    async def _async_password_credentials_step(
        self,
        entry: Any,
        step_id: str,
        user_input: dict[str, Any] | None,
        log_label: str,
    ) -> ConfigFlowResult:
        """Shared form handler for the password variant of reauth/reconfigure."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                systems = await self._async_get_systems_password(
                    user_input[CONF_USERNAME], user_input[CONF_PASSWORD]
                )
            except InvalidAuth:
                errors["base"] = "invalid_auth"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during %s", log_label)
                errors["base"] = "unknown"
            else:
                existing_system_id = entry.data[CONF_SYSTEM_ID]
                if not any(s.system_id == existing_system_id for s in systems):
                    errors["base"] = "system_not_found"
                else:
                    # Password flow resets any previously stored refresh_token;
                    # the new password is the sole credential now.
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_USERNAME: user_input[CONF_USERNAME],
                            CONF_PASSWORD: user_input[CONF_PASSWORD],
                            CONF_REFRESH_TOKEN: None,
                        },
                    )

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def _async_refresh_token_credentials_step(
        self,
        entry: Any,
        step_id: str,
        user_input: dict[str, Any] | None,
        log_label: str,
    ) -> ConfigFlowResult:
        """Shared form handler for the refresh-token variant of reauth/reconfigure."""
        errors: dict[str, str] = {}

        if user_input is not None:
            try:
                systems = await self._async_get_systems_refresh(
                    user_input[CONF_USERNAME],
                    user_input[CONF_REFRESH_TOKEN].strip(),
                )
            except InvalidAuth:
                errors["base"] = "invalid_refresh_token"
            except CannotConnect:
                errors["base"] = "cannot_connect"
            except Exception:
                _LOGGER.exception("Unexpected exception during %s", log_label)
                errors["base"] = "unknown"
            else:
                existing_system_id = entry.data[CONF_SYSTEM_ID]
                if not any(s.system_id == existing_system_id for s in systems):
                    errors["base"] = "system_not_found"
                else:
                    # Refresh-token flow retires any previously stored password.
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={
                            CONF_USERNAME: user_input[CONF_USERNAME],
                            CONF_REFRESH_TOKEN: user_input[CONF_REFRESH_TOKEN].strip(),
                            CONF_PASSWORD: None,
                        },
                    )

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME, default=entry.data[CONF_USERNAME]): str,
                    vol.Required(CONF_REFRESH_TOKEN): str,
                }
            ),
            errors=errors,
        )

    async def async_step_system(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle system selection when the account has multiple systems."""
        if user_input is not None:
            system_id = user_input[CONF_SYSTEM_ID]
            entry = next(e for e in self._systems if e.system_id == system_id)
            await self.async_set_unique_id(system_id)
            self._abort_if_unique_id_configured()
            return self.async_create_entry(
                title=entry.title,
                data={**self._pending_entry_data, CONF_SYSTEM_ID: system_id},
            )

        system_options = {e.system_id: e.title for e in self._systems}
        return self.async_show_form(
            step_id="system",
            data_schema=vol.Schema(
                {vol.Required(CONF_SYSTEM_ID): vol.In(system_options)}
            ),
        )

    async def _async_get_systems_password(
        self, username: str, password: str
    ) -> list[_SystemEntry]:
        """Authenticate with password via the SDK and materialise titles."""
        from onekommafive.client import Client

        session = async_get_clientsession(self.hass)
        client = Client(username, password, session=session)
        return await self._async_collect_systems(client)

    async def _async_get_systems_refresh(
        self, username: str, refresh_token: str
    ) -> list[_SystemEntry]:
        """Authenticate with a refresh token: seed the SDK's token set, then call.

        The SDK's ``Client`` requires a password for construction, but the
        refresh path never consults it when ``_token_set["refresh_token"]``
        is already populated. We hand in an empty password and seed the
        token set directly, which triggers refresh-only behaviour.
        """
        from onekommafive.client import Client

        session = async_get_clientsession(self.hass)
        client = Client(username, "", session=session)
        # Seed just enough to make ``get_token`` take the refresh branch:
        # access_token is intentionally missing/expired so ``_is_token_expiring``
        # returns True and ``_refresh_token`` is invoked on first use.
        client._token_set = {  # noqa: SLF001
            "refresh_token": refresh_token,
            "access_token": "",
            "token_type": "Bearer",
            "expires_in": 0,
        }
        return await self._async_collect_systems(client)

    async def _async_collect_systems(self, client: Any) -> list[_SystemEntry]:
        """Shared auth-error handling: one ``get_systems`` call, one error map."""
        from onekommafive.errors import AuthenticationError, RequestError
        from onekommafive.systems import Systems

        try:
            systems = await Systems(client).get_systems()
            entries: list[_SystemEntry] = []
            for s in systems:
                title = await _async_system_title(s)
                entries.append(_SystemEntry(system=s, system_id=s.id(), title=title))
            return entries
        except AuthenticationError as err:
            _LOGGER.warning(
                "1KOMMA5° authentication failed: %s", _summarize_sdk_error(err)
            )
            raise InvalidAuth from err
        except RequestError as err:
            _LOGGER.warning(
                "1KOMMA5° request failed during login: %s",
                _summarize_sdk_error(err),
            )
            raise CannotConnect from err


_HTML_TITLE_RE = re.compile(r"<title[^>]*>([^<]+)</title>", re.IGNORECASE)
_MAX_BODY_CHARS = 300


def _summarize_sdk_error(err: Exception) -> str:
    """Collapse an SDK error message so the log line stays readable.

    The SDK raises ``AuthenticationError`` with messages shaped as
    ``"<step label>: <http body or status>"``. Step 2 of the Auth0 flow
    (credentials POST) hands back a full ``<!DOCTYPE html>`` login page on
    rejection; dumping that into ``home-assistant.log`` is ~68 KB of noise.

    Returns the step label with either the HTML page's ``<title>`` plus a
    byte count, or the original body clipped to :data:`_MAX_BODY_CHARS`.
    Messages without a ``: body`` suffix pass through unchanged.
    """
    message = str(err)
    label, sep, body = message.partition(":")
    if not sep:
        return message
    body = body.strip()
    if body.startswith("<!DOCTYPE") or body.lower().startswith("<html"):
        match = _HTML_TITLE_RE.search(body)
        title = match.group(1).strip() if match else "(HTML page)"
        return f"{label}: {title} [HTML body suppressed, {len(body)} bytes]"
    if len(body) > _MAX_BODY_CHARS:
        return (
            f"{label}: {body[:_MAX_BODY_CHARS]}… [truncated, {len(body)} bytes total]"
        )
    return f"{label}: {body}"


async def _async_system_title(system: System) -> str:
    """Build a human-readable title from the async SDK."""
    info = await system.info()
    if info.name:
        return info.name
    if info.address_city:
        return f"1KOMMA5° {info.address_city}"
    return f"1KOMMA5° {system.id()[:8]}"


_CHARGING_WINDOW_DURATION_CHOICES = tuple(range(15, 241, 15))


class OneKomma5OptionsFlow(OptionsFlow):
    """Handle options for the 1KOMMA5° integration."""

    def __init__(self, config_entry: Any) -> None:
        """Store the config entry for use in the options steps."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the options form."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        current_tariff = self._config_entry.options.get(
            CONF_FEED_IN_TARIFF, DEFAULT_FEED_IN_TARIFF
        )
        current_duration = self._config_entry.options.get(
            CONF_CHARGING_WINDOW_DURATION_MINUTES,
            DEFAULT_CHARGING_WINDOW_DURATION_MINUTES,
        )
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_FEED_IN_TARIFF, default=current_tariff): vol.All(
                        vol.Coerce(float), vol.Range(min=0.0, max=0.5)
                    ),
                    vol.Required(
                        CONF_CHARGING_WINDOW_DURATION_MINUTES,
                        default=current_duration,
                    ): vol.In(_CHARGING_WINDOW_DURATION_CHOICES),
                }
            ),
        )


class CannotConnect(HomeAssistantError):
    """Error raised when the connection to the API fails."""


class InvalidAuth(HomeAssistantError):
    """Error raised when authentication credentials are invalid."""
