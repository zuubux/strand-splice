"""Shared fixtures for the offline `strand` desktop UI tests (Qt runs offscreen)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6", reason="the strand desktop UI needs the optional [ui] extra")

from PySide6.QtCore import QCoreApplication  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STRAND_SOCKET_PATH", raising=False)
    return tmp_path


@pytest.fixture
def pump(qapp):
    """Run the Qt event loop until the bridge has no outstanding worker (or fail)."""
    import time

    def run(bridge, timeout: float = 5.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            QCoreApplication.processEvents()
            if bridge.idle:
                QCoreApplication.processEvents()
                return
            time.sleep(0.005)
        raise AssertionError("bridge workers did not finish in time")

    return run
