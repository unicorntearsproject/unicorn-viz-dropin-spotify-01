"""Read-only install prefix: the Spotify token store (tools audit A-P2-13).

An rpm/deb prefix or an all-users Windows install is not writable by a normal
user, so the default ``runtime/spotify-token.json`` could not be saved and
every launch asked to authorize again.  A relative ``token_store`` now
follows core's ``resolve_writable_path``: exactly today's path on a writable
root, core's per-user state folder otherwise; an absolute one is the
operator's and never moves.  The save itself (owner-only mode) is unchanged.
The fake prefix is a 0555 directory under pytest's basetemp (the module's
``__file__`` is pointed inside it); the per-user folder is pointed there
through ``XDG_STATE_HOME``.  Token values are made up; no network.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import spotify_controller as sc  # noqa: E402

from unicornviz import paths as core_paths  # noqa: E402

_DEFAULT = 'runtime/spotify-token.json'


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / 'state'
    monkeypatch.setenv('XDG_STATE_HOME', str(state))
    monkeypatch.setattr(sys, 'platform', 'linux')
    return state / 'unicorn-viz'


def _point_roots(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    """Make both the drop-in (``parents[2]`` of its file) and core see *root*."""
    monkeypatch.setattr(sc, '__file__',
                        str(root / 'drop-ins' / 'spotify-01' / 'spotify_controller.py'))
    monkeypatch.setattr(core_paths, 'APP_ROOT', root)


@pytest.fixture
def writable_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state_home: Path):
    root = tmp_path / 'checkout'
    root.mkdir()
    _point_roots(monkeypatch, root)
    return root, state_home


@pytest.fixture
def read_only_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, state_home: Path):
    if os.name != 'posix' or os.geteuid() == 0:
        pytest.skip('needs POSIX permissions and a non-root user')
    prefix = tmp_path / 'opt-unicorn-viz'
    prefix.mkdir()
    prefix.chmod(0o555)
    _point_roots(monkeypatch, prefix)
    yield prefix, state_home
    prefix.chmod(0o755)


def _bare() -> sc.SpotifyController:
    return sc.SpotifyController.__new__(sc.SpotifyController)


def test_real_checkout_default_is_unchanged() -> None:
    expected = Path(sc.__file__).resolve().parents[2] / _DEFAULT
    assert _bare()._resolve_token_path('') == expected


def test_writable_root_resolves_exactly_as_before(writable_root) -> None:
    root, state = writable_root
    assert str(_bare()._resolve_token_path(_DEFAULT)) == str(root / _DEFAULT)
    assert str(_bare()._resolve_token_path(None)) == str(root / _DEFAULT)
    assert not (root / 'runtime').exists()     # resolving creates nothing
    assert not state.exists()


def test_read_only_root_saves_token_owner_only_under_user_dir(read_only_root) -> None:
    prefix, state = read_only_root
    c = _bare()
    c._token_store = c._resolve_token_path(_DEFAULT)
    assert c._token_store == state / _DEFAULT
    assert not state.exists()                  # nothing created early
    c._token = {'refresh_token': 'made-up-test-value'}
    c._save_token_store()
    assert stat.S_IMODE(c._token_store.stat().st_mode) == 0o600
    assert not (prefix / 'runtime').exists()


def test_absolute_token_store_is_never_redirected(read_only_root) -> None:
    prefix, _state = read_only_root
    pinned = prefix / 'mine' / 'token.json'
    assert _bare()._resolve_token_path(str(pinned)) == pinned


def test_older_core_without_helper_keeps_todays_path(read_only_root,
                                                     monkeypatch) -> None:
    prefix, _state = read_only_root
    monkeypatch.delattr(core_paths, 'resolve_writable_path')
    assert _bare()._resolve_token_path(_DEFAULT) == prefix / _DEFAULT
