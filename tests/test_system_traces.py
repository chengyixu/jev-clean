"""Root deletes only aged diagnostic files. A normal run asks for the password once."""

import os
from pathlib import Path

import pytest

from jev_clean.cli import main
from jev_clean.infrastructure.system_traces import MIN_AGE_SECONDS, delete_traces, discover_traces


def _aged(path: Path, body: bytes = b"trace") -> None:
    path.write_bytes(body)
    stamp = 1_700_000_000
    os.utime(path, (stamp, stamp))


def test_traces_delete_an_old_diagnostic_and_refuse_everything_else(tmp_path):
    root = tmp_path / "diagnostics"
    root.mkdir()
    old = root / "system.tracev3"
    fresh = root / "live.tracev3"
    other = root / "notes.txt"
    _aged(old)
    fresh.write_bytes(b"live")
    other.write_bytes(b"no")
    outside = tmp_path / "outside.tracev3"
    _aged(outside)
    link = root / "alias.tracev3"
    link.symlink_to(old)
    now = old.stat().st_mtime + MIN_AGE_SECONDS + 10
    removed = []
    found = discover_traces((root,), now=now)
    assert found == [old]
    result = delete_traces(
        [old, fresh, other, outside, link, root / "missing.tracev3"],
        now=now,
        roots=(root,),
        unlink=lambda path: removed.append(path) or path.unlink(),
        privileged=True,
    )
    assert removed == [old]
    assert not old.exists()
    assert fresh.exists() and other.exists() and outside.exists()
    assert set(result["deleted"]) == {str(old)}
    assert str(fresh) in result["refused"]
    assert str(outside) in result["refused"]


def test_without_root_traces_are_not_deleted(tmp_path):
    root = tmp_path / "diagnostics"
    root.mkdir()
    old = root / "old.tracev3"
    _aged(old)
    now = old.stat().st_mtime + MIN_AGE_SECONDS + 10
    result = delete_traces([old], now=now, roots=(root,), privileged=False)
    assert result["failed"] == [str(old)]
    assert result["deleted"] == []
    assert old.exists()


def test_traces_asks_for_the_password_once(monkeypatch):
    calls = []

    def execv(path, argv):
        calls.append((path, argv))
        raise SystemExit(0)

    monkeypatch.setattr(os, "execv", execv)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    with pytest.raises(SystemExit):
        main(["traces", "--confirm", "TRACES"])
    assert calls[0][0] == "/usr/bin/sudo"
    assert "-n" not in calls[0][1]
    assert calls[0][1][-3:] == ["traces", "--confirm", "TRACES"]


def test_root_traces_run_and_a_bare_root_shell_cannot_clean(monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.delenv("SUDO_USER", raising=False)
    monkeypatch.delenv("SUDO_UID", raising=False)
    assert main(["clean", "--demo", "--json"]) == 1
    assert "your user account" in capsys.readouterr().err

    monkeypatch.setattr("jev_clean.infrastructure.system_traces.discover_traces", lambda: [])
    monkeypatch.setattr(
        "jev_clean.infrastructure.system_traces.delete_traces",
        lambda paths: {"deleted": [], "refused": [], "failed": []},
    )
    assert main(["traces", "--confirm", "TRACES"]) == 0
