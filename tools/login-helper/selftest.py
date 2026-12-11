"""Check a built executable without any account.

Proves that it can verify the sign-in server's certificate and that it can
start the installed browser and read the redirect. Run it as
``1komma5-login --selftest``.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import aiohttp
from cdp_login import capture_redirect

HTTPS_URL = "https://auth.1komma5grad.com/.well-known/openid-configuration"
TARGET = "io.onecommafive.my.production.app://auth.1komma5grad.com/cb?code=selftest"


class _Redirect(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - name fixed by http.server
        self.send_response(302)
        self.send_header("Location", TARGET)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        """Keep the console quiet."""


async def _https_works() -> bool:
    """Return True when the TLS handshake with the sign-in server succeeds."""
    try:
        async with aiohttp.ClientSession() as session, session.get(HTTPS_URL):
            return True
    except aiohttp.ClientError as err:
        print(f"HTTPS check failed: {err}")
        return False


async def run_selftest() -> bool:
    """Return True when HTTPS works and the browser redirect arrives unchanged."""
    if not await _https_works():
        return False
    server = HTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        return await capture_redirect(url, timeout=30, headless=True) == TARGET
    finally:
        server.shutdown()
        server.server_close()
