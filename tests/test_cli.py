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


def test_error_goes_to_stderr_only_no_desktop_toast(monkeypatch, capsys):
    def no_spawn(*a, **k):
        raise AssertionError("no subprocess may be spawned for errors")

    monkeypatch.setattr(subprocess, "run", no_spawn)
    monkeypatch.setattr(subprocess, "Popen", no_spawn)
    assert cli.main(["fail"], splices={"fail": Failing()}) == 1
    cap = capsys.readouterr()
    assert "Strand error: daemon down" in cap.err and cap.out == ""


def test_capture_error_goes_to_stderr(capsys):
    from strand_splice.core.capture import CaptureError

    class Bad(Failing):
        def run(self, args, ctx):
            raise CaptureError("nothing selected")

    assert cli.main(["fail"], splices={"fail": Bad()}) == 1
    assert "Input error: nothing selected" in capsys.readouterr().err


def test_json_error_still_prints_json(capsys):
    assert cli.main(["--json", "fail"], splices={"fail": Failing()}) == 1
    cap = capsys.readouterr()
    payload = json.loads(cap.out)
    assert payload["ok"] is False and payload["error_code"] == "strand_unreachable"


def test_surface_notify_is_deprecated_alias_for_stdout(capsys):
    assert cli.main(["--surface", "notify", "--json", "echo"], splices={"echo": Echo()}) == 0
    cap = capsys.readouterr()
    assert json.loads(cap.out)["surface"] == "stdout"
    assert "deprecated" in cap.err


def test_auto_surface_prints_to_stdout_without_tty(monkeypatch, capsys):
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    assert cli.main(["echo", "--text", "yo"], splices={"echo": Echo()}) == 0
    assert capsys.readouterr().out == "yo|dry=False\n"


def test_quiet_suppresses_prose_but_not_json(capsys):
    class Quiet(Echo):
        def run(self, args, ctx):
            return SpliceResult(text="hush", quiet=True, data={"k": 1})

    assert cli.main(["echo"], splices={"echo": Quiet()}) == 0
    assert capsys.readouterr().out == ""
    assert cli.main(["--json", "echo"], splices={"echo": Quiet()}) == 0
    assert json.loads(capsys.readouterr().out)["text"] == "hush"


# ---- splice list / disabled_splices ----
def _disable(*names):
    from strand_splice.core.config import set_splice_enabled

    for n in names:
        set_splice_enabled(n, False)


def test_splice_list_prose(capsys):
    _disable("fail")
    rc = cli.main(["list"], splices={"echo": Echo(), "fail": Failing()})
    assert rc == 0
    assert capsys.readouterr().out.splitlines() == ["echo  read  active", "fail  read  disabled"]


def test_splice_list_json(capsys):
    _disable("fail")
    rc = cli.main(["--json", "list"], splices={"echo": Echo(), "fail": Failing()})
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ok"] is True and payload["title"] == "Strand: list"
    assert payload["splices"] == [
        {"name": "echo", "intent": "read", "enabled": True, "toggleable": True},
        {"name": "fail", "intent": "read", "enabled": False, "toggleable": True},
    ]
    assert "echo" in payload["text"]
    assert cli.main(["list", "--json"], splices={"echo": Echo()}) == 0
    assert json.loads(capsys.readouterr().out)["splices"][0]["name"] == "echo"


def test_splice_list_empty(capsys):
    assert cli.main(["list"], splices={}) == 0
    assert "no splices" in capsys.readouterr().out


def test_splice_named_list_is_reserved():
    class Listy(Echo):
        name = "list"

    with pytest.raises(ValueError):
        cli.build_parser({"list": Listy()})


def test_disabled_splice_fails_before_running(capsys):
    calls = []

    class Spy(Echo):
        def run(self, args, ctx):
            calls.append(1)
            return super().run(args, ctx)

    _disable("echo")
    rc = cli.main(["echo"], splices={"echo": Spy()})
    assert rc == 1 and calls == []
    assert "disabled" in capsys.readouterr().err


def test_disabled_splice_json_error_code(capsys):
    _disable("echo")
    rc = cli.main(["--json", "echo"], splices={"echo": Echo()})
    assert rc == 1
    out = capsys.readouterr()
    assert "disabled" in out.err
    payload = json.loads(out.out)
    assert payload["ok"] is False and payload["error_code"] == "splice_disabled"


def test_other_splices_run_when_one_is_disabled(capsys):
    _disable("fail")
    assert cli.main(["echo"], splices={"echo": Echo(), "fail": Failing()}) == 0
    assert "hi|dry=False" in capsys.readouterr().out
