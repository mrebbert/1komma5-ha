"""Browser sign-in via the Chrome DevTools Protocol.

Starts the installed Chrome or Edge with a throw-away profile, lets the user
sign in (and solve the captcha), and watches the network events for the
``Location`` header that carries the app redirect with the authorisation code.

This replaces Playwright, whose bundled Node.js would make up three quarters
of the executable. PKCE and the token exchange come from the SDK. They are
private there, so ``requirements.txt`` pins the SDK to an exact version.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path
from typing import Any

import aiohttp
from onekommafive import client as sdk
from onekommafive.browser_login import _REDIRECT_SCHEME, _exchange_code
from onekommafive.errors import AuthenticationError

_MAC_APPS = (
    "Google Chrome.app/Contents/MacOS/Google Chrome",
    "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)
_WINDOWS_APPS = (
    "Google/Chrome/Application/chrome.exe",
    "Microsoft/Edge/Application/msedge.exe",
)
_WINDOWS_ROOTS = ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")
_START_ATTEMPTS = 300
_START_POLL_SECONDS = 0.1


class NoBrowser(RuntimeError):
    """Neither Chrome nor Edge is installed or startable."""


def find_browser() -> str:
    """Return the path of the installed Chrome, else Edge."""
    if sys.platform == "darwin":
        apps = _MAC_APPS
        roots = [Path("/Applications"), Path.home() / "Applications"]
    else:
        apps = _WINDOWS_APPS
        roots = [Path(os.environ[n]) for n in _WINDOWS_ROOTS if n in os.environ]
    for app in apps:
        for root in roots:
            if (root / app).is_file():
                return str(root / app)
    raise NoBrowser("Weder Google Chrome noch Microsoft Edge gefunden.")


def redirect_url(method: str, params: dict[str, Any]) -> str | None:
    """Return the app redirect URL if this network event carries it."""
    candidates: list[str] = []
    if method == "Network.requestWillBeSent":
        candidates.append(params.get("request", {}).get("url", ""))
        headers = params.get("redirectResponse", {}).get("headers", {})
    elif method == "Network.responseReceivedExtraInfo":
        headers = params.get("headers", {})
    elif method == "Network.responseReceived":
        headers = params.get("response", {}).get("headers", {})
    else:
        return None
    candidates += [v for k, v in headers.items() if k.lower() == "location"]
    return next((c for c in candidates if c.startswith(_REDIRECT_SCHEME)), None)


async def _devtools_url(profile: Path, process: subprocess.Popen[bytes]) -> str:
    """Wait for the browser to publish its DevTools websocket address."""
    port_file = profile / "DevToolsActivePort"
    for _ in range(_START_ATTEMPTS):
        if process.poll() is not None:
            break
        if port_file.exists():
            lines = port_file.read_text().split()
            if len(lines) == 2:
                return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
        await asyncio.sleep(_START_POLL_SECONDS)
    raise NoBrowser("Der Browser ließ sich nicht starten.")


class _DevTools:
    """Minimal DevTools client on one websocket."""

    def __init__(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        self._ws = ws
        self._last_id = 0

    async def send(
        self, method: str, params: dict[str, Any], session_id: str | None = None
    ) -> int:
        """Send a command and return its message id."""
        self._last_id += 1
        message: dict[str, Any] = {
            "id": self._last_id,
            "method": method,
            "params": params,
        }
        if session_id:
            message["sessionId"] = session_id
        await self._ws.send_json(message)
        return self._last_id

    async def call(
        self, method: str, params: dict[str, Any], session_id: str | None = None
    ) -> dict[str, Any]:
        """Send a command and wait for its result."""
        wanted = await self.send(method, params, session_id)
        async for raw in self._ws:
            if raw.type != aiohttp.WSMsgType.TEXT:
                break
            message = raw.json()
            if message.get("id") != wanted:
                continue
            if "result" not in message:
                break
            result: dict[str, Any] = message["result"]
            return result
        raise NoBrowser("Der Browser antwortet nicht.")

    async def wait_for_redirect(self) -> str:
        """Read events until one carries the app redirect."""
        async for raw in self._ws:
            if raw.type != aiohttp.WSMsgType.TEXT:
                break
            message = raw.json()
            method = message.get("method", "")
            if found := redirect_url(method, message.get("params", {})):
                return found
            if method == "Target.detachedFromTarget":
                break
        raise AuthenticationError(
            "Das Browserfenster wurde vor der Anmeldung geschlossen."
        )


async def capture_redirect(url: str, *, timeout: float, headless: bool = False) -> str:
    """Open ``url`` in a fresh browser profile and return the app redirect."""
    executable = find_browser()
    profile = Path(tempfile.mkdtemp(prefix="1komma5-login-"))
    process: subprocess.Popen[bytes] | None = None
    try:
        try:
            process = subprocess.Popen(
                [
                    executable,
                    "--remote-debugging-port=0",
                    f"--user-data-dir={profile}",
                    "--no-first-run",
                    "--no-default-browser-check",
                    *(["--headless=new"] if headless else []),
                    "about:blank",
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as err:
            raise NoBrowser("Der Browser ließ sich nicht starten.") from err
        ws_url = await _devtools_url(profile, process)
        async with (
            aiohttp.ClientSession() as session,
            session.ws_connect(ws_url, max_msg_size=0) as ws,
        ):
            devtools = _DevTools(ws)
            targets = await devtools.call("Target.getTargets", {})
            page = next(t for t in targets["targetInfos"] if t["type"] == "page")
            attached = await devtools.call(
                "Target.attachToTarget",
                {"targetId": page["targetId"], "flatten": True},
            )
            session_id = attached["sessionId"]
            await devtools.call("Network.enable", {}, session_id)
            await devtools.send("Page.navigate", {"url": url}, session_id)
            async with asyncio.timeout(timeout):
                found = await devtools.wait_for_redirect()
            await devtools.send("Browser.close", {})
            return found
    except TimeoutError as err:
        raise AuthenticationError("Die Anmeldung hat zu lange gedauert.") from err
    finally:
        if process is not None:
            process.terminate()
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=5)
        shutil.rmtree(profile, ignore_errors=True)


async def cdp_login(timeout: float = 300.0) -> str:
    """Run the interactive sign-in and return a refresh token."""
    verifier = sdk._generate_code_verifier()
    url = f"{sdk._AUTH_BASE}/authorize?" + urllib.parse.urlencode(
        {
            "scope": "openid profile email offline_access",
            "client_id": sdk._CLIENT_ID,
            "code_challenge": sdk._generate_code_challenge(verifier),
            "code_challenge_method": "S256",
            "response_type": "code",
            "audience": sdk._AUDIENCE,
            "redirect_uri": sdk._REDIRECT_URI,
            "auth0Client": sdk._AUTH0_CLIENT_HEADER,
        }
    )
    redirect = await capture_redirect(url, timeout=timeout)
    query = urllib.parse.parse_qs(urllib.parse.urlparse(redirect).query)
    if "code" not in query:
        reason = query.get("error", ["unbekannter Fehler"])[0]
        raise AuthenticationError(f"Anmeldung abgelehnt: {reason}")
    return await _exchange_code(query["code"][0], verifier)
