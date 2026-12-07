"""Qt bridge between the QML window and strand-splice's black-box `core` API.

Every socket / orchestrator call runs on a worker thread; results are marshalled back to
the Qt main thread through one queued signal, so the UI thread never blocks. The bridge
talks to Strand exclusively through `strand_splice.core` (black-box: no Strand internals,
no direct reads of Strand's config or database files).
"""

from __future__ import annotations

import subprocess
import threading
from typing import Any, Callable

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from strand_splice.core import SpliceOrchestrator, SpliceOutcome, TriageReport
from strand_splice.core.config import load_config, set_splice_enabled
from strand_splice.core.orchestrator import discover_splices
from strand_splice.core.strand_client import StrandClient

WORKBENCH_BINARY = "strand-workbench"
LOOKUP_LIMIT = 5
LOOKUP_DAYS = 30.0

PULSE_INTERVAL_MS = 5 * 60 * 1000
REACT_TITLE = "Strand: React"
PULSE_TITLE = "Strand: Host alert"

_KINDS = ("status", "brief", "triage", "lookup", "react", "pulse")
_FEED_KINDS = ("brief", "triage", "lookup", "react")


def _clip(text: Any, limit: int = 400) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: limit - 1] + "…"


def _error_card(error: str | None) -> dict[str, Any]:
    return {"ok": False, "error": error or "Unknown error"}


def _outcome_error(outcome: SpliceOutcome | None) -> str | None:
    if outcome is None or outcome.ok:
        return None
    return outcome.error or outcome.error_code or "failed"


def _episode_cards(rows: Any) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        entities = [
            e.get("name") for e in row.get("entities") or []
            if isinstance(e, dict) and e.get("name")
        ]
        cards.append({
            "timestamp": row.get("timestamp") or row.get("created_at") or "",
            "narrative": _clip(row.get("narrative")),
            "entities": entities,
        })
    return cards


def _match_cards(rows: Any) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        edges = [e for e in row.get("edges") or [] if isinstance(e, dict)]
        confidence = row.get("confidence")
        cards.append({
            "name": row.get("name") or "",
            "archetype": row.get("archetype") or "",
            "summary": _clip(row.get("summary")),
            "confidence": float(confidence) if isinstance(confidence, (int, float)) else -1.0,
            "relations": sorted({str(e.get("relation")) for e in edges if e.get("relation")}),
            "edgeCount": len(edges),
        })
    return cards


def _host_cards(host: Any) -> list[dict[str, Any]]:
    """One compact `{section, title, detail, alert}` card per available host section."""
    cards: list[dict[str, Any]] = []
    if not isinstance(host, dict):
        return cards
    res = host.get("resources")
    if isinstance(res, dict) and res.get("available"):
        bits = [res.get("hostname"), res.get("os")]
        if res.get("cpu_count"):
            bits.append(f"{res['cpu_count']} CPU")
        cards.append({"section": "resources", "title": "Host",
                      "detail": " · ".join(str(b) for b in bits if b), "alert": False})
    svc = host.get("services")
    if isinstance(svc, dict) and svc.get("available"):
        failed = [u.get("unit") for u in svc.get("failed") or [] if isinstance(u, dict)]
        cards.append({
            "section": "services", "title": "Services", "alert": bool(failed),
            "detail": ("Failed: " + ", ".join(str(u) for u in failed)) if failed
            else "No failed units",
        })
    cont = host.get("containers")
    if isinstance(cont, dict) and cont.get("available"):
        exited = [c.get("name") for c in cont.get("exited") or [] if isinstance(c, dict)]
        detail = f"{cont.get('engine') or 'engine'}: {len(cont.get('running') or [])} running"
        if exited:
            detail += ", exited: " + ", ".join(str(n) for n in exited)
        cards.append({"section": "containers", "title": "Containers", "detail": detail,
                      "alert": bool(exited)})
    ws = host.get("workspace")
    if isinstance(ws, dict) and ws.get("available"):
        detail = f"{ws.get('repo')}@{ws.get('branch')}"
        detail += f" · {ws.get('changed', 0)} changed, {ws.get('untracked', 0)} untracked"
        cards.append({"section": "workspace", "title": "Workspace", "detail": detail,
                      "alert": False})
    return cards


