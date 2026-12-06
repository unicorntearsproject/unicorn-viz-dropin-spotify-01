"""Regression tests: revoked login (audit P2-2) and busy callback port (P2-3).

Audit: docs/audits/2026-11-27-audio-out-cta-osc-spotify-audit.md.  No test
here reaches the network: ``urlopen`` is replaced with a fake that routes by
URL, poll threads are replaced with a recorder, and the only socket is a
loopback listener the test binds itself to occupy a port.  Tokens are made up
and the token store lives in pytest's tmp dir.
"""
from __future__ import annotations

import io
import json
import socket
import sys
import threading
import time
import urllib.error
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spotify_controller as sc  # noqa: E402
from tests.conftest import MockApp  # noqa: E402

_TOKEN_URL_PREFIX = 'https://accounts.spotify.com/'


def _http_error(url: str, code: int, retry_after: str | None = None) -> urllib.error.HTTPError:
    headers = Message()
    if retry_after is not None:
        headers['Retry-After'] = retry_after
    return urllib.error.HTTPError(url, code, 'fake', headers, io.BytesIO(b''))


class _Resp:
    """Minimal stand-in for the urlopen context-manager response."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self.status = 200
        self._body = json.dumps(payload).encode('utf-8')

    def __enter__(self) -> '_Resp':
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def read(self) -> bytes:
        return self._body


class _FakeHTTP:
    """Route fake responses: ``api`` for the Web API, ``token`` for the
    token endpoint.  Each entry is an int (HTTP error code) or a dict
    (JSON body).  The last entry repeats."""

    def __init__(self, api: list[Any], token: list[Any]) -> None:
        self.api = list(api)
        self.token = list(token)
        self.api_calls: list[str] = []
        self.token_calls = 0

    def _next(self, queue: list[Any], url: str) -> Any:
        item = queue[0] if len(queue) == 1 else queue.pop(0)
        if isinstance(item, int):
            raise _http_error(url, item, '3' if item == 429 else None)
        return _Resp(item)

    def __call__(self, request: Any, timeout: float = 0.0) -> _Resp:  # noqa: ARG002
        url = request.full_url
        if url.startswith(_TOKEN_URL_PREFIX):
            self.token_calls += 1
            return self._next(self.token, url)
        self.api_calls.append(url)
        return self._next(self.api, url)


@pytest.fixture
def ctrl(mock_app: MockApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sc.SpotifyController:
    """A web-only controller with a valid-looking made-up token on disk."""
    store = tmp_path / 'spotify-token.json'
    store.write_text(json.dumps({
        'access_token': 'fake-access',
        'refresh_token': 'fake-refresh',
        'expires_at': time.time() + 3600.0,
    }), encoding='utf-8')
    monkeypatch.setattr(sc.sys, 'platform', 'linux')
    c = sc.SpotifyController(mock_app, {
        'web_api': {
            'enabled': True,
            'client_id': 'made-up-client',
            'token_store': str(store),
        },
    })
    assert c._auth_ready is True
    return c


@pytest.fixture
def threads(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record poll-thread launches instead of starting real threads."""
    started: list[dict[str, Any]] = []

    class _Thread:
        def __init__(self, **kwargs: Any) -> None:
            self._kwargs = kwargs

        def start(self) -> None:
            started.append(self._kwargs)

    # Swap only the controller module's view of `threading`, never the
    # process-wide module.
    monkeypatch.setattr(sc, 'threading', SimpleNamespace(
        Thread=_Thread, Lock=threading.Lock, Event=threading.Event,
    ))
    return started


def _poll(c: sc.SpotifyController) -> None:
    c._poll_worker(do_queue=False, do_playlist_context=False)


# -- P2-2: revoked login -----------------------------------------------------


