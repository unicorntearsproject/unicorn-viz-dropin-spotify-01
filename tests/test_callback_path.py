"""Regression test: a stray browser request must not end login (audit P2-3).

Audit: docs/audits/2026-11-27-audio-out-cta-osc-spotify-audit.md.  The only
socket is a loopback listener on an OS-chosen port; nothing leaves the host.
"""
from __future__ import annotations

import http.client
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spotify_controller as sc  # noqa: E402


def _get(port: int, path: str) -> int:
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
    try:
        conn.request('GET', path)
        resp = conn.getresponse()
        resp.read()
        return resp.status
    finally:
        conn.close()


def test_only_the_callback_path_completes_login() -> None:
    server = sc._AuthCaptureServer(('127.0.0.1', 0), '/callback')
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert _get(port, '/favicon.ico') == 404  # nosec B101
        assert not server.auth_event.is_set()  # nosec B101
        assert server.auth_payload == {}  # nosec B101

        assert _get(port, '/callback?code=abc&state=xyz') == 200  # nosec B101
        assert server.auth_event.is_set()  # nosec B101
        assert server.auth_payload['path'] == '/callback'  # nosec B101
        assert server.auth_payload['code'] == 'abc'  # nosec B101
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
