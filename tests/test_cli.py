import json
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
        return SpliceResult(text=f"{args.text}|dry={ctx.dry_run}", data={"surface": ctx.surface})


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
