"""The token file is written atomically and owner-only (found 2026-12-06).

Made-up token values; the store lives in pytest's tmp dir.
"""
from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spotify_controller as sc  # noqa: E402
from tests.conftest import MockApp  # noqa: E402


def _controller(tmp_path: Path) -> sc.SpotifyController:
    cfg = {'web_api': {'enabled': True, 'client_id': 'made_up',
                       'token_store': str(tmp_path / 'token.json')}}
    with patch('sys.platform', 'linux'):
        return sc.SpotifyController(MockApp(), cfg)


def test_a_failed_write_keeps_the_old_token_and_leaves_no_temp_file(tmp_path: Path) -> None:
    ctl = _controller(tmp_path)
    ctl._token = {'refresh_token': 'old'}
    ctl._save_token_store()
    ctl._token = {'refresh_token': object()}      # not JSON-serializable
    with pytest.raises(TypeError):
        ctl._save_token_store()
    assert json.loads(ctl._token_store.read_text()) == {'refresh_token': 'old'}
    assert [p.name for p in tmp_path.iterdir()] == ['token.json']


@pytest.mark.skipif(os.name == 'nt', reason='POSIX file modes')
def test_the_token_file_is_owner_only(tmp_path: Path) -> None:
    ctl = _controller(tmp_path)
    ctl._token = {'refresh_token': 'made_up'}
    old = os.umask(0)
    try:
        ctl._save_token_store()
    finally:
        os.umask(old)
    assert stat.S_IMODE(ctl._token_store.stat().st_mode) == 0o600
