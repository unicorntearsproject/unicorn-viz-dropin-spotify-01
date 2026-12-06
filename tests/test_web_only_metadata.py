"""Regression tests: web-only mode fills now-playing fields (audit P2-1).

Audit: docs/audits/2026-11-27-audio-out-cta-osc-spotify-audit.md.  Without
playerctl (Windows) the ``GET /me/player`` payload was stored but never
copied into title/artist/state.  Payloads here are made up and use only the
fields verified against Spotify's reference: ``is_playing``, ``progress_ms``,
``currently_playing_type`` and the track's ``id``, ``name``,
``artists[].name``, ``album.name``, ``duration_ms``.  ``_api_get`` is
stubbed, so nothing reaches the network.
"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spotify_controller as sc  # noqa: E402
from tests.conftest import MockApp  # noqa: E402


def _track(track_id: str, name: str, artists: list[str], *, playing: bool = True,
           progress_ms: int | None = 45_000) -> dict[str, Any]:
    return {
        'is_playing': playing,
        'progress_ms': progress_ms,
        'currently_playing_type': 'track',
        'item': {
            'id': track_id,
            'name': name,
            'artists': [{'name': a} for a in artists],
            'album': {'name': 'Made-up Album'},
            'duration_ms': 180_000,
        },
    }


def _make(mock_app: MockApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
          *, local: bool = False) -> sc.SpotifyController:
    monkeypatch.setattr(sc.sys, 'platform', 'linux')
    monkeypatch.setattr(sc.shutil, 'which', lambda _n: '/usr/bin/playerctl')
    c = sc.SpotifyController(mock_app, {
        'enabled': local,
        'web_api': {
            'enabled': True,
            'client_id': 'made-up-client',
            'token_store': str(tmp_path / 'spotify-token.json'),
            'resolve_playlist_context': False,
        },
    })
    assert c._local_enabled is local
    return c


def _feed(c: sc.SpotifyController, payload: dict[str, Any] | None) -> None:
    c._api_get = lambda *_a, **_k: payload  # type: ignore[method-assign]
    c._refresh_remote_state(do_queue=False, do_playlist_context=False)


@pytest.fixture
def web(mock_app: MockApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sc.SpotifyController:
    return _make(mock_app, tmp_path, monkeypatch)


def test_track_fills_title_artist_and_state(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Made-up Song', ['Artist A']))
    snap = web.snapshot()
    assert snap['title'] == 'Made-up Song'
    assert snap['artist'] == 'Artist A'
    assert snap['album'] == 'Made-up Album'
    assert snap['available'] is True
    assert snap['is_playing'] is True
    assert snap['status'] == 'playing'
    assert snap['track_id'] == 'spotify:track:abc123'
    assert snap['duration_s'] == pytest.approx(180.0)
    assert snap['position_s'] == pytest.approx(45.0)
    assert snap['change_counter'] == 1


def test_two_artists_are_joined(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Duet', ['Artist A', 'Artist B']))
    assert web.snapshot()['artist'] == 'Artist A, Artist B'


def test_null_item_gives_no_title_without_error(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Made-up Song', ['Artist A']))
    _feed(web, {'is_playing': True, 'progress_ms': None,
                'currently_playing_type': 'unknown', 'item': None})
    snap = web.snapshot()
    assert snap['title'] == ''
    assert snap['artist'] == ''
    assert snap['change_counter'] == 1          # clearing is not a new track


def test_ad_type_gives_no_title_and_keeps_previous_track(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Song One', ['Artist A']))
    # An ad: even if an item object were present it must not be read as a track.
    _feed(web, {'is_playing': True, 'progress_ms': 1000,
                'currently_playing_type': 'ad',
                'item': {'id': 'x', 'name': 'Advert', 'artists': []}})
    snap = web.snapshot()
    assert snap['title'] == ''
    assert snap['artist'] == ''
    assert snap['is_playing'] is True

    _feed(web, _track('def456', 'Song Two', ['Artist B']))
    snap = web.snapshot()
    assert snap['title'] == 'Song Two'
    assert snap['previous_title'] == 'Song One'  # the ad did not displace it
    assert snap['change_counter'] == 2


def test_track_change_updates_previous_and_counter(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Song One', ['Artist A']))
    _feed(web, _track('abc123', 'Song One', ['Artist A'], progress_ms=90_000))
    assert web.snapshot()['change_counter'] == 1   # same track: no change
    _feed(web, _track('def456', 'Song Two', ['Artist B'], playing=False))
    snap = web.snapshot()
    assert snap['change_counter'] == 2
    assert snap['previous_title'] == 'Song One'
    assert snap['previous_artist'] == 'Artist A'
    assert snap['status'] == 'paused'
    assert snap['is_playing'] is False


def test_no_active_device_is_unavailable(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Song One', ['Artist A']))
    _feed(web, {})                                  # 204 No Content
    snap = web.snapshot()
    assert snap['available'] is False
    assert snap['is_playing'] is False
    assert snap['status'] == 'stopped'


def test_failed_request_leaves_fields_unchanged(web: sc.SpotifyController) -> None:
    _feed(web, _track('abc123', 'Song One', ['Artist A']))
    _feed(web, None)                                # _api_get error
    assert web.snapshot()['title'] == 'Song One'


def test_banner_promotes_in_web_only_mode(
    web: sc.SpotifyController, monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [1000.0]
    monkeypatch.setattr(sc.time, 'monotonic', lambda: clock[0])
    web._update_web_api = lambda: None  # type: ignore[method-assign]
    _feed(web, _track('abc123', 'Song One', ['Artist A']))
    web.update(0.016, None)
    assert web.snapshot()['banner_change_counter'] == 0   # still in the delay
    clock[0] += web._now_playing_banner_delay_s + 0.1
    web.update(0.016, None)
    assert web.snapshot()['banner_change_counter'] == 1


def test_playerctl_mode_ignores_web_payload_for_track_fields(
    mock_app: MockApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    c = _make(mock_app, tmp_path, monkeypatch, local=True)
    _feed(c, _track('abc123', 'Web Song', ['Web Artist']))
    snap = c.snapshot()
    assert snap['title'] == ''
    assert snap['artist'] == ''
    assert snap['change_counter'] == 0
    assert snap['playback']['item']['name'] == 'Web Song'  # still kept as context
