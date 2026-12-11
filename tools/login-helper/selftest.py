"""Check the redirect capture against a local server, without any account.

Proves that a built executable can start the installed browser and read the
redirect. Run it as ``1komma5-login --selftest``.
"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from cdp_login import capture_redirect

TARGET = "io.onecommafive.my.production.app://auth.1komma5grad.com/cb?code=selftest"


class _Redirect(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 - name fixed by http.server
        self.send_response(302)
        self.send_header("Location", TARGET)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        """Keep the console quiet."""


async def run_selftest() -> bool:
    """Return True when the browser redirect arrives unchanged."""
    server = HTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        return await capture_redirect(url, timeout=30, headless=True) == TARGET
    finally:
        server.shutdown()
        server.server_close()
