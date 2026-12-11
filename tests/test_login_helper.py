"""Tests for the double-click login helper in ``tools/login-helper``.

The browser and its websocket are faked. The real browser round trip is
covered by ``1komma5-login --selftest``.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

pytest.importorskip("onekommafive")
sys.path.insert(0, str(Path(__file__).parents[1] / "tools" / "login-helper"))

import cdp_login  # noqa: E402
import login_helper  # noqa: E402
import texts  # noqa: E402
from onekommafive.errors import AuthenticationError  # noqa: E402

REDIRECT = "io.onecommafive.my.production.app://auth.1komma5grad.com/cb?code=abc"
TOKEN = "secret-refresh-token"


@pytest.fixture(autouse=True)
def german() -> None:
    """Pin the language so the assertions do not depend on the test machine."""
    texts.set_language("de")


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("Network.requestWillBeSent", {"request": {"url": REDIRECT}}),
        (
            "Network.requestWillBeSent",
            {"redirectResponse": {"headers": {"Location": REDIRECT}}},
        ),
        ("Network.responseReceivedExtraInfo", {"headers": {"location": REDIRECT}}),
        ("Network.responseReceived", {"response": {"headers": {"location": REDIRECT}}}),
    ],
)
def test_redirect_is_found_in_every_event_shape(
    method: str, params: dict[str, Any]
) -> None:
    assert cdp_login.redirect_url(method, params) == REDIRECT


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("Network.responseReceivedExtraInfo", {"headers": {"location": "https://x"}}),
        ("Network.requestWillBeSent", {"request": {"url": "https://x"}}),
        ("Page.loadEventFired", {}),
    ],
)
def test_ordinary_traffic_is_ignored(method: str, params: dict[str, Any]) -> None:
    assert cdp_login.redirect_url(method, params) is None


@pytest.mark.parametrize(
    ("installed", "expected"),
    [
        (("Google Chrome.app", "Microsoft Edge.app"), "Google Chrome"),
        (("Microsoft Edge.app",), "Microsoft Edge"),
    ],
)
def test_chrome_is_preferred_over_edge(
    monkeypatch: pytest.MonkeyPatch, installed: tuple[str, ...], expected: str
) -> None:
    monkeypatch.setattr(cdp_login.sys, "platform", "darwin")
    monkeypatch.setattr(
        Path,
        "is_file",
        lambda self: (
            str(self).startswith("/Applications/")
            and any(app in str(self) for app in installed)
        ),
    )
    assert cdp_login.find_browser().endswith(expected)


def test_windows_browser_is_found_in_program_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = tmp_path / "Google/Chrome/Application/chrome.exe"
    executable.parent.mkdir(parents=True)
    executable.touch()
    monkeypatch.setattr(cdp_login.sys, "platform", "win32")
    monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
    assert cdp_login.find_browser() == str(executable)


def test_missing_browser_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Path, "is_file", lambda self: False)
    with pytest.raises(cdp_login.NoBrowser):
        cdp_login.find_browser()


class _FakeSocket:
    """Answers DevTools commands, then emits ``events`` after the navigation."""

    def __init__(self, events: list[dict[str, Any]]) -> None:
        self.events = events
        self.queue: list[dict[str, Any]] = []
        self.sent: list[str] = []

    async def send_json(self, message: dict[str, Any]) -> None:
        method = message["method"]
        self.sent.append(method)
        if method == "Page.navigate":
            self.queue += self.events
            return
        result: dict[str, Any] = {}
        if method == "Target.getTargets":
            result = {"targetInfos": [{"type": "page", "targetId": "t1"}]}
        elif method == "Target.attachToTarget":
            result = {"sessionId": "s1"}
        self.queue.append({"id": message["id"], "result": result})

    def __aiter__(self) -> _FakeSocket:
        return self

    async def __anext__(self) -> MagicMock:
        if not self.queue:
            raise StopAsyncIteration
        raw = MagicMock(type=aiohttp.WSMsgType.TEXT)
        raw.json.return_value = self.queue.pop(0)
        return raw


@pytest.fixture
def fake_browser(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> MagicMock:
    """Replace the browser process and its profile directory."""
    profile = tmp_path / "profile"
    profile.mkdir()
    process = MagicMock()
    monkeypatch.setattr(cdp_login, "find_browser", lambda: "/browser")
    monkeypatch.setattr(cdp_login.tempfile, "mkdtemp", lambda **_: str(profile))
    monkeypatch.setattr(cdp_login.subprocess, "Popen", lambda *a, **k: process)
    monkeypatch.setattr(cdp_login, "_devtools_url", AsyncMock(return_value="ws://x"))
    process.profile = profile
    return process


def _connect(monkeypatch: pytest.MonkeyPatch, socket: _FakeSocket) -> None:
    session = MagicMock()
    session.__aenter__ = AsyncMock(return_value=session)
    session.__aexit__ = AsyncMock(return_value=False)
    session.ws_connect.return_value.__aenter__ = AsyncMock(return_value=socket)
    session.ws_connect.return_value.__aexit__ = AsyncMock(return_value=False)
    monkeypatch.setattr(cdp_login.aiohttp, "ClientSession", lambda: session)


async def test_capture_returns_the_redirect_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch, fake_browser: MagicMock
) -> None:
    socket = _FakeSocket(
        [
            {
                "method": "Network.responseReceivedExtraInfo",
                "params": {"headers": {"location": REDIRECT}},
            }
        ]
    )
    _connect(monkeypatch, socket)

    assert await cdp_login.capture_redirect("https://x", timeout=5) == REDIRECT
    assert socket.sent[-1] == "Browser.close"
    fake_browser.terminate.assert_called_once()
    assert not fake_browser.profile.exists()


@pytest.mark.parametrize(
    "events", [[{"method": "Target.detachedFromTarget", "params": {}}], []]
)
async def test_closing_the_window_is_reported_and_cleans_up(
    monkeypatch: pytest.MonkeyPatch,
    fake_browser: MagicMock,
    events: list[dict[str, Any]],
) -> None:
    _connect(monkeypatch, _FakeSocket(events))

    with pytest.raises(AuthenticationError, match="geschlossen"):
        await cdp_login.capture_redirect("https://x", timeout=5)
    fake_browser.terminate.assert_called_once()
    assert not fake_browser.profile.exists()


async def test_browser_that_does_not_start_is_reported(
    monkeypatch: pytest.MonkeyPatch, fake_browser: MagicMock
) -> None:
    monkeypatch.setattr(
        cdp_login.subprocess, "Popen", MagicMock(side_effect=OSError("denied"))
    )
    with pytest.raises(cdp_login.NoBrowser):
        await cdp_login.capture_redirect("https://x", timeout=5)
    assert not fake_browser.profile.exists()


async def test_login_exchanges_the_code_with_the_matching_verifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capture = AsyncMock(return_value=REDIRECT)
    exchange = AsyncMock(return_value=TOKEN)
    monkeypatch.setattr(cdp_login, "capture_redirect", capture)
    monkeypatch.setattr(cdp_login, "_exchange_code", exchange)

    assert await cdp_login.cdp_login() == TOKEN
    code, verifier = exchange.await_args.args
    assert code == "abc"
    challenge = cdp_login.sdk._generate_code_challenge(verifier)
    assert f"code_challenge={challenge}" in capture.await_args.args[0]
    assert "offline_access" in capture.await_args.args[0]


async def test_login_reports_a_rejected_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rejected = REDIRECT.replace("code=abc", "error=access_denied")
    monkeypatch.setattr(cdp_login, "capture_redirect", AsyncMock(return_value=rejected))
    with pytest.raises(AuthenticationError, match="access_denied"):
        await cdp_login.cdp_login()


def _prepare_run(
    monkeypatch: pytest.MonkeyPatch,
    *,
    login: AsyncMock,
    copied: bool = True,
    answer: str = "n",
) -> MagicMock:
    browser_open = MagicMock()
    monkeypatch.setattr(login_helper, "cdp_login", login)
    monkeypatch.setattr(login_helper, "copy_to_clipboard", lambda _: copied)
    monkeypatch.setattr("builtins.input", lambda _="": answer)
    monkeypatch.setattr(login_helper.webbrowser, "open", browser_open)
    return browser_open


def test_token_stays_off_the_screen_when_copied(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prepare_run(monkeypatch, login=AsyncMock(return_value=TOKEN))

    assert login_helper.run() == 0
    output = capsys.readouterr().out
    assert TOKEN not in output
    assert "Mit Refresh-Token anmelden" in output


def test_token_is_printed_without_a_clipboard(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _prepare_run(monkeypatch, login=AsyncMock(return_value=TOKEN), copied=False)

    assert login_helper.run() == 0
    assert TOKEN in capsys.readouterr().out


@pytest.mark.parametrize(("answer", "opened"), [("", True), ("j", True), ("n", False)])
def test_home_assistant_opens_unless_declined(
    monkeypatch: pytest.MonkeyPatch, answer: str, opened: bool
) -> None:
    browser_open = _prepare_run(
        monkeypatch, login=AsyncMock(return_value=TOKEN), answer=answer
    )
    login_helper.run()
    assert browser_open.called is opened


@pytest.mark.parametrize(
    ("error", "code"),
    [(cdp_login.NoBrowser("kein Browser"), 2), (AuthenticationError("nein"), 3)],
)
def test_failures_map_to_exit_codes(
    monkeypatch: pytest.MonkeyPatch, error: Exception, code: int
) -> None:
    _prepare_run(monkeypatch, login=AsyncMock(side_effect=error))
    assert login_helper.run() == code


def test_unexpected_error_still_waits_for_enter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited = MagicMock(return_value="")
    monkeypatch.setattr(login_helper.sys, "argv", ["1komma5-login"])
    monkeypatch.setattr(login_helper, "run", MagicMock(side_effect=ValueError("x")))
    monkeypatch.setattr("builtins.input", waited)
    monkeypatch.setattr(login_helper, "system_language", lambda: "de")

    with pytest.raises(SystemExit) as exit_info:
        login_helper.main()
    assert exit_info.value.code == 1
    waited.assert_called_once()


@pytest.mark.parametrize(
    ("result", "expected"),
    [(None, True), (OSError("no pbcopy"), False)],
)
def test_clipboard_failure_is_reported(
    monkeypatch: pytest.MonkeyPatch, result: Exception | None, expected: bool
) -> None:
    monkeypatch.setattr(login_helper.subprocess, "run", MagicMock(side_effect=result))
    assert login_helper.copy_to_clipboard(TOKEN) is expected


def test_both_languages_cover_the_same_texts() -> None:
    assert texts.TEXTS["de"].keys() == texts.TEXTS["en"].keys()


@pytest.mark.parametrize("language", ["de", "en"])
def test_next_steps_name_the_menu_labels_of_the_integration(language: str) -> None:
    """Reconfigure and new setup are both explained with the real labels."""
    root = Path(__file__).parents[1] / "custom_components" / "onekommafive"
    steps = json.loads((root / "translations" / f"{language}.json").read_text())
    label = steps["config"]["step"]["reconfigure"]["menu_options"][
        "reconfigure_refresh_token"
    ]
    next_steps = texts.TEXTS[language]["next_steps"]
    assert next_steps.count(label) == 2
    assert {"de": "Neu konfigurieren", "en": "Reconfigure"}[language] in next_steps


@pytest.mark.parametrize(
    ("apple_languages", "expected"),
    [
        ('(\n    "de-DE",\n    "en-US"\n)\n', "de"),
        ('(\n    "en-US",\n    "de-DE"\n)\n', "en"),
        ('(\n    "nl-NL"\n)\n', "en"),
    ],
)
def test_mac_language_follows_the_first_ui_language(
    monkeypatch: pytest.MonkeyPatch, apple_languages: str, expected: str
) -> None:
    monkeypatch.setattr(texts.sys, "platform", "darwin")
    monkeypatch.setattr(
        texts.subprocess,
        "run",
        MagicMock(return_value=MagicMock(stdout=apple_languages)),
    )
    assert texts.system_language() == expected


@pytest.mark.parametrize(("langid", "expected"), [(0x0407, "de"), (0x0409, "en")])
def test_windows_language_follows_the_ui_language(
    monkeypatch: pytest.MonkeyPatch, langid: int, expected: str
) -> None:
    windll = MagicMock()
    windll.kernel32.GetUserDefaultUILanguage.return_value = langid
    monkeypatch.setattr(texts.sys, "platform", "win32")
    monkeypatch.setattr(texts.ctypes, "windll", windll, raising=False)
    assert texts.system_language() == expected


def test_english_run_uses_english_texts(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    texts.set_language("en")
    _prepare_run(monkeypatch, login=AsyncMock(return_value=TOKEN))

    assert login_helper.run() == 0
    assert "Log in with refresh token" in capsys.readouterr().out
