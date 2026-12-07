"""`strand` console entry point: the unified desktop window.

PySide6 lives in the optional `[ui]` extra, so this module must stay importable without it:
every Qt import is deferred until `main()` has confirmed PySide6 is installed.
"""

from __future__ import annotations

import argparse
import importlib.util
import os
import signal
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

UI_DIR = Path(__file__).resolve().parent
QML_MAIN = UI_DIR / "qml" / "main.qml"
ICON_PATH = UI_DIR / "assets" / "strand.svg"

INSTALL_HINT = (
    "strand: the desktop interface needs PySide6, which is an optional extra.\n"
    "Install it with:  pip install 'strand-splice[ui]'\n"
    "(The `splice` command line works without it.)"
)


INSTANCE_NAME_PREFIX = "strand-ui"
CMD_SHOW = "show"
CMD_TRIGGER_PREFIX = "trigger:"
TRIGGERS = ("react",)
CONNECT_TIMEOUT_MS = 500
TOAST_MS = 8000
TOAST_LINGER_MS = 1500
TRIGGER_TIMEOUT_MS = 120_000
PULSE_FIRST_CHECK_MS = 10_000


def instance_name() -> str:
    """Per-user `QLocalServer` name (`strand-ui-<uid>`)."""
    return f"{INSTANCE_NAME_PREFIX}-{os.getuid()}"


def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="strand", description="Strand desktop interface.")
    parser.add_argument("--minimized", "--tray", dest="minimized", action="store_true",
                        help="start hidden in the system tray (when a tray is available)")
    parser.add_argument("--trigger", choices=TRIGGERS, default=None,
                        help="run a splice once via the running instance (or standalone with a desktop alert)")
    return parser.parse_args(list(argv))


# ---- single instance ----------------------------------------------------------------------------
def send_command(name: str, command: str, timeout_ms: int = CONNECT_TIMEOUT_MS) -> bool:
    """Send `command` to a running instance; False when none is listening."""
    from PySide6.QtNetwork import QLocalSocket

    sock = QLocalSocket()
    sock.connectToServer(name)
    if not sock.waitForConnected(timeout_ms):
        return False
    sock.write((command + "\n").encode("utf-8"))
    sock.waitForBytesWritten(timeout_ms)
    sock.disconnectFromServer()
    if sock.state() != QLocalSocket.LocalSocketState.UnconnectedState:
        sock.waitForDisconnected(timeout_ms)
    return True


class InstanceServer:
    """Owns the `QLocalServer`; each received line is passed to `on_command`."""

    def __init__(self, name: str, on_command: Callable[[str], None]) -> None:
        from PySide6.QtNetwork import QLocalServer

        self.name = name
        self._on_command = on_command
        self._server = QLocalServer()
        self._clients: list[Any] = []  # keep wrappers alive until the peer disconnects
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._accept)

    def listen(self) -> bool:
        from PySide6.QtNetwork import QLocalServer

        QLocalServer.removeServer(self.name)  # stale socket from a crashed instance
        return bool(self._server.listen(self.name))

    def close(self) -> None:
        self._server.close()
        for sock in list(self._clients):
            self._release(sock)

    def _accept(self) -> None:
        while self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            if sock is None:
                return
            self._clients.append(sock)
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(lambda s=sock: self._release(s))

    def _release(self, sock: Any) -> None:
        if sock in self._clients:
            self._clients.remove(sock)
            sock.deleteLater()

    def _read(self, sock: Any) -> None:
        data = bytes(sock.readAll()).decode("utf-8", errors="replace")
        for line in data.splitlines():
            if line.strip():
                self._on_command(line.strip())


# ---- tray ---------------------------------------------------------------------------------------
class TrayController:
    """Tray behaviour, free of Qt imports so it is testable with fake tray/window objects."""

    def __init__(self, app: Any, window: Any, bridge: Any, tray: Any = None,
                 *, tray_available: bool = False, activation_trigger: Any = None) -> None:
        self.app = app
        self.window = window
        self.bridge = bridge
        self.tray = tray
        self.tray_available = tray_available
        self.activation_trigger = activation_trigger

    def install(self, menu: Any) -> None:
        """Apply close-gating and wire the tray (menu needs `addAction(text, cb)`/`addSeparator()`)."""
        self.app.setQuitOnLastWindowClosed(not self.tray_available)
        self.bridge.setHideOnClose(self.tray_available)
        if not self.tray_available or self.tray is None:
            return
        menu.addAction("Open Strand", self.open_window)
        menu.addAction("Run Quick Brief", self.run_quick_brief)
        menu.addAction("Open Workbench", self.open_workbench)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self.on_activated)
        self.tray.show()
        self.bridge.notificationRequested.connect(self.show_message)

    # -- window ------------------------------------------------------------------------------
    def open_window(self) -> None:
        w = self.window
        if w is None:
            return
        w.showNormal()
        w.raise_()
        w.requestActivate()

    def toggle_window(self) -> None:
        w = self.window
        if w is None:
            return
        if w.isVisible() and w.isActive():
            w.hide()
        else:
            self.open_window()

    def on_activated(self, reason: Any) -> None:
        if self.activation_trigger is None or reason == self.activation_trigger:
            self.toggle_window()

    # -- menu actions ------------------------------------------------------------------------
    def run_quick_brief(self) -> None:
        self.bridge.runBrief(False)
        self.open_window()

    def open_workbench(self) -> None:
        self.bridge.openWorkbench()

    def quit(self) -> None:
        self.bridge.shutdown()
        self.app.quit()

    # -- alerts ------------------------------------------------------------------------------
    def show_message(self, title: str, body: str, urgent: bool = False) -> None:
        """Desktop alert through the tray; a silent no-op when headless."""
        if not self.tray_available or self.tray is None:
            return
        from PySide6.QtWidgets import QSystemTrayIcon

        icon = (QSystemTrayIcon.MessageIcon.Warning if urgent
                else QSystemTrayIcon.MessageIcon.Information)
        self.tray.showMessage(title, body, icon, TOAST_MS)

    # -- IPC ---------------------------------------------------------------------------------
    def handle_command(self, command: str) -> None:
        if command == CMD_SHOW:
            self.open_window()
        elif command.startswith(CMD_TRIGGER_PREFIX):
            name = command[len(CMD_TRIGGER_PREFIX):]
            if name == "react":
                self.bridge.triggerReact()


