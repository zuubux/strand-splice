"""Safety net: no test may ever spawn the host's `notify-send`."""

import io
import subprocess

import pytest


def _is_notify(cmd) -> bool:
    first = cmd if isinstance(cmd, (str, bytes)) else (cmd[0] if cmd else "")
    return "notify-send" in str(first)


@pytest.fixture(autouse=True)
def never_spawn_notify_send(monkeypatch):
    real_run, real_popen = subprocess.run, subprocess.Popen

    def guarded_run(cmd, *a, **kw):
        if _is_notify(cmd):
            raise AssertionError(f"notify-send must never be invoked: {cmd!r}")
        return real_run(cmd, *a, **kw)

    class GuardedPopen(real_popen):
        def __init__(self, cmd, *a, **kw):
            if _is_notify(cmd):
                raise AssertionError(f"notify-send must never be invoked: {cmd!r}")
            super().__init__(cmd, *a, **kw)

    monkeypatch.setattr(subprocess, "run", guarded_run)
    monkeypatch.setattr(subprocess, "Popen", GuardedPopen)


class _FakeProc:
    """Popen stand-in whose stdout comes from the (patched) `subprocess.run`."""

    def __init__(self, argv, **kw):
        done = subprocess.run(argv)
        self.stdout = io.BytesIO(done.stdout or b"")
        self.returncode = done.returncode

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        pass


@pytest.fixture
def popen_via_run(monkeypatch):
    """Route bounded `Popen` reads through a test's patched `subprocess.run`."""
    monkeypatch.setattr(subprocess, "Popen", _FakeProc)