def summarize_brief(outcome: SpliceOutcome, *, no_llm: bool) -> dict[str, Any]:
    """Structured QML payload for a `brief` outcome."""
    if not outcome.ok:
        return _error_card(_outcome_error(outcome))
    data = outcome.data
    stats = data.get("stats") if isinstance(data.get("stats"), dict) else {}
    return {
        "ok": True,
        "noLlm": no_llm,
        "llmUsed": bool(data.get("llm_used")),
        "text": outcome.result.text if outcome.result is not None else "",
        "stats": {k: int(stats.get(k) or 0) for k in ("entities", "edges", "episodes")},
        "anomalies": [str(a) for a in data.get("anomalies") or []],
        "hostCards": _host_cards(data.get("host")),
        "episodeCards": _episode_cards(data.get("recent_episodes")),
    }


def summarize_react(outcome: SpliceOutcome) -> dict[str, Any]:
    """Structured payload for a `react` outcome; `signal` gates desktop alerts and the feed."""
    if not outcome.ok:
        return _error_card(_outcome_error(outcome))
    text = outcome.result.text if outcome.result is not None else ""
    return {"ok": True, "signal": bool(outcome.data.get("signal")) and bool(text), "text": text}


def summarize_triage(report: TriageReport) -> dict[str, Any]:
    """Structured QML payload for a `TriageReport`."""
    if not report.ok:
        return _error_card(_outcome_error(report.pulse) or "Host pulse failed")
    investigations: list[dict[str, Any]] = []
    for target, outs in report.investigations.items():
        dossier, recall = outs.get("dossier"), outs.get("recall")
        investigations.append({
            "target": target,
            "dossier": _match_cards(dossier.data.get("matches")) if dossier and dossier.ok else [],
            "recall": _episode_cards(recall.data.get("matches")) if recall and recall.ok else [],
            "errors": [e for e in (_outcome_error(dossier), _outcome_error(recall)) if e],
        })
    pulse_data = report.pulse.data if report.pulse is not None else {}
    return {
        "ok": True,
        "clean": not report.anomalies,
        "anomalies": list(report.anomalies),
        "targets": list(report.targets),
        "hostCards": _host_cards(pulse_data),
        "investigations": investigations,
        "summary": report.summary or "",
        "llmUsed": report.llm_used,
    }


def summarize_lookup(query: str, results: dict[str, SpliceOutcome]) -> dict[str, Any]:
    """Structured QML payload for the `dossier` + `recall` quick lookup."""
    dossier, recall = results.get("dossier"), results.get("recall")
    errors = [e for e in (_outcome_error(dossier), _outcome_error(recall)) if e]
    return {
        "ok": len(errors) < max(1, len(results)),
        "query": query,
        "entities": _match_cards(dossier.data.get("matches")) if dossier and dossier.ok else [],
        "episodes": _episode_cards(recall.data.get("matches")) if recall and recall.ok else [],
        "errors": errors,
    }