def create_engine(bridge: Any, *, start_visible: bool = True) -> Any:
    """Build a `QQmlApplicationEngine`, inject `bridge` and load `main.qml`."""
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine

    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("bridge", bridge)
    engine.rootContext().setContextProperty("startVisible", bool(start_visible))
    engine.load(QUrl.fromLocalFile(str(QML_MAIN)))
    return engine


def _run_standalone_trigger(app: Any, bridge: Any, tray: Any, ctl: TrayController) -> int:
    """No running instance: run the trigger once, toast the result, then exit."""
    from PySide6.QtCore import QTimer

    app.setQuitOnLastWindowClosed(False)
    if tray is not None:
        tray.show()
    bridge.notificationRequested.connect(ctl.show_message)
    finished = QTimer()
    finished.setSingleShot(True)
    finished.timeout.connect(app.quit)
    bridge.busyChanged.connect(
        lambda: bridge.idle and not finished.isActive() and finished.start(TOAST_LINGER_MS)
    )
    QTimer.singleShot(TRIGGER_TIMEOUT_MS, app.quit)
    bridge.triggerReact()
    code = app.exec()
    bridge.shutdown()
    if tray is not None:
        tray.hide()
    return int(code)


def _run(argv: Sequence[str]) -> int:
    args = parse_args(list(argv)[1:])
    os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

    from .bridge import StrandBridge

    app = QApplication.instance() or QApplication([argv[0] if argv else "strand"])
    app.setApplicationName("Strand")
    app.setDesktopFileName("strand")
    icon = QIcon.fromTheme("strand", QIcon(str(ICON_PATH)))
    app.setWindowIcon(icon)

    name = instance_name()
    command = f"{CMD_TRIGGER_PREFIX}{args.trigger}" if args.trigger else CMD_SHOW
    if send_command(name, command):
        return 0  # an instance is running and has been told what to do

    tray_available = bool(QSystemTrayIcon.isSystemTrayAvailable())
    tray = QSystemTrayIcon(icon) if tray_available else None
    if tray is not None:
        tray.setToolTip("Strand")
    bridge = StrandBridge()

    if args.trigger:
        ctl = TrayController(app, None, bridge, tray, tray_available=tray_available)
        return _run_standalone_trigger(app, bridge, tray, ctl)

    engine = create_engine(bridge, start_visible=not (args.minimized and tray_available))
    if not engine.rootObjects():
        print("strand: failed to load the interface (see Qt errors above)", file=sys.stderr)
        return 1

    ctl = TrayController(
        app, engine.rootObjects()[0], bridge, tray, tray_available=tray_available,
        activation_trigger=QSystemTrayIcon.ActivationReason.Trigger,
    )
    ctl.install(QMenu())
    server = InstanceServer(name, ctl.handle_command)
    server.listen()
    if tray_available:
        bridge.startPulseWatch()
        QTimer.singleShot(PULSE_FIRST_CHECK_MS, bridge.checkPulse)
    app.aboutToQuit.connect(bridge.shutdown)

    # SIGINT/SIGTERM quit cleanly; the idle timer lets the interpreter run signal handlers.
    signal.signal(signal.SIGINT, lambda *_: app.quit())
    signal.signal(signal.SIGTERM, lambda *_: app.quit())
    pump = QTimer()
    pump.start(250)
    pump.timeout.connect(lambda: None)

    code = app.exec()
    bridge.shutdown()
    pump.stop()
    server.close()
    if tray is not None:
        tray.hide()
    del ctl, tray
    del engine  # tear the QML tree down while the bridge it binds to is still alive
    return int(code)


def main(argv: Sequence[str] | None = None) -> int:
    if importlib.util.find_spec("PySide6") is None:
        print(INSTALL_HINT, file=sys.stderr)
        return 1
    return _run(sys.argv if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
