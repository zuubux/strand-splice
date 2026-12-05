"""Offline tests for `disabled_splices` and `set_splice_enabled()`."""

import json

import pytest

from strand_splice.core import config as cfgmod


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def _cfg_path(home):
    return home / ".config" / "strand-splice" / "config.json"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_disabled_splices_default_empty(fake_home):
    c = cfgmod.load_config({})
    assert c.disabled_splices == frozenset()
    assert c.is_splice_enabled("pulse")


def test_disabled_splices_loaded_and_normalised(fake_home):
    _write(_cfg_path(fake_home),
           {"disabled_splices": [" Pulse ", "recall", 3, None, "", "  ", ["x"]]})
    c = cfgmod.load_config({})
    assert c.disabled_splices == frozenset({"pulse", "recall"})
    assert not c.is_splice_enabled("PULSE") and c.is_splice_enabled("browse")


@pytest.mark.parametrize("bad", ["pulse", 5, {"a": 1}, None])
def test_disabled_splices_non_list_ignored(fake_home, bad):
    _write(_cfg_path(fake_home), {"disabled_splices": bad})
    assert cfgmod.load_config({}).disabled_splices == frozenset()


def test_set_splice_enabled_persists_and_preserves_keys(fake_home):
    path = _cfg_path(fake_home)
    _write(path, {"model": "own", "max_input_chars": 100, "custom": {"a": 1}})
    c = cfgmod.set_splice_enabled("Pulse", False)
    assert not c.is_splice_enabled("pulse") and c.model == "own"
    assert json.loads(path.read_text()) == {
        "model": "own", "max_input_chars": 100, "custom": {"a": 1},
        "disabled_splices": ["pulse"],
    }
    assert (path.stat().st_mode & 0o777) == 0o600
    assert (path.parent.stat().st_mode & 0o777) == 0o700
    assert cfgmod.load_config({}).disabled_splices == frozenset({"pulse"})
    assert cfgmod.set_splice_enabled("recall", False).disabled_splices == {"pulse", "recall"}
    assert cfgmod.set_splice_enabled("pulse", True).disabled_splices == {"recall"}
    assert json.loads(path.read_text())["disabled_splices"] == ["recall"]
    assert [p.name for p in path.parent.iterdir()] == ["config.json"]  # no temp leftovers


def test_set_splice_enabled_creates_private_dir_and_custom_path(fake_home, tmp_path):
    cfgmod.set_splice_enabled("pulse", False)
    assert (_cfg_path(fake_home).parent.stat().st_mode & 0o777) == 0o700
    other = tmp_path / "x" / "c.json"
    cfgmod.set_splice_enabled("brief", False, path=other)
    assert json.loads(other.read_text()) == {"disabled_splices": ["brief"]}
    with pytest.raises(ValueError):
        cfgmod.set_splice_enabled("  ", False)


def test_set_splice_enabled_recovers_from_corrupt_file(fake_home):
    path = _cfg_path(fake_home)
    path.parent.mkdir(parents=True)
    path.write_text("{nope")
    cfgmod.set_splice_enabled("pulse", False)
    assert json.loads(path.read_text()) == {"disabled_splices": ["pulse"]}
