"""HTTP client for the local Strand daemon (UDS first, TCP fallback)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from .config import Config

BASE_URL = "http://strand"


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


@dataclass(frozen=True)
class ProbeMatch:
    """One normalised `/v1/memory/probe` match."""

    id: int | str | None
    name: str
    archetype: str | None
    score: float | None

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "archetype": self.archetype, "score": self.score}


def _parse_match(item: Any) -> ProbeMatch | None:
    """Normalise one raw match; None if it is not a usable object."""
    if not isinstance(item, dict):
        return None
    ident = item.get("id")
    if isinstance(ident, bool) or not isinstance(ident, (int, str)):
        ident = None
    name = item.get("name")
    archetype = item.get("archetype")
    score = item.get("score")
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        score = None
    return ProbeMatch(
        id=ident,
        name=name if isinstance(name, str) else "",
        archetype=archetype if isinstance(archetype, str) else None,
        score=float(score) if score is not None else None,
    )


def new_session_id() -> str:
    return f"splice-{uuid.uuid4().hex}"


class StrandClient:
    def __init__(
        self,
        config: Config,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._config = config
        # (base_url, transport) targets tried in order on connection failure.
        self._targets: list[tuple[str, httpx.BaseTransport | None]]
        if transport is not None:
            self._targets = [(BASE_URL, transport)]
        else:
            self._targets = []
            if config.socket_path:
                self._targets.append((BASE_URL, httpx.HTTPTransport(uds=config.socket_path)))
            self._targets.append((config.tcp_url, None))

    def _headers(
        self, session_id: str | None = None, distill: bool | None = None
    ) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._config.api_key:
            headers["Authorization"] = f"Bearer {self._config.api_key}"
        if session_id:
            headers["X-Session-Id"] = session_id
        if distill is not None:
            headers["X-Strand-Distill"] = "true" if distill else "false"
        return headers

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        last: Exception | None = None
        for base_url, transport in self._targets:
            try:
                with httpx.Client(
                    base_url=base_url, transport=transport, timeout=self._config.timeout
                ) as http:
                    return http.request(method, path, **kwargs)
            except (httpx.ConnectError, httpx.TimeoutException, httpx.NetworkError, OSError) as exc:
                last = exc
        raise StrandUnreachableError(
            f"Cannot reach Strand daemon ({type(last).__name__}: {last}). Is it running?"
        ) from last

    @staticmethod
    def _raise_for_status(resp: httpx.Response) -> None:
        if resp.status_code >= 500:
            raise StrandUpstreamError(
                f"Strand/upstream error {resp.status_code}: {resp.text[:300]}"
            )
        if resp.status_code >= 400:
            raise StrandRequestError(
                f"Strand rejected request {resp.status_code}: {resp.text[:300]}"
            )

    def health(self) -> bool:
        """True if the daemon answers GET /health with a 2xx."""
        try:
            resp = self._request("GET", "/health", headers=self._headers())
        except StrandUnreachableError:
            return False
        return resp.is_success

    def complete(
        self,
        messages: Sequence[dict[str, str]],
        *,
        session_id: str | None = None,
        system_prompt: str | None = None,
        model: str | None = None,
        distill: bool | None = None,
    ) -> str:
        """Request a completion.

        ``distill`` controls Strand's background distillation into memory via
        ``X-Strand-Distill``: False = ephemeral (no memory writes), True = force
        on, None = omit the header and let Strand use its default.
        """
        msgs = list(messages)
        if system_prompt:
            msgs.insert(0, {"role": "system", "content": system_prompt})
        resolved = model or self._config.model
        payload: dict[str, Any] = {"messages": msgs, "stream": False}
        if resolved:
            # Only an explicit Splice override is sent; otherwise Strand applies
            # its own configured `model_default`.
            payload["model"] = resolved
        resp = self._request(
            "POST",
            "/v1/chat/completions",
            json=payload,
            headers=self._headers(session_id or new_session_id(), distill),
        )
        self._raise_for_status(resp)
        try:
            return resp.json()["choices"][0]["message"]["content"] or ""
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise StrandUpstreamError("Malformed completion response from Strand") from exc

    def probe(self, query: str, *, limit: int = 5) -> dict[str, Any]:
        """POST /v1/memory/probe: cheap memory lookup, no LLM call.

        Returns the decoded JSON object (e.g. ``{"matches": [...], "count": N}``). Never
        sends ``X-Strand-Allow-Private``.
        """
        resp = self._request(
            "POST",
            "/v1/memory/probe",
            json={"query": query, "limit": limit},
            headers=self._headers(),
        )
        self._raise_for_status(resp)
        try:
            data = resp.json()
        except ValueError as exc:
            raise StrandUpstreamError("Malformed probe response from Strand") from exc
        if not isinstance(data, dict):
            raise StrandUpstreamError("Malformed probe response from Strand")
        return data

    def probe_matches(self, query: str, *, limit: int = 5) -> list[ProbeMatch]:
        """`probe()` with the `matches` list normalised into `ProbeMatch`es.

        A missing or non-list `matches` yields `[]`; non-object items are dropped."""
        raw = self.probe(query, limit=limit).get("matches")
        if not isinstance(raw, list):
            return []
        return [m for m in map(_parse_match, raw) if m is not None]
