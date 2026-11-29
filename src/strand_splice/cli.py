"""`splice` command line entry point with splice auto-discovery."""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import pkgutil
import sys
from types import ModuleType
from typing import Sequence

from . import __version__
from .core.capture import CaptureError
from .core.config import load_config
from .core.contract import BaseSplice, SpliceContext, SpliceResult
from .core.strand_client import StrandClient, StrandError
from .core.surface import emit, resolve_surface, to_notify


def discover_splices(package: ModuleType | str = "strand_splice.splices") -> dict[str, BaseSplice]:
    """Instantiate `Splice` from every non-underscore subpackage of `package`."""
    pkg = importlib.import_module(package) if isinstance(package, str) else package
    found: dict[str, BaseSplice] = {}
    for info in pkgutil.iter_modules(pkg.__path__):
        if not info.ispkg or info.name.startswith("_"):
            continue
        try:
            mod = importlib.import_module(f"{pkg.__name__}.{info.name}")
        except Exception as exc:  # a broken splice must not break the CLI
            print(f"splice: skipping '{info.name}': {exc}", file=sys.stderr)
            continue
        cls = getattr(mod, "Splice", None)
        if cls is None:
            continue
        inst = cls()
        found[getattr(inst, "name", info.name)] = inst
    return found


def _add_global_flags(parser: argparse.ArgumentParser, *, trailing: bool) -> None:
    """Add global flags. On subparsers (`trailing=True`) defaults are suppressed so
    a flag given before the subcommand is not overwritten by the subparser default."""
    def d(value):
        return argparse.SUPPRESS if trailing else value

    parser.add_argument("--surface", choices=["auto", "notify", "stdout"], default=d("auto"),
                        help="Where to deliver output (default: auto)")
    parser.add_argument("--json", action="store_true", default=d(False), help="Emit JSON on stdout")
    parser.add_argument("--dry-run", action="store_true", default=d(False),
                        help="Do not call Strand; show what would happen")
    parser.add_argument("--model", default=d(None), metavar="NAME",
                        help="Model to request (overrides configured default)")


def build_parser(splices: dict[str, BaseSplice]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="splice", description="Strand Splice: tools on top of Strand.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _add_global_flags(parser, trailing=False)
    sub = parser.add_subparsers(dest="splice_name", metavar="SPLICE",
                                title="splices" if splices else None)
    for name in sorted(splices):
        s = splices[name]
        sp = sub.add_parser(name, help=s.description, description=s.description)
        s.configure_parser(sp)
        _add_global_flags(sp, trailing=True)
    return parser


def main(argv: Sequence[str] | None = None, splices: dict[str, BaseSplice] | None = None) -> int:
    if splices is None:
        splices = discover_splices()
    parser = build_parser(splices)
    args = parser.parse_args(argv)
    if not args.splice_name:
        parser.print_help()
        if not splices:
            print("\n(no splices installed yet; add one under src/strand_splice/splices/)")
        return 0

    config = load_config()
    if args.model:
        config = dataclasses.replace(config, model=args.model)
    ctx = SpliceContext(
        config=config,
        dry_run=args.dry_run,
        json_output=args.json,
        surface=args.surface,
        client_factory=lambda: StrandClient(config),
    )
    try:
        result = splices[args.splice_name].run(args, ctx)
    except CaptureError as exc:
        result = SpliceResult(
            text=f"Input error: {exc}", ok=False, data={"error_code": exc.code}
        )
    except StrandError as exc:
        result = SpliceResult(
            text=f"Strand error: {exc}", ok=False, data={"error_code": exc.code}
        )
    except KeyboardInterrupt:
        return 130
    if not result.ok:
        print(result.text, file=sys.stderr)
        if not args.json and resolve_surface(args.surface, args.json) == "notify":
            # Desktop shortcut (no TTY): errors would otherwise be invisible.
            to_notify(
                SpliceResult(text=result.text, title="Strand Splice: error",
                             urgency="critical", timeout_ms=5000),
                config.notify_replace_id,
            )
        if args.json:
            emit(result, "stdout", True, config.notify_replace_id)
        return 1
    if result.quiet and resolve_surface(args.surface, args.json) == "notify":
        return 0  # splice asked for no notification; stdout/--json still print
    emit(result, args.surface, args.json, config.notify_replace_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
