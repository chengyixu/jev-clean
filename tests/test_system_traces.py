"""Root may delete only aged diagnostic files, and nothing else."""

import os
from pathlib import Path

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


def test_without_root_traces_call_sudo_unlink_and_keep_the_file_on_failure(tmp_path):
    root = tmp_path / "diagnostics"
    root.mkdir()
    old = root / "old.tracev3"
    _aged(old)
    now = old.stat().st_mtime + MIN_AGE_SECONDS + 10
    calls = []

    def sudo(argv, **_kwargs):
        calls.append(argv)
        return type("Result", (), {"returncode": 1})()

    result = delete_traces([old], now=now, roots=(root,), privileged=False, sudo=sudo)
    assert calls == [["/usr/bin/sudo", "-n", "/usr/bin/unlink", str(old)]]
    assert result["failed"] == [str(old)]
    assert old.exists()


def test_root_can_run_traces_and_cannot_run_the_model(monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    assert main(["clean", "--demo", "--json"]) == 1
    assert "Root may run only" in capsys.readouterr().err

    monkeypatch.setattr("jev_clean.infrastructure.system_traces.discover_traces", lambda: [])
    monkeypatch.setattr(
        "jev_clean.infrastructure.system_traces.delete_traces",
        lambda paths: {"deleted": [], "refused": [], "failed": []},
    )
    assert main(["traces", "--confirm", "TRACES"]) == 0
