"""Strand client error types. `code` is the stable `error_code` emitted in `--json`."""

from __future__ import annotations


class StrandError(Exception):
    """Base class for client errors. `code` is the stable `error_code` for `--json`."""

    code: str = "strand_error"


class StrandUnreachableError(StrandError):
    """The Strand daemon could not be contacted (socket missing, refused, timeout)."""

    code = "strand_unreachable"


class StrandUpstreamError(StrandError):
    """Strand answered, but the upstream model/provider failed (5xx / bad payload)."""

    code = "strand_upstream"


class StrandRequestError(StrandError):
    """Strand rejected the request (4xx, e.g. auth)."""

    code = "strand_request"
