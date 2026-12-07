"""Offline tests: tray controller, single-instance IPC, react trigger alerts and pulse watch."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QCoreApplication  # noqa: E402

from strand_splice.core import SpliceOutcome  # noqa: E402
from strand_splice.core.contract import SpliceResult  # noqa: E402
from strand_splice.ui import app as app_mod  # noqa: E402
from strand_splice.ui import bridge as bridge_mod  # noqa: E402
from strand_splice.ui.app import InstanceServer, TrayController, parse_args, send_command  # noqa: E402
from strand_splice.ui.bridge import StrandBridge  # noqa: E402


# ---- fakes ------------------------------------------------------------------------------------
class FakeSignal:
    def __init__(self):
        self.slots = []

    def connect(self, fn):
        self.slots.append(fn)


class FakeTray:
    def __init__(self):
        self.activated = FakeSignal()
        self.menu = None
        self.shown = False
        self.messages = []

    def setContextMenu(self, menu):
        self.menu = menu

    def show(self):
        self.shown = True

    def showMessage(self, *args):
        self.messages.append(args)


class FakeMenu:
    def __init__(self):
        self.actions = {}
        self.separators = 0

    def addAction(self, text, cb):
        self.actions[text] = cb

    def addSeparator(self):
        self.separators += 1


class FakeWindow:
    def __init__(self, visible=True, active=True):
        self.visible, self.active = visible, active
        self.calls = []

    def isVisible(self):
        return self.visible

    def isActive(self):
        return self.active

    def hide(self):
        self.calls.append("hide")
        self.visible = self.active = False

    def showNormal(self):
        self.calls.append("show")
        self.visible = True

    def raise_(self):
        self.calls.append("raise")

    def requestActivate(self):
        self.calls.append("activate")
        self.active = True


class FakeApp:
    def __init__(self):
        self.quit_on_last = None
        self.quit_called = False

    def setQuitOnLastWindowClosed(self, value):
        self.quit_on_last = value

    def quit(self):
        self.quit_called = True


class FakeNotify:
    def __init__(self):
        self.connected = []

    def connect(self, fn):
        self.connected.append(fn)


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.notificationRequested = FakeNotify()

    def setHideOnClose(self, v):
        self.calls.append(("hideOnClose", v))

    def runBrief(self, no_llm):
        self.calls.append(("runBrief", no_llm))

    def openWorkbench(self):
        self.calls.append(("openWorkbench",))

    def shutdown(self):
        self.calls.append(("shutdown",))

    def triggerReact(self):
        self.calls.append(("triggerReact",))


def make(available=True, window=None):
    app, bridge, tray, menu = FakeApp(), FakeBridge(), FakeTray(), FakeMenu()
    window = window or FakeWindow()
    ctl = TrayController(app, window, bridge, tray, tray_available=available, activation_trigger="T")
    ctl.install(menu)
    return ctl, app, bridge, tray, menu, window


# ---- tray controller --------------------------------------------------------------------------
def test_install_with_tray_gates_close_and_builds_menu():
    ctl, app, bridge, tray, menu, _ = make(True)
    assert app.quit_on_last is False
    assert ("hideOnClose", True) in bridge.calls
    assert list(menu.actions) == ["Open Strand", "Run Quick Brief", "Open Workbench", "Quit"]
    assert tray.menu is menu and tray.shown and tray.activated.slots
    assert bridge.notificationRequested.connected


def test_install_without_tray_quits_on_close():
    ctl, app, bridge, tray, menu, _ = make(False)
    assert app.quit_on_last is True
    assert ("hideOnClose", False) in bridge.calls
    assert menu.actions == {} and not tray.shown
    ctl.show_message("t", "b", False)  # headless: silent no-op
    assert tray.messages == []


def test_left_click_toggles_window():
    ctl, _, _, _, _, win = make(True, FakeWindow(visible=True, active=True))
    ctl.on_activated("T")
    assert win.calls == ["hide"]
    ctl.on_activated("T")
    assert win.calls[1:] == ["show", "raise", "activate"]
    win.calls.clear()
    ctl.on_activated("other")  # right-click / middle-click do not toggle
    assert win.calls == []
    win.visible, win.active = True, False  # visible but behind another window: raise it
    ctl.on_activated("T")
    assert win.calls == ["show", "raise", "activate"]


def test_menu_actions():
    ctl, app, bridge, _, menu, win = make(True, FakeWindow(visible=False, active=False))
    menu.actions["Open Strand"]()
    assert win.calls == ["show", "raise", "activate"]
    win.calls.clear()
    menu.actions["Run Quick Brief"]()
    assert ("runBrief", False) in bridge.calls and "show" in win.calls
    menu.actions["Open Workbench"]()
    assert ("openWorkbench",) in bridge.calls
    menu.actions["Quit"]()
    assert bridge.calls[-1] == ("shutdown",) and app.quit_called


def test_show_message_uses_tray_when_available():
    from PySide6.QtWidgets import QSystemTrayIcon

    ctl, _, _, tray, _, _ = make(True)
    ctl.show_message("Strand: React", "hello", False)
    ctl.show_message("Strand: Host alert", "boom", True)
    assert tray.messages[0][:3] == ("Strand: React", "hello", QSystemTrayIcon.MessageIcon.Information)
    assert tray.messages[1][2] == QSystemTrayIcon.MessageIcon.Warning


def test_handle_command_routes_ipc():
    ctl, _, bridge, _, _, win = make(True, FakeWindow(visible=False, active=False))
    ctl.handle_command("show")
    assert "show" in win.calls
    ctl.handle_command("trigger:react")
    ctl.handle_command("trigger:bogus")
    assert bridge.calls.count(("triggerReact",)) == 1


def test_parse_args_flags():
    assert parse_args([]).minimized is False
    assert parse_args(["--minimized"]).minimized is True
    assert parse_args(["--tray"]).minimized is True
    assert parse_args(["--trigger", "react"]).trigger == "react"


# ---- QML close gating -------------------------------------------------------------------------
def test_qml_hides_on_close_only_with_tray(home, qapp, monkeypatch):
    from strand_splice.ui.app import create_engine

    b = StrandBridge()
    monkeypatch.setattr(b, "refreshStatus", lambda: None)
    engine = create_engine(b)
    (win,) = engine.rootObjects()
    win.show()
    b.setHideOnClose(True)
    win.close()  # QML onClosing hides instead of closing
    qapp.processEvents()
    assert not win.isVisible()
    assert win.property("visible") is False
    win.show()
    b.setHideOnClose(False)
    win.close()
    qapp.processEvents()
    assert not win.isVisible()
    b.shutdown()
    engine.deleteLater()


# ---- single instance --------------------------------------------------------------------------
def test_local_server_receives_commands(qapp):
    name = f"strand-ui-test-{os.getpid()}"
    got = []
    server = InstanceServer(name, got.append)
    assert server.listen()
    try:
        assert send_command(name, "show")
        assert send_command(name, "trigger:react")
        deadline = time.monotonic() + 3
        while len(got) < 2 and time.monotonic() < deadline:
            QCoreApplication.processEvents()
            time.sleep(0.005)
        assert got == ["show", "trigger:react"]
    finally:
        server.close()
    assert send_command(name, "show", timeout_ms=50) is False  # no instance listening


def test_instance_name_is_per_user():
    assert app_mod.instance_name() == f"strand-ui-{os.getuid()}"


def test_trigger_forwarded_to_running_instance(qapp, monkeypatch):
    sent = []
    monkeypatch.setattr(app_mod, "send_command", lambda name, cmd, *a, **k: sent.append((name, cmd)) or True)
    assert app_mod._run(["strand", "--trigger", "react"]) == 0
    assert sent == [(app_mod.instance_name(), "trigger:react")]


# ---- react alerts & pulse watch ---------------------------------------------------------------
class Orch:
    outcomes: dict = {}
    calls: list = []

    def run(self, name, argv=(), *, ctx=None):
        type(self).calls.append((name, list(argv)))
        out = type(self).outcomes[name]
        return out.pop(0) if isinstance(out, list) else out


@pytest.fixture
def orch(monkeypatch):
    Orch.outcomes, Orch.calls = {}, []
    monkeypatch.setattr(bridge_mod, "SpliceOrchestrator", Orch)
    return Orch


def outcome(name, text="", **data):
    return SpliceOutcome(name, True, SpliceResult(text=text, data=data))


def settle(qapp, bridge, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if bridge.idle:
            QCoreApplication.processEvents()
            return
        time.sleep(0.005)
    raise AssertionError("workers did not finish")


def test_trigger_react_notifies_only_with_signal(home, qapp, orch):
    b = StrandBridge()
    toasts = []
    b.notificationRequested.connect(lambda *a: toasts.append(a))
    orch.outcomes["react"] = outcome("react", "nginx failed yesterday.", signal=True)
    b.triggerReact()
    settle(qapp, b)
    assert toasts == [("Strand: React", "nginx failed yesterday.", False)]
    assert b.feedKind == "react" and b.reactResult["text"] == "nginx failed yesterday."
    assert orch.calls == [("react", [])]

    toasts.clear()
    orch.outcomes["react"] = outcome("react", "[NO_SIGNAL]", signal=False)
    b.triggerReact()
    settle(qapp, b)
    assert toasts == []
    assert b.reactResult["text"] == "nginx failed yesterday."  # feed untouched
    b.shutdown()


def test_trigger_react_failure_is_silent_but_reported(home, qapp, orch):
    b = StrandBridge()
    toasts = []
    b.notificationRequested.connect(lambda *a: toasts.append(a))
    orch.outcomes["react"] = SpliceOutcome("react", False, None, error="nope", error_code="x")
    b.triggerReact()
    settle(qapp, b)
    assert toasts == [] and "nope" in b.message
    b.shutdown()


def test_pulse_watch_dedupes_anomalies(home, qapp, orch):
    b = StrandBridge()
    toasts = []
    b.notificationRequested.connect(lambda *a: toasts.append(a))
    a1 = ["failed unit: a.service"]
    orch.outcomes["pulse"] = [
        outcome("pulse", anomalies=[]),
        outcome("pulse", anomalies=a1),
        outcome("pulse", anomalies=a1),
        outcome("pulse", anomalies=a1 + ["failed unit: b.service"]),
        outcome("pulse", anomalies=[]),
        outcome("pulse", anomalies=a1),
    ]
    counts = []
    for _ in range(6):
        b.checkPulse()
        settle(qapp, b)
        counts.append(len(toasts))
    assert counts == [0, 1, 1, 2, 2, 3]
    assert toasts[0] == ("Strand: Host alert", "failed unit: a.service", True)
    assert "b.service" in toasts[1][1] and "a.service" not in toasts[1][1]
    assert all(t[0] == "Strand: Host alert" for t in toasts)
    b.shutdown()


def test_pulse_timer_is_event_driven_and_stops(home, qapp, orch):
    b = StrandBridge()
    b.startPulseWatch()
    assert b._pulse_timer.isActive() and b._pulse_timer.interval() == 5 * 60 * 1000
    b.shutdown()
    assert not b._pulse_timer.isActive()


def test_pulse_failure_does_not_notify(home, qapp, orch):
    b = StrandBridge()
    toasts = []
    b.notificationRequested.connect(lambda *a: toasts.append(a))
    orch.outcomes["pulse"] = SpliceOutcome("pulse", False, None, error="x", error_code="x")
    b.checkPulse()
    settle(qapp, b)
    assert toasts == []
    b.shutdown()
