import argparse
import io
import json
import subprocess

import httpx
import pytest

from strand_splice.core import capture, config as cfgmod, surface
from strand_splice.core.contract import SpliceResult
from strand_splice.core.strand_client import (
    StrandClient,
    StrandRequestError,
    StrandUnreachableError,
    StrandUpstreamError,
)


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def make_cfg(**kw):
    base = dict(socket_path=None, tcp_url="http://127.0.0.1:8088", api_key=None)
    base.update(kw)
    return cfgmod.Config(**base)


# ---- config ----
def test_socket_explicit_wins(tmp_path):
    env = {"STRAND_SOCKET_PATH": "/x.sock", "XDG_RUNTIME_DIR": str(tmp_path)}
    assert cfgmod.resolve_socket_path(env) == "/x.sock"


def test_socket_xdg_default_only_if_exists(tmp_path):
    env = {"XDG_RUNTIME_DIR": str(tmp_path)}
    assert cfgmod.resolve_socket_path(env) is None
    (tmp_path / "strand").mkdir()
    (tmp_path / "strand" / "strand.sock").write_text("")
    assert cfgmod.resolve_socket_path(env) == str(tmp_path / "strand" / "strand.sock")


def test_tcp_defaults_and_env():
    assert cfgmod.resolve_tcp_url({}) == "http://127.0.0.1:8088"
    assert cfgmod.resolve_tcp_url({"STRAND_HOST": "h", "STRAND_PORT": "1"}) == "http://h:1"


def test_api_key_env_then_file(fake_home):
    p = fake_home / ".config" / "strand"
    p.mkdir(parents=True)
    (p / "config.json").write_text(json.dumps({"api_key": "filekey"}))
    assert cfgmod.load_config({}).api_key == "filekey"
    assert cfgmod.load_config({"STRAND_API_KEY": "envkey"}).api_key == "envkey"


def test_config_tolerates_bad_files(fake_home):
    p = fake_home / ".config" / "strand-splice"
    p.mkdir(parents=True)
    (p / "config.json").write_text("{not json")
    c = cfgmod.load_config({})
    assert c.api_key is None and c.splice == {}


def test_db_uri_read_only():
    assert cfgmod.strand_db_uri().endswith("memory.db?mode=ro")


# ---- client ----
def test_complete_request_shape_and_parse():
    seen = {}

    def handler(req: httpx.Request):
        seen["req"] = req
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}]})

    client = StrandClient(make_cfg(api_key="k"), transport=httpx.MockTransport(handler))
    out = client.complete([{"role": "user", "content": "yo"}], session_id="splice-abc",
                          system_prompt="sys", model="m")
    assert out == "hi"
    req = seen["req"]
    assert req.url.path == "/v1/chat/completions"
    assert req.headers["x-session-id"] == "splice-abc"
    assert req.headers["content-type"] == "application/json"
    assert req.headers["authorization"] == "Bearer k"
    assert "x-strand-allow-private" not in req.headers
    body = json.loads(req.content)
    assert body["stream"] is False and body["model"] == "m"
    assert body["messages"][0] == {"role": "system", "content": "sys"}


@pytest.mark.parametrize(
    "distill,expected", [(False, "false"), (True, "true"), (None, None)]
)
def test_distill_header(distill, expected):
    seen = {}

    def handler(req):
        seen["headers"] = req.headers
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    client = StrandClient(make_cfg(), transport=httpx.MockTransport(handler))
    client.complete([], distill=distill)
    assert seen["headers"].get("x-strand-distill") == expected


def test_distill_header_omitted_by_default():
    seen = {}

    def handler(req):
        seen["headers"] = req.headers
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    StrandClient(make_cfg(), transport=httpx.MockTransport(handler)).complete([])
    assert "x-strand-distill" not in seen["headers"]


def test_default_session_id_prefix():
    seen = {}

    def handler(req):
        seen["sid"] = req.headers["x-session-id"]
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    StrandClient(make_cfg(), transport=httpx.MockTransport(handler)).complete([])
    assert seen["sid"].startswith("splice-")


@pytest.mark.parametrize("status,exc", [(502, StrandUpstreamError), (401, StrandRequestError)])
def test_error_classification(status, exc):
    t = httpx.MockTransport(lambda r: httpx.Response(status, text="boom"))
    with pytest.raises(exc):
        StrandClient(make_cfg(), transport=t).complete([])


def test_malformed_response():
    t = httpx.MockTransport(lambda r: httpx.Response(200, json={"nope": 1}))
    with pytest.raises(StrandUpstreamError):
        StrandClient(make_cfg(), transport=t).complete([])


def test_unreachable_and_health_false():
    def boom(r):
        raise httpx.ConnectError("refused")

    c = StrandClient(make_cfg(), transport=httpx.MockTransport(boom))
    with pytest.raises(StrandUnreachableError):
        c.complete([])
    assert c.health() is False


def test_health_true():
    c = StrandClient(make_cfg(), transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    assert c.health() is True
