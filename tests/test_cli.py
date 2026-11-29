import json
import subprocess
import sys
import textwrap

import pytest

from strand_splice import cli
from strand_splice.core.contract import BaseSplice, SpliceResult
from strand_splice.core.strand_client import StrandUnreachableError


class Echo(BaseSplice):
    name = "echo"
    description = "Echo text"

    def configure_parser(self, parser):
        parser.add_argument("--text", default="hi")

    def run(self, args, ctx):
        return SpliceResult(
            text=f"{args.text}|dry={ctx.dry_run}",
            data={"surface": ctx.surface, "model": ctx.config.model},
        )


class Failing(BaseSplice):
    name = "fail"
    description = "Always unreachable"

    def configure_parser(self, parser):
        pass

    def run(self, args, ctx):
        raise StrandUnreachableError("daemon down")


@pytest.fixture(autouse=True)
def fake_home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))


@pytest.fixture
def pkg(tmp_path, monkeypatch):
    root = tmp_path / "fakepkg"
    (root / "good").mkdir(parents=True)
    (root / "_private").mkdir()
    (root / "nosplice").mkdir()
    (root / "broken").mkdir()
    (root / "__init__.py").write_text("")
    body = textwrap.dedent("""
        from strand_splice.core.contract import BaseSplice, SpliceResult
        class Splice(BaseSplice):
            name = "{n}"
            description = "d"
            def configure_parser(self, p): pass
            def run(self, a, c): return SpliceResult(text="x")
    """)
    (root / "good" / "__init__.py").write_text(body.format(n="good"))
    (root / "_private" / "__init__.py").write_text(body.format(n="private"))
    (root / "nosplice" / "__init__.py").write_text("")
    (root / "broken" / "__init__.py").write_text("raise RuntimeError('bad')")
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "fakepkg"
    for m in [m for m in sys.modules if m.startswith("fakepkg")]:
        del sys.modules[m]


def test_discovery_ignores_private_missing_and_broken(pkg, capsys):
    found = cli.discover_splices(pkg)
    assert list(found) == ["good"]
    assert "broken" in capsys.readouterr().err


def test_real_package_discovery_does_not_crash():
    assert isinstance(cli.discover_splices(), dict)


def test_help_lists_global_flags_and_splices(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"], splices={"echo": Echo()})
    assert e.value.code == 0
    out = capsys.readouterr().out
    for token in ("--surface", "--json", "--dry-run", "echo"):
        assert token in out


def test_no_args_prints_help(capsys):
    assert cli.main([], splices={}) == 0
    assert "usage: splice" in capsys.readouterr().out


def test_run_stdout_json_and_flags(capsys):
    rc = cli.main(["--surface", "stdout", "--json", "--dry-run", "echo", "--text", "yo"],
                  splices={"echo": Echo()})
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["text"] == "yo|dry=True" and payload["surface"] == "stdout"


def test_invalid_surface_rejected():
    with pytest.raises(SystemExit) as e:
        cli.main(["--surface", "bogus", "echo"], splices={"echo": Echo()})
    assert e.value.code == 2


def test_strand_error_returns_1(capsys):
    rc = cli.main(["fail"], splices={"fail": Failing()})
    assert rc == 1
    assert "daemon down" in capsys.readouterr().err


def test_global_flags_after_subcommand(capsys):
    rc = cli.main(["echo", "--text", "yo", "--surface", "stdout", "--json", "--dry-run"],
                  splices={"echo": Echo()})
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["text"] == "yo|dry=True" and payload["surface"] == "stdout"


def test_global_flags_before_subcommand_not_clobbered(capsys):
    rc = cli.main(["--surface", "stdout", "--json", "echo"], splices={"echo": Echo()})
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["surface"] == "stdout"


def test_model_flag_overrides_and_strand_config_ignored(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STRAND_SPLICE_MODEL", raising=False)
    d = tmp_path / ".config" / "strand"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"upstream_model": "fallback"}))
    cli.main(["--json", "echo"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] is None
    cli.main(["echo", "--json", "--model", "cli-model"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] == "cli-model"
    cli.main(["--model", "pre", "echo", "--json"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] == "pre"


def test_model_precedence_cli_env_splice_config(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("STRAND_SPLICE_MODEL", raising=False)
    d = tmp_path / ".config" / "strand-splice"
    d.mkdir(parents=True)
    (d / "config.json").write_text(json.dumps({"model": "from-file"}))
    cli.main(["--json", "echo"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] == "from-file"
    monkeypatch.setenv("STRAND_SPLICE_MODEL", "from-env")
    cli.main(["--json", "echo"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] == "from-env"
    cli.main(["--json", "--model", "from-flag", "echo"], splices={"echo": Echo()})
    assert json.loads(capsys.readouterr().out)["model"] == "from-flag"


def test_complete_without_model_omits_model_field(monkeypatch, capsys):
    import httpx

    from strand_splice.core.strand_client import StrandClient

    monkeypatch.delenv("STRAND_SPLICE_MODEL", raising=False)
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    monkeypatch.setattr(
        cli, "StrandClient",
        lambda config: StrandClient(config, transport=httpx.MockTransport(handler)),
    )

    class Calls(BaseSplice):
        name = "calls"
        description = "calls client"

        def configure_parser(self, parser):
            pass

        def run(self, args, ctx):
            return SpliceResult(text=ctx.client.complete([]))

    assert cli.main(["--surface", "stdout", "calls"], splices={"calls": Calls()}) == 0
    assert "model" not in bodies[0]
    assert cli.main(["--surface", "stdout", "--model", "m", "calls"], splices={"calls": Calls()}) == 0
    assert bodies[1]["model"] == "m"


def _fake_notify(monkeypatch):
    from strand_splice.core import surface

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.setattr(surface.shutil, "which", lambda n: "/usr/bin/notify-send")
    calls = []
    monkeypatch.setattr(surface.subprocess, "run",
                        lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    return calls


def test_error_toast_on_notify_surface(monkeypatch, capsys):
    calls = _fake_notify(monkeypatch)
    rc = cli.main(["--surface", "notify", "fail"], splices={"fail": Failing()})
    assert rc == 1
    assert "daemon down" in capsys.readouterr().err
    assert len(calls) == 1
    cmd = calls[0]
    assert "Strand Splice: error" in cmd and "critical" in cmd
    assert cmd[cmd.index("-t") + 1] == "5000" and "--transient" in cmd
    assert not any(a.startswith("--replace-id") for a in cmd)
    assert cmd[-1].startswith("Strand error: daemon down")


def test_error_toast_on_capture_error(monkeypatch, capsys):
    from strand_splice.core.capture import CaptureError

    class Bad(Failing):
        def run(self, args, ctx):
            raise CaptureError("nothing selected")

    calls = _fake_notify(monkeypatch)
    assert cli.main(["--surface", "notify", "fail"], splices={"fail": Bad()}) == 1
    assert "Input error: nothing selected" in calls[0][-1]


def test_no_error_toast_for_stdout_or_json(monkeypatch, capsys):
    calls = _fake_notify(monkeypatch)
    assert cli.main(["--surface", "stdout", "fail"], splices={"fail": Failing()}) == 1
    assert cli.main(["--surface", "notify", "--json", "fail"], splices={"fail": Failing()}) == 1
    assert calls == []