def test_revoked_refresh_token_enters_needs_login_and_stops_polling(
    ctrl: sc.SpotifyController, threads: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHTTP(api=[401], token=[400])
    monkeypatch.setattr(sc.urllib.request, 'urlopen', fake)

    _poll(ctrl)

    snap = ctrl.snapshot()
    assert fake.token_calls == 1          # exactly one refresh after the 401
    assert snap['needs_auth'] is True
    assert snap['auth_ready'] is False
    assert snap['auth_status'] == 'needs_auth'
    assert snap['last_error'] == 'token_refresh_rejected:400'

    calls_before = len(fake.api_calls)
    for _ in range(3):
        _poll(ctrl)
        ctrl._web_last_poll_t = -1e9      # make every update() due
        ctrl.update(0.016, None)
    assert len(fake.api_calls) == calls_before
    assert fake.token_calls == 1
    assert threads == []                  # update() no longer schedules polls


def test_repeated_401_after_successful_refresh_enters_needs_login(
    ctrl: sc.SpotifyController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHTTP(
        api=[401],
        token=[{'access_token': 'fake-access-2', 'expires_in': 3600}],
    )
    monkeypatch.setattr(sc.urllib.request, 'urlopen', fake)

    _poll(ctrl)                           # 401 -> refresh succeeds
    assert ctrl.snapshot()['needs_auth'] is False
    assert fake.token_calls == 1

    _poll(ctrl)                           # new token refused too
    snap = ctrl.snapshot()
    assert snap['needs_auth'] is True
    assert snap['last_error'] == 'token_rejected_after_refresh'
    assert fake.token_calls == 1          # no second refresh

    _poll(ctrl)
    assert fake.token_calls == 1


def test_success_after_refresh_clears_the_one_refresh_guard(
    ctrl: sc.SpotifyController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHTTP(
        api=[401, {'id': 'me'}, {}, 401],
        token=[{'access_token': 'fake-access-2', 'expires_in': 3600}],
    )
    monkeypatch.setattr(sc.urllib.request, 'urlopen', fake)

    _poll(ctrl)                           # 401 -> refresh ok
    _poll(ctrl)                           # /me ok, /me/player ok
    assert ctrl.snapshot()['needs_auth'] is False
    ctrl._display_name = 'me'
    _poll(ctrl)                           # a later, unrelated 401
    assert fake.token_calls == 2          # earns its own refresh
    assert ctrl.snapshot()['needs_auth'] is False


def test_transient_refresh_failure_does_not_require_login(
    ctrl: sc.SpotifyController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHTTP(api=[401], token=[503])
    monkeypatch.setattr(sc.urllib.request, 'urlopen', fake)

    _poll(ctrl)
    assert ctrl._reauth_required is False
    assert ctrl._auth_status == 'refresh_failed'


def test_token_endpoint_429_honors_retry_after(
    ctrl: sc.SpotifyController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeHTTP(api=[401], token=[429])
    monkeypatch.setattr(sc.urllib.request, 'urlopen', fake)

    _poll(ctrl)
    remaining = ctrl._rate_limited_until - time.time()
    assert 1.0 < remaining <= 3.5         # fake sends Retry-After: 3
    assert ctrl._reauth_required is False

    _poll(ctrl)                           # inside the window: no requests
    assert fake.token_calls == 1
    assert len(fake.api_calls) == 1


def test_login_from_needs_login_state_resumes_polling(
    ctrl: sc.SpotifyController, threads: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sc.urllib.request, 'urlopen', _FakeHTTP(api=[401], token=[400]))
    _poll(ctrl)
    assert ctrl.snapshot()['needs_auth'] is True

    monkeypatch.setattr(sc.urllib.request, 'urlopen', _FakeHTTP(
        api=[{}], token=[{'access_token': 'fake-new', 'refresh_token': 'fake-r2',
                          'expires_in': 3600}],
    ))
    assert ctrl._exchange_code_for_token('fake-code') is True

    snap = ctrl.snapshot()
    assert snap['needs_auth'] is False
    assert snap['auth_ready'] is True
    ctrl._web_last_poll_t = -1e9
    ctrl.update(0.016, None)
    assert len(threads) == 1              # polling scheduled again


# -- P2-3: busy callback port ------------------------------------------------


@pytest.fixture
def busy_port() -> Any:
    """Occupy a loopback port with a plain listening socket (no SO_REUSEADDR
    tricks needed: Linux refuses a second bind on a listening port)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(('127.0.0.1', 0))
    sock.listen(1)
    try:
        yield sock.getsockname()[1]
    finally:
        sock.close()


def _port_ctrl(mock_app: MockApp, tmp_path: Path, port: int,
               monkeypatch: pytest.MonkeyPatch) -> sc.SpotifyController:
    monkeypatch.setattr(sc.sys, 'platform', 'linux')
    return sc.SpotifyController(mock_app, {
        'web_api': {
            'enabled': True,
            'client_id': 'made-up-client',
            'redirect_uri': f'http://127.0.0.1:{port}/callback',
            'token_store': str(tmp_path / 'spotify-token.json'),
        },
    })


def test_begin_auth_async_reports_busy_port_and_starts_nothing(
    mock_app: MockApp, tmp_path: Path, busy_port: int,
    threads: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(sc.webbrowser, 'open', lambda *a, **k: opened.append('x'))
    c = _port_ctrl(mock_app, tmp_path, busy_port, monkeypatch)

    msg = c.begin_auth_async(timeout_s=1.0)

    assert msg.startswith('Spotify login failed')
    assert f'port {busy_port}' in msg
    assert 'in use' in msg
    assert c._auth_status == 'auth_port_busy'
    assert f'port {busy_port}' in c.snapshot()['last_error']
    assert threads == []                  # no worker, no server thread
    assert opened == []                   # browser never opened
    assert c._auth_thread is None         # a retry is not "in progress"


def test_begin_auth_busy_port_returns_false_without_raising(
    mock_app: MockApp, tmp_path: Path, busy_port: int,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(sc.webbrowser, 'open', lambda *a, **k: opened.append('x'))
    c = _port_ctrl(mock_app, tmp_path, busy_port, monkeypatch)

    assert c.begin_auth(timeout_s=1.0, open_browser=True) is False
    assert c._auth_status == 'auth_port_busy'
    assert opened == []


def test_begin_auth_async_free_port_starts_worker(
    mock_app: MockApp, tmp_path: Path, threads: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(('127.0.0.1', 0))
    free_port = probe.getsockname()[1]
    probe.close()
    c = _port_ctrl(mock_app, tmp_path, free_port, monkeypatch)

    assert c.begin_auth_async(timeout_s=1.0) == 'Spotify auth started'
    assert len(threads) == 1
    assert threads[0]['name'] == 'spotify-auth'
