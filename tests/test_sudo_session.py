"""A sudo session cleans the account that typed the password, not /var/root."""

import os
import pwd
from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path

from cache_fixtures import declare_cache
from test_model_owned_judgment import answer

from jev_clean.cli import main
from jev_clean.domain.policy import apply_policy
from jev_clean.infrastructure import owner_tools
from jev_clean.infrastructure.operator import operator_home
from jev_clean.infrastructure.owner_execution import prune_selected
from jev_clean.infrastructure.scanner import candidate_from_stat
from jev_clean.infrastructure.trash import TrashStore


def _sudo(monkeypatch):
    record = pwd.getpwuid(os.getuid())
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setenv("SUDO_USER", record.pw_name)
    monkeypatch.setenv("SUDO_UID", str(record.pw_uid))
    monkeypatch.setenv("SUDO_GID", str(record.pw_gid))
    return record


def test_sudo_home_is_the_invoking_user(monkeypatch):
    record = _sudo(monkeypatch)
    assert operator_home() == Path(record.pw_dir)
    assert os.environ["HOME"] == record.pw_dir


def test_sudo_clean_uses_that_home(monkeypatch):
    record = _sudo(monkeypatch)
    seen = {}

    def audit(home, *_args, **_kwargs):
        seen["home"] = home

        class Report:
            def to_dict(self):
                return {"ok": True}

        return Report()

    monkeypatch.setattr("jev_clean.cli.audit", audit)
    monkeypatch.setattr("jev_clean.cli.single_run", lambda _home: nullcontext())
    assert main(["clean", "--json"]) == 0
    assert seen["home"] == Path(record.pw_dir)


def test_sudo_session_moves_and_restores_the_users_file(tmp_path, monkeypatch):
    _sudo(monkeypatch)
    home = tmp_path / "home"
    home.mkdir()
    path = home / "project/generated.sqlite"
    declare_cache(path.parent)
    path.write_bytes(b"synthetic disposable database")
    item = apply_policy(candidate_from_stat(path, path.stat(), home, set()), answer("remove"))
    store = TrashStore(home)
    result = store.move([item], open_paths=set())
    assert result.moved == 1, result.failed
    journal = next((home / ".local/state/jev-clean").glob("*.json"))
    assert journal.stat().st_uid == os.getuid()
    assert store.restore(result.batch_id).moved == 1
    assert path.read_bytes() == b"synthetic disposable database"


def test_sudo_runs_the_owner_command_as_the_invoking_user(tmp_path, monkeypatch):
    record = _sudo(monkeypatch)
    path = tmp_path / "cache"
    path.mkdir()
    item = replace(
        apply_policy(candidate_from_stat(path, path.stat(), tmp_path, set()), answer("remove")),
        unit="directory",
        operation="owner_prune",
        owner_tool="uv",
    )
    monkeypatch.setattr(
        owner_tools,
        "owner_observations",
        lambda: [
            {
                "owner": "uv",
                "path": str(path),
                "argv": ["/installed/uv", "cache", "prune"],
                "operation": "owner_prune",
                "active": False,
                "state": "idle",
            }
        ],
    )
    calls = []

    def runner(argv, **_kwargs):
        calls.append(argv)

        class Result:
            returncode = 0
            stdout = ""
            stderr = ""

        return Result()

    assert prune_selected(item, runner=runner)["complete"] is True
    assert calls == [["/usr/bin/sudo", "-u", record.pw_name, "-H", "--", "/installed/uv", "cache", "prune"]]
