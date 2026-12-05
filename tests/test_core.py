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
    base = dict(socket_path=None, tcp_url="http://127.0.0.1:8088", api_key=None, model="test-model")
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


def test_api_key_env_then_splice_config(fake_home):
    _write(fake_home / ".config" / "strand-splice" / "config.json", {"api_key": "filekey"})
    assert cfgmod.load_config({}).api_key == "filekey"
    assert cfgmod.load_config({"STRAND_API_KEY": "envkey"}).api_key == "envkey"


def test_api_key_none_by_default():
    assert cfgmod.load_config({}).api_key is None


def test_strand_internal_config_and_db_helpers_removed():
    assert not hasattr(cfgmod, "strand_db_uri")
    assert not hasattr(cfgmod, "strand_config_path")
    assert not hasattr(cfgmod.Config, "db_uri")


def test_never_reads_strand_config(fake_home, monkeypatch):
    _write(fake_home / ".config" / "strand" / "config.json",
           {"api_key": "leak", "upstream_model": "up", "model": "plain"})
    opened = []
    real = cfgmod.Path.read_text

    def spy(self, *a, **kw):
        opened.append(str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(cfgmod.Path, "read_text", spy)
    c = cfgmod.load_config({})
    assert c.api_key is None and c.model is None
    assert not any("/.config/strand/" in p for p in opened)


def test_config_tolerates_bad_files(fake_home):
    p = fake_home / ".config" / "strand-splice"
    p.mkdir(parents=True)
    (p / "config.json").write_text("{not json")
    c = cfgmod.load_config({})
    assert c.api_key is None and c.splice == {}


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


# ---- model resolution ----
def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def test_model_precedence(fake_home):
    _write(fake_home / ".config" / "strand" / "config.json", {"upstream_model": "up"})
    assert cfgmod.load_config({}).model is None
    _write(fake_home / ".config" / "strand-splice" / "config.json", {"model": "own"})
    assert cfgmod.load_config({}).model == "own"
    assert cfgmod.load_config({"STRAND_SPLICE_MODEL": "env"}).model == "env"


def test_model_none_when_unconfigured():
    assert cfgmod.load_config({}).model is None


def test_complete_uses_config_model_and_override():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    c = StrandClient(make_cfg(model="cfg"), transport=httpx.MockTransport(handler))
    c.complete([])
    c.complete([], model="override")
    assert [b["model"] for b in bodies] == ["cfg", "override"]


def test_complete_omits_model_when_no_override():
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})

    c = StrandClient(make_cfg(model=None), transport=httpx.MockTransport(handler))
    assert c.complete([]) == "x"
    assert "model" not in bodies[0]


# ---- probe ----
def test_probe_request_shape_and_parse():
    seen = {}

    def handler(req):
        seen["req"] = req
        return httpx.Response(200, json={"matches": [{"name": "M3"}], "count": 1})

    c = StrandClient(make_cfg(api_key="k"), transport=httpx.MockTransport(handler))
    assert c.probe("bolt", limit=3) == {"matches": [{"name": "M3"}], "count": 1}
    req = seen["req"]
    assert req.method == "POST" and req.url.path == "/v1/memory/probe"
    assert json.loads(req.content) == {"query": "bolt", "limit": 3}
    assert req.headers["content-type"] == "application/json"
    assert req.headers["authorization"] == "Bearer k"
    assert "x-strand-allow-private" not in req.headers


def test_probe_default_limit_and_no_auth():
    seen = {}

    def handler(req):
        seen["req"] = req
        return httpx.Response(200, json={"matches": [], "count": 0})

    StrandClient(make_cfg(), transport=httpx.MockTransport(handler)).probe("q")
    assert json.loads(seen["req"].content)["limit"] == 5
    assert "authorization" not in seen["req"].headers


@pytest.mark.parametrize("status,exc", [(502, StrandUpstreamError), (401, StrandRequestError)])
def test_probe_error_classification(status, exc):
    t = httpx.MockTransport(lambda r: httpx.Response(status, text="boom"))
    with pytest.raises(exc):
        StrandClient(make_cfg(), transport=t).probe("q")


def test_probe_unreachable():
    def boom(r):
        raise httpx.ConnectError("refused")

    with pytest.raises(StrandUnreachableError):
        StrandClient(make_cfg(), transport=httpx.MockTransport(boom)).probe("q")


def test_probe_malformed_body():
    t = httpx.MockTransport(lambda r: httpx.Response(200, text="not json"))
    with pytest.raises(StrandUpstreamError):
        StrandClient(make_cfg(), transport=t).probe("q")
    t = httpx.MockTransport(lambda r: httpx.Response(200, json=[1]))
    with pytest.raises(StrandUpstreamError):
        StrandClient(make_cfg(), transport=t).probe("q")


# ---- stdout-only delivery ----
def test_emit_always_stdout(capsys):
    for surf in ("auto", "stdout", "notify"):
        assert surface.emit(SpliceResult(text="b", title="T"), surf) == "stdout"
        assert surface.resolve_surface(surf) == "stdout"
    assert capsys.readouterr().out == "b\n" * 3


def test_surface_has_no_notify_plumbing():
    for name in ("to_notify", "build_notify_command", "notify_available", "subprocess", "shutil"):
        assert not hasattr(surface, name)


def test_spliceresult_has_no_notification_hints():
    r = SpliceResult(text="x")
    for name in ("timeout_ms", "transient", "urgency", "icon"):
        assert not hasattr(r, name)
    assert r.quiet is False


# ---- capture guardrails / config ----
def test_capture_clamps_and_collapses():
    text = "a   \n\n\n\n\nb \t\n" + "x" * 100
    out = capture.capture(argparse.Namespace(text=text), max_chars=20).text
    assert out.startswith("a\n\nb\n") and len(out) <= 20
    assert "   " not in out and "\n\n\n" not in out


def test_capture_default_max_chars():
    out = capture.capture(argparse.Namespace(text="y" * 9000)).text
    assert len(out) == 4000


def test_config_max_input_chars(fake_home):
    assert cfgmod.load_config({}).max_input_chars == 4000
    assert not hasattr(cfgmod.load_config({}), "notify_replace_id")
    _write(fake_home / ".config" / "strand-splice" / "config.json", {"max_input_chars": 100})
    assert cfgmod.load_config({}).max_input_chars == 100
    _write(fake_home / ".config" / "strand-splice" / "config.json", {"max_input_chars": "big"})
    assert cfgmod.load_config({}).max_input_chars == 4000
