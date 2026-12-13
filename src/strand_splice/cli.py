"""`splice` command line entry point with splice auto-discovery."""

from __future__ import annotations

import argparse
import dataclasses
import importlib
import logging
import pkgutil
import sys
from types import ModuleType
from typing import Sequence

from . import __version__
from .core.capture import CaptureError
from .core.config import load_config
from .core.contract import BaseSplice, SpliceContext, SpliceResult
from .core.strand_client import StrandClient, StrandError
from .core.surface import emit

logger = logging.getLogger(__name__)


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
        try:
            inst = cls()
        except Exception as exc:  # one broken splice must not hide the rest
            logger.warning("splice: skipping '%s': %s", info.name, exc)
            continue
        found[getattr(inst, "name", info.name)] = inst
    return found


def _add_global_flags(parser: argparse.ArgumentParser, *, trailing: bool) -> None:
    """Add global flags. On subparsers (`trailing=True`) defaults are suppressed so
    a flag given before the subcommand is not overwritten by the subparser default."""
    def d(value):
        return argparse.SUPPRESS if trailing else value

    parser.add_argument("--surface", choices=["auto", "stdout", "notify"], default=d("auto"),
                        help="Where to deliver output: auto and stdout both print to stdout "
                             "(default: auto); 'notify' is deprecated and behaves like stdout")
    parser.add_argument("--json", action="store_true", default=d(False), help="Emit JSON on stdout")
    parser.add_argument("--dry-run", action="store_true", default=d(False),
                        help="Do not call Strand; show what would happen")
    parser.add_argument("--model", default=d(None), metavar="NAME",
                        help="Model to request (overrides configured default)")


LIST_COMMAND = "list"  # reserved subcommand: `splice list`


def _inventory(splices: dict[str, BaseSplice], config) -> SpliceResult:
    rows = [
        {"name": n, "intent": getattr(splices[n], "intent", "read"),
         "enabled": config.is_splice_enabled(n),
         "toggleable": bool(getattr(splices[n], "toggleable", True))}
        for n in sorted(splices)
    ]
    lines = [
        f"{r['name']}  {r['intent']}  {'active' if r['enabled'] else 'disabled'}" for r in rows
    ] or ["(no splices installed)"]
    return SpliceResult(text="\n".join(lines), title="Strand: list", data={"splices": rows})


def build_parser(splices: dict[str, BaseSplice]) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="splice", description="Strand Splice: tools on top of Strand.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    _add_global_flags(parser, trailing=False)
    sub = parser.add_subparsers(dest="splice_name", metavar="SPLICE",
                                title="splices" if splices else None)
    if LIST_COMMAND in splices:
        raise ValueError(f"'{LIST_COMMAND}' is a reserved subcommand and cannot be a splice name")
    lp = sub.add_parser(LIST_COMMAND, help="List discovered splices and whether they are enabled",
                        description="List discovered splices with intent and status.")
    _add_global_flags(lp, trailing=True)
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

    if args.surface == "notify":
        print("splice: --surface notify is deprecated (desktop notifications belong to "
              "the Bridge/HUD); delivering to stdout", file=sys.stderr)
        args.surface = "stdout"

    config = load_config()
    if args.model:
        config = dataclasses.replace(config, model=args.model)
    shared: list[StrandClient] = []

    def client_factory() -> StrandClient:
        if not shared:
            shared.append(StrandClient(config))
        return shared[0]

    ctx = SpliceContext(
        config=config,
        dry_run=args.dry_run,
        json_output=args.json,
        surface=args.surface,
        client_factory=client_factory,
    )
    try:
        if args.splice_name == LIST_COMMAND:
            result = _inventory(splices, config)
        else:
            if not config.is_splice_enabled(args.splice_name):
                raise CaptureError(
                    f"splice '{args.splice_name}' is disabled (see disabled_splices)",
                    code="splice_disabled",
                )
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
    finally:
        for client in shared:
            client.close()
    if not result.ok:
        print(result.text, file=sys.stderr)
        if args.json:
            emit(result, "stdout", True)
        return 1
    if result.quiet and not args.json:
        return 0  # splice asked for no prose output; --json still prints
    emit(result, args.surface, args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