class StrandBridge(QObject):
    """QML-facing facade. Slots return immediately; results arrive as property updates."""

    statusChanged = Signal()
    statsChanged = Signal()
    splicesChanged = Signal()
    busyChanged = Signal()
    messageChanged = Signal()
    feedChanged = Signal()
    closeBehaviorChanged = Signal()
    # Desktop alert request (title, body, urgent); delivered by the tray controller.
    notificationRequested = Signal(str, str, bool)
    # Internal: worker thread -> Qt main thread (queued, the receiver lives on the main thread).
    _completed = Signal(str, int, object, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._connected = False
        self._status_text = "Offline"
        self._counts = {"entities": 0, "edges": 0, "episodes": 0}
        self._by_archetype: dict[str, int] = {}
        self._splices: list[dict[str, Any]] = []
        self._message = ""
        self._feed_kind = ""
        self._feed: dict[str, dict[str, Any]] = {k: {} for k in _FEED_KINDS}
        self._busy_label = ""
        self._pending: dict[str, int] = {k: 0 for k in _KINDS}
        self._tokens: dict[str, int] = {k: 0 for k in _KINDS}
        self._closed = False
        self._hide_on_close = False
        self._pulse_known: set[str] = set()
        self._pulse_timer = QTimer(self)
        self._pulse_timer.setInterval(PULSE_INTERVAL_MS)
        self._pulse_timer.timeout.connect(self.checkPulse)
        self._completed.connect(self._on_completed)

    # -- properties --------------------------------------------------------------
    def _prop_busy(self) -> bool:
        return any(self._pending[k] for k in _FEED_KINDS)

    connected = Property(bool, lambda self: self._connected, notify=statusChanged)
    statusText = Property(str, lambda self: self._status_text, notify=statusChanged)
    entities = Property(int, lambda self: self._counts["entities"], notify=statsChanged)
    edges = Property(int, lambda self: self._counts["edges"], notify=statsChanged)
    episodes = Property(int, lambda self: self._counts["episodes"], notify=statsChanged)
    byArchetype = Property("QVariant", lambda self: dict(self._by_archetype), notify=statsChanged)
    splices = Property("QVariant", lambda self: list(self._splices), notify=splicesChanged)
    spliceCount = Property(int, lambda self: len(self._splices), notify=splicesChanged)
    activeCount = Property(
        int, lambda self: sum(1 for s in self._splices if s["enabled"]), notify=splicesChanged
    )
    activeSummary = Property(str, lambda self: self._active_summary(), notify=splicesChanged)
    busy = Property(bool, _prop_busy, notify=busyChanged)
    busyLabel = Property(str, lambda self: self._busy_label, notify=busyChanged)
    refreshing = Property(bool, lambda self: self._pending["status"] > 0, notify=busyChanged)
    message = Property(str, lambda self: self._message, notify=messageChanged)
    feedKind = Property(str, lambda self: self._feed_kind, notify=feedChanged)
    briefResult = Property("QVariant", lambda self: dict(self._feed["brief"]), notify=feedChanged)
    triageResult = Property("QVariant", lambda self: dict(self._feed["triage"]), notify=feedChanged)
    lookupResult = Property("QVariant", lambda self: dict(self._feed["lookup"]), notify=feedChanged)
    reactResult = Property("QVariant", lambda self: dict(self._feed["react"]), notify=feedChanged)
    hideOnClose = Property(bool, lambda self: self._hide_on_close, notify=closeBehaviorChanged)

    def _active_summary(self) -> str:
        """`6 active` when every splice is enabled, else `5 of 6 active`."""
        total = len(self._splices)
        active = sum(1 for s in self._splices if s["enabled"])
        return f"{active} active" if active == total else f"{active} of {total} active"

    @property
    def idle(self) -> bool:
        """True when no worker is outstanding."""
        return not any(self._pending.values())

    # -- worker plumbing ---------------------------------------------------------
    def _spawn(self, kind: str, label: str, work: Callable[[], Any]) -> None:
        if self._closed:
            return
        self._tokens[kind] += 1
        token = self._tokens[kind]
        self._pending[kind] += 1
        if kind != "status":
            self._busy_label = label
        self.busyChanged.emit()

        def runner() -> None:
            try:
                payload: Any = work()
                error: Any = None
            except Exception as exc:  # a worker must never die silently
                payload, error = None, f"{type(exc).__name__}: {exc}"
            if self._closed:
                return
            try:
                self._completed.emit(kind, token, payload, error)
            except RuntimeError:  # QObject deleted during interpreter shutdown
                pass

        threading.Thread(target=runner, name=f"strand-bridge-{kind}", daemon=True).start()

    @Slot(str, int, object, object)
    def _on_completed(self, kind: str, token: int, payload: Any, error: Any) -> None:
        self._pending[kind] = max(0, self._pending[kind] - 1)
        if not self._prop_busy():
            self._busy_label = ""
        if kind == "react":  # never dropped: every trigger deserves its own verdict
            self._apply_react(payload, error)
        elif kind == "pulse":
            self._apply_pulse(payload, error)
        elif token == self._tokens[kind]:  # drop results superseded by a newer request
            if kind == "status":
                self._apply_status(payload, error)
            else:
                self._apply_feed(kind, payload, error)
        self.busyChanged.emit()

    def _set_message(self, text: str) -> None:
        if text != self._message:
            self._message = text
            self.messageChanged.emit()

    # -- window lifecycle --------------------------------------------------------
    @Slot(bool)
    def setHideOnClose(self, value: bool) -> None:
        """True when a tray icon is active: closing the window hides it instead of quitting."""
        if bool(value) != self._hide_on_close:
            self._hide_on_close = bool(value)
            self.closeBehaviorChanged.emit()

    # -- core health & graph stats -------------------------------------------------
    @Slot()
    def refreshStatus(self) -> None:
        def work() -> dict[str, Any]:
            client = StrandClient(load_config())
            if not client.health():
                return {"connected": False}
            try:
                return {"connected": True, "stats": client.graph_stats().to_dict()}
            except Exception as exc:  # daemon reachable, stats failed
                return {"connected": True, "stats_error": str(exc)}

        self._spawn("status", "", work)

    def _apply_status(self, payload: Any, error: Any) -> None:
        payload = payload if isinstance(payload, dict) else {}
        connected = bool(payload.get("connected")) and error is None
        self._connected = connected
        self._status_text = "Connected" if connected else "Offline"
        self.statusChanged.emit()
        stats = payload.get("stats") if connected else None
        if isinstance(stats, dict):
            self._counts = {k: int(stats.get(k) or 0) for k in self._counts}
            self._by_archetype = {
                str(k): int(v) for k, v in (stats.get("by_archetype") or {}).items()
            }
        elif not connected:
            self._counts = {k: 0 for k in self._counts}
            self._by_archetype = {}
        self.statsChanged.emit()
        if not connected:
            self._set_message(str(error) if error else "Strand Core is unreachable. Is the daemon running?")
        elif payload.get("stats_error"):
            self._set_message(f"Graph stats unavailable: {payload['stats_error']}")
        elif self._message.startswith(("Strand Core is unreachable", "Graph stats unavailable")):
            self._set_message("")

    # -- splice switchboard ----------------------------------------------------------
    @Slot()
    def refreshSplices(self) -> None:
        try:
            config = load_config()
            found = discover_splices()
        except Exception as exc:
            self._set_message(f"Could not list splices: {exc}")
            return
        self._splices = [
            {
                "name": name,
                "intent": str(getattr(found[name], "intent", "read")),
                "description": str(getattr(found[name], "description", "") or ""),
                "enabled": config.is_splice_enabled(name),
            }
            for name in sorted(found)
        ]
        self.splicesChanged.emit()

    @Slot(str, bool)
    def toggleSplice(self, name: str, enabled: bool) -> None:
        try:
            set_splice_enabled(name, enabled)
        except (OSError, ValueError) as exc:
            self._set_message(f"Could not update '{name}': {exc}")
        self.refreshSplices()

    # -- situational actions ---------------------------------------------------------
    @Slot(bool)
    def runBrief(self, noLlm: bool = False) -> None:
        argv = ["--no-llm"] if noLlm else []

        def work() -> dict[str, Any]:
            return summarize_brief(SpliceOrchestrator().run("brief", argv), no_llm=noLlm)

        self._spawn("brief", "Running brief…", work)

    # -- ambient triggers & desktop alerts ---------------------------------------------
    @Slot()
    def triggerReact(self) -> None:
        """Run `react` in the background; toast + feed update only when Strand has a signal."""
        def work() -> dict[str, Any]:
            return summarize_react(SpliceOrchestrator().run("react", []))

        self._spawn("react", "Running react…", work)

    def _apply_react(self, payload: Any, error: Any) -> None:
        if self._closed:
            return
        if error or not isinstance(payload, dict) or not payload.get("ok"):
            reason = error or (payload.get("error") if isinstance(payload, dict) else None)
            self._set_message(f"react failed: {reason or 'unknown error'}")
            return
        if not payload.get("signal"):
            return  # [NO_SIGNAL]: stay completely silent
        self._feed["react"] = payload
        self._feed_kind = "react"
        self.feedChanged.emit()
        self.notificationRequested.emit(REACT_TITLE, str(payload.get("text") or ""), False)

    @Slot()
    def startPulseWatch(self) -> None:
        """Check host anomalies every few minutes (event-driven timer, idle between ticks)."""
        if not self._closed and not self._pulse_timer.isActive():
            self._pulse_timer.start()

    @Slot()
    def stopPulseWatch(self) -> None:
        self._pulse_timer.stop()

    @Slot()
    def checkPulse(self) -> None:
        if self._pending["pulse"]:
            return

        def work() -> dict[str, Any]:
            outcome = SpliceOrchestrator().run("pulse", [])
            if not outcome.ok:
                return {"ok": False}
            return {"ok": True, "anomalies": [str(a) for a in outcome.data.get("anomalies") or []]}

        self._spawn("pulse", "", work)

    def _apply_pulse(self, payload: Any, error: Any) -> None:
        if self._closed or error or not isinstance(payload, dict) or not payload.get("ok"):
            return
        current = list(dict.fromkeys(payload.get("anomalies") or []))
        fresh = [a for a in current if a not in self._pulse_known]
        self._pulse_known = set(current)  # resolved anomalies may notify again if they recur
        if fresh:
            self.notificationRequested.emit(PULSE_TITLE, _clip("; ".join(fresh), 300), True)

    @Slot(bool)
    def runHostTriage(self, synthesize: bool = False) -> None:
        def work() -> dict[str, Any]:
            return summarize_triage(SpliceOrchestrator().triage_host(synthesize=synthesize))

        self._spawn("triage", "Running host triage…", work)

    @Slot(str)
    def quickLookup(self, query: str) -> None:
        text = (query or "").strip()
        if not text:
            self._set_message("Enter a name or phrase to look up.")
            return

        def work() -> dict[str, Any]:
            calls = [
                ("dossier", "dossier", (f"--text={text}", "--limit", str(LOOKUP_LIMIT))),
                ("recall", "recall", (
                    f"--query={text}", "--days", repr(LOOKUP_DAYS), "--limit", str(LOOKUP_LIMIT),
                )),
            ]
            return summarize_lookup(text, SpliceOrchestrator().gather(calls))

        self._spawn("lookup", f"Looking up “{text}”…", work)

    def _apply_feed(self, kind: str, payload: Any, error: Any) -> None:
        card = payload if isinstance(payload, dict) else _error_card(str(error) if error else None)
        self._feed[kind] = card
        self._feed_kind = kind
        self.feedChanged.emit()
        self._set_message("" if card.get("ok", True) else str(card.get("error") or "Request failed"))

    # -- workbench hand-off ----------------------------------------------------------
    @Slot()
    def openWorkbench(self) -> None:
        try:
            subprocess.Popen(
                [WORKBENCH_BINARY],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        except FileNotFoundError:
            self._set_message(f"'{WORKBENCH_BINARY}' was not found on PATH. Install Strand's workbench first.")
        except OSError as exc:
            self._set_message(f"Could not launch {WORKBENCH_BINARY}: {exc}")
        else:
            self._set_message("Opened Strand Workbench.")

    @Slot()
    def shutdown(self) -> None:
        self._closed = True
        self._pulse_timer.stop()
