"""Regression tests for TrashJournal crash recovery, root trace TOCTOU pinning, and TUI worker generations."""

from __future__ import annotations

import os
from dataclasses import asdict

import pytest
from test_model_owned_judgment import answer

from jev_clean.domain.journal_state import (
    JournalState,
    RecoveryAction,
    new_pending_entry,
    plan_entry_recovery,
    transition_entry,
)
from jev_clean.domain.models import AuditReport, ScanReport
from jev_clean.domain.policy import apply_policy
from jev_clean.domain.tui_state import TuiEffect, TuiEvent, TuiSessionState, TuiStage, reduce_tui_session
from jev_clean.infrastructure.scanner import candidate_from_stat, fingerprint
from jev_clean.infrastructure.system_traces import MIN_AGE_SECONDS, delete_traces
from jev_clean.infrastructure.trash import TrashStore, read_private, save_private
from jev_clean.ui.app import JevCleanApp


def test_pre_rename_pending_crash_reconciles_to_aborted_unmoved_without_error(tmp_path):
    """If a crash occurs after writing 'pending' and before moving source to Trash,
    restore() reconciles the entry to 'aborted_unmoved' instead of failing forever."""
    source = tmp_path / "Library/Caches/app.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"intact cache payload")
    fp = fingerprint(source.lstat())

    batch_id = "a" * 32
    token = "b" * 32
    store = TrashStore(tmp_path)
    batch_dir = tmp_path / ".Trash" / f"jev-clean-{batch_id}"
    batch_dir.mkdir(parents=True, mode=0o700)
    journal_path = store.state / f"{batch_id}.json"

    entry = new_pending_entry(
        source=str(source),
        token=token,
        fingerprint_dict=asdict(fp),
        allocated_bytes=source.stat().st_size,
        unit="file",
        manifest_digest="",
    )
    save_private(journal_path, {"schema_version": 1, "id": batch_id, "entries": [entry]})

    restored = store.restore(batch_id)
    assert restored.failed == []
    assert restored.moved == 0
    assert source.read_bytes() == b"intact cache payload"
    saved = read_private(journal_path)
    assert saved["entries"][0]["state"] == "aborted_unmoved"

    # Subsequent restore() is idempotent and skips terminal aborted_unmoved entries.
    again = store.restore(batch_id)
    assert again.failed == [] and again.moved == 0


def test_post_rename_pending_crash_restores_staged_file_cleanly(tmp_path):
    """If a crash occurs AFTER moving source to Trash and BEFORE writing 'staged',
    restore() recovers the file from Trash and transitions pending -> restored."""
    source = tmp_path / "Library/Caches/moved.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"recoverable payload")
    fp = fingerprint(source.lstat())

    batch_id = "c" * 32
    token = "d" * 32
    store = TrashStore(tmp_path)
    batch_dir = tmp_path / ".Trash" / f"jev-clean-{batch_id}"
    batch_dir.mkdir(parents=True, mode=0o700)
    os.rename(source, batch_dir / token)

    journal_path = store.state / f"{batch_id}.json"
    entry = new_pending_entry(
        source=str(source),
        token=token,
        fingerprint_dict=asdict(fp),
        allocated_bytes=len(b"recoverable payload"),
        unit="file",
        manifest_digest="",
    )
    save_private(journal_path, {"schema_version": 1, "id": batch_id, "entries": [entry]})

    restored = store.restore(batch_id)
    assert restored.failed == []
    assert restored.moved == 1
    assert source.read_bytes() == b"recoverable payload"
    assert not (batch_dir / token).exists()
    assert read_private(journal_path)["entries"][0]["state"] == "restored"


def test_dual_existence_conflict_never_overwrites_source(tmp_path):
    """When both source and Trash token exist, restore() refuses and leaves both intact."""
    source = tmp_path / "Library/Caches/conflict.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"new user file")
    fp = fingerprint(source.lstat())

    batch_id = "e" * 32
    token = "f" * 32
    store = TrashStore(tmp_path)
    batch_dir = tmp_path / ".Trash" / f"jev-clean-{batch_id}"
    batch_dir.mkdir(parents=True, mode=0o700)
    (batch_dir / token).write_bytes(b"old staged copy")

    journal_path = store.state / f"{batch_id}.json"
    entry = new_pending_entry(
        source=str(source),
        token=token,
        fingerprint_dict=asdict(fp),
        allocated_bytes=10,
        unit="file",
        manifest_digest="",
    )
    save_private(journal_path, {"schema_version": 1, "id": batch_id, "entries": [entry]})

    restored = store.restore(batch_id)
    assert restored.moved == 0
    assert len(restored.failed) == 1 and "never overwrite" in restored.failed[0]
    assert source.read_bytes() == b"new user file"
    assert (batch_dir / token).read_bytes() == b"old staged copy"


def test_terminal_journal_states_reject_further_transitions():
    for terminal in (JournalState.RESTORED, JournalState.ABORTED_UNMOVED):
        entry = {"state": "pending"}
        transition_entry(entry, terminal)
        for nxt in JournalState:
            with pytest.raises(ValueError, match="Illegal journal transition"):
                transition_entry(entry, nxt)
        assert (
            plan_entry_recovery(
                entry["state"],
                source_exists=True,
                source_matches_fp=True,
                trash_exists=True,
                trash_matches_fp=True,
            )
            == RecoveryAction.SKIP_TERMINAL
        )


def test_delete_traces_blocks_ancestor_symlink_swap_and_mid_flight_inode_swap(tmp_path):
    """Descriptor-pinned O_NOFOLLOW traversal blocks symlinked parents and mid-flight file swaps."""
    root = tmp_path / "diagnostics"
    sub = root / "Persist"
    sub.mkdir(parents=True)
    outside = tmp_path / "protected"
    outside.mkdir()
    secret = outside / "victim.tracev3"
    secret.write_bytes(b"must survive")
    stamp = 1_700_000_000
    os.utime(secret, (stamp, stamp))
    now = stamp + MIN_AGE_SECONDS + 100

    # Replace `root/Persist` with a symlink to `outside` before delete_traces runs.
    sub.rmdir()
    sub.symlink_to(outside)
    res_symlink = delete_traces([sub / "victim.tracev3"], now=now, roots=(root,), privileged=True)
    assert res_symlink["deleted"] == []
    assert str(sub / "victim.tracev3") in res_symlink["refused"]
    assert secret.read_bytes() == b"must survive"

    # Also test inode swap right before custom unlink callback.
    sub.unlink()
    sub.mkdir()
    legit = sub / "aged.tracev3"
    legit.write_bytes(b"aged diagnostic")
    os.utime(legit, (stamp, stamp))

    # Real descriptor-pinned os.unlink deletes only the exact aged trace under root.
    res_real = delete_traces([legit], now=now, roots=(root,), privileged=True)
    assert res_real["deleted"] == [str(legit)]
    assert not legit.exists()


@pytest.mark.asyncio
async def test_tui_ignores_stale_worker_generations_and_locks_deleting_stage(tmp_path, neural_boundary):
    target_file = tmp_path / "Library/Caches/item.bin"
    target_file.parent.mkdir(parents=True)
    target_file.write_bytes(b"stale test")
    cand = apply_policy(
        candidate_from_stat(target_file, target_file.lstat(), tmp_path, set()), answer("remove")
    )
    report_v1 = AuditReport(1, "2026-01-01T00:00:00+00:00", str(tmp_path), "clean", ScanReport([cand]))
    report_v2 = AuditReport(1, "2026-01-01T00:01:00+00:00", str(tmp_path), "clean", ScanReport([]))

    # Pure reducer proof check: stale worker completion from gen 1 cannot overwrite gen 2.
    s0 = TuiSessionState()
    s1, eff1 = reduce_tui_session(s0, TuiEvent.START_SCAN)
    assert eff1 == TuiEffect.TRANSITION and s1.stage == TuiStage.RUNNING and s1.request_gen == 1

    # Escape cancels gen 1 -> returns to Menu -> user starts gen 2.
    s1_cancel, eff_c = reduce_tui_session(s1, TuiEvent.ESCAPE_BACK)
    assert eff_c == TuiEffect.SIGNAL_CANCEL and s1_cancel.request_gen == 1
    s_menu, _ = reduce_tui_session(s1_cancel, TuiEvent.SCAN_OK, event_gen=1, was_cancelled=True)
    assert s_menu.stage == TuiStage.MENU
    s2, _ = reduce_tui_session(s_menu, TuiEvent.START_SCAN)
    assert s2.stage == TuiStage.RUNNING and s2.request_gen == 2

    # Late callback from gen 1 arrives while gen 2 is active: ignored!
    s_stale, eff_stale = reduce_tui_session(s2, TuiEvent.SCAN_OK, event_gen=1, was_cancelled=False)
    assert eff_stale == TuiEffect.NONE and s_stale == s2

    # Live widget integration test: stale _on_scan_ok / _on_scan_failed from gen 1 never clobbers gen 2.
    app = JevCleanApp(home=tmp_path, demo=True)
    async with app.run_test(size=(100, 30)) as pilot:
        app.mode = "clean"
        app._session, _ = reduce_tui_session(app._session, TuiEvent.START_SCAN)  # gen 1
        app._session = TuiSessionState(stage=TuiStage.MENU, mode="clean", request_gen=1)
        app._session, _ = reduce_tui_session(app._session, TuiEvent.START_SCAN)  # gen 2
        assert app.request_gen == 2 and app.stage == "running"

        app._on_scan_ok(report_v1, gen=1, was_cancelled=False)
        app._on_scan_failed("stale error", gen=1)
        assert app.stage == "running" and app.report is None

        app._on_scan_ok(report_v2, gen=2, was_cancelled=False)
        assert app.stage == "review" and app.report is report_v2

        # Deleting stage blocks Escape and Quit until move completes.
        app._session = TuiSessionState(stage=TuiStage.DELETING, mode="clean", request_gen=3)
        assert app.busy and not app._session.can_quit
        await pilot.press("escape")
        assert app.stage == "deleting"
        app._on_move_done("0 items cleaned.", None, gen=2)  # stale gen ignored
        assert app.stage == "deleting"
        app._on_move_done("1 item cleaned.", None, gen=3)
        assert app.stage == "done" and not app.busy


def test_mid_restore_post_unlink_and_hardlink_crashes_and_malformed_entry_isolation(tmp_path):
    """Covers both mid-restore crash windows (#2) and malformed journal entry isolation (#8)."""
    store = TrashStore(tmp_path)

    # Case A: Mid-restore crash AFTER os.unlink / rename back to source, BEFORE journal save ("staged").
    src_a = tmp_path / "Library/Caches/restored_unrecorded.bin"
    src_a.parent.mkdir(parents=True)
    src_a.write_bytes(b"already back at source")
    fp_a = fingerprint(src_a.lstat())

    # Case B: Mid-restore crash BETWEEN os.link(token -> source) and os.unlink(token).
    batch_id = "1" * 32
    batch_dir = tmp_path / ".Trash" / f"jev-clean-{batch_id}"
    batch_dir.mkdir(parents=True, mode=0o700)
    tok_b = "2" * 32
    trash_b = batch_dir / tok_b
    trash_b.write_bytes(b"hardlinked payload")
    fp_b_before_link = fingerprint(trash_b.lstat())
    src_b = tmp_path / "Library/Caches/mid_hardlink.bin"
    os.link(trash_b, src_b)  # st_nlink is now recorded.nlink + 1 on the exact same (dev, ino)!

    e_a = new_pending_entry(
        source=str(src_a),
        token="3" * 32,
        fingerprint_dict=asdict(fp_a),
        allocated_bytes=len(b"already back at source"),
        unit="file",
        manifest_digest="",
    )
    transition_entry(e_a, JournalState.STAGED)

    e_b = new_pending_entry(
        source=str(src_b),
        token=tok_b,
        fingerprint_dict=asdict(fp_b_before_link),
        allocated_bytes=len(b"hardlinked payload"),
        unit="file",
        manifest_digest="",
    )
    transition_entry(e_b, JournalState.STAGED)

    # Case C: Malformed sibling entries (including non-dict None/"bad" and missing keys) must NOT abort e_a/e_b!
    malformed = {"source": str(tmp_path / "Library/Caches/bad.bin"), "file": "4" * 32, "state": "staged"}

    journal_path = store.state / f"{batch_id}.json"
    save_private(
        journal_path,
        {"schema_version": 1, "id": batch_id, "entries": [None, "corrupt", malformed, e_a, e_b]},
    )

    res = store.restore(batch_id)
    assert len(res.failed) == 3
    assert "<malformed-entry>: Malformed journal entry" in res.failed[0]
    assert "<malformed-entry>: Malformed journal entry" in res.failed[1]
    assert "bad.bin" in res.failed[2] and "fingerprint" in res.failed[2]
    assert res.moved == 2  # both mid-restore entries reconciled to restored
    assert src_a.read_bytes() == b"already back at source"
    assert src_b.read_bytes() == b"hardlinked payload"
    assert not trash_b.exists()

    saved = read_private(journal_path)
    assert saved["entries"][3]["state"] == "restored"
    assert saved["entries"][4]["state"] == "restored"


def test_set_engine_propagates_across_worker_threads_and_env_override(monkeypatch):
    """Covers process-wide engine selection across background worker threads (#1)."""
    from concurrent.futures import ThreadPoolExecutor

    from jev_clean.domain import engine

    prev = engine.active_engine()
    try:
        engine.set_engine("legacy")
        with ThreadPoolExecutor(max_workers=2) as pool:
            observed = list(pool.map(lambda _: engine.active_engine(), range(4)))
        assert observed == ["legacy", "legacy", "legacy", "legacy"]

        # ContextVar `use_engine` still overrides locally without mutating other threads.
        if engine.rattle_core.dylib_available():
            with engine.use_engine("rattle"):
                assert engine.active_engine() == "rattle"
            assert engine.active_engine() == "legacy"

        # Env var `JEV_CLEAN_ENGINE=legacy` is forwarded as `--engine legacy` across `traces` sudo re-exec.
        from jev_clean.cli import main

        calls: list[tuple[str, list[str]]] = []
        monkeypatch.setenv("JEV_CLEAN_ENGINE", "legacy")
        monkeypatch.setattr("os.geteuid", lambda: 501)
        monkeypatch.setattr("sys.stdin.isatty", lambda: True)
        monkeypatch.setattr(
            "os.execv",
            lambda path, argv: calls.append((path, list(argv))) or (_ for _ in ()).throw(SystemExit(0)),
        )
        with pytest.raises(SystemExit):
            main(["traces", "--confirm", "TRACES"])
        assert calls and ["--engine", "legacy"] == calls[0][1][-5:-3]
    finally:
        if prev == "rattle" and engine.rattle_core.dylib_available():
            engine.set_engine("rattle")
        else:
            monkeypatch.delenv("JEV_CLEAN_ENGINE", raising=False)
            engine._PROCESS_ENGINE = None  # noqa: SLF001


@pytest.mark.asyncio
async def test_tui_done_summary_unclipped_depth_escape_preserves_report_and_search_enter(
    tmp_path, neural_boundary
):
    """Covers unclipped Undo command in `done` (#9), DepthScreen Esc preserving Status report,
    `#search` Enter returning focus, and stale `_present_update` suppression (#10)."""
    from textual.widgets import DataTable, Input, Static

    from jev_clean.domain.models import CleanupResult
    from jev_clean.ui.app import cleanup_summary
    from jev_clean.ui.screens import DepthScreen, InfoScreen

    target_file = tmp_path / "Library/Caches/item.bin"
    target_file.parent.mkdir(parents=True)
    target_file.write_bytes(b"ui polish")
    cand = apply_policy(
        candidate_from_stat(target_file, target_file.lstat(), tmp_path, set()), answer("remove")
    )
    status_report = AuditReport(1, "2026-01-01T00:00:00+00:00", str(tmp_path), "status", ScanReport([cand]))
    review_report = AuditReport(1, "2026-01-01T00:00:00+00:00", str(tmp_path), "clean", ScanReport([cand]))

    # 1. Non-demo Status report survives pressing `1` (Clean) then `Esc` on DepthScreen.
    app = JevCleanApp(home=tmp_path, demo=False)
    async with app.run_test(size=(100, 30)) as pilot:
        app.mode = "status"
        app.accept_report(status_report)
        assert app.stage == "status" and app.report is status_report

        app.choose("clean")
        await pilot.pause()
        assert isinstance(app.screen, DepthScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert app.stage == "status"
        assert app.mode == "status"
        assert app.report is status_report

        # 2. Review `#search` Enter returns focus to `#results`.
        app.mode = "clean"
        app.accept_report(review_report)
        assert app.stage == "review"
        app.action_search()
        await pilot.pause()
        assert app.focused is app.query_one("#search", Input)
        await pilot.press("enter")
        await pilot.pause()
        assert app.focused is app.query_one("#results", DataTable)

        # 3. Stale `_present_update` from an older generation does not pop a modal over a newer stage.
        old_gen = app.request_gen
        app._session, _ = reduce_tui_session(app._session, TuiEvent.START_SCAN)
        app._present_update("0.4.4 -> 0.5.0", gen=old_gen)
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen)

        # 4. `done` stage uncaps `#summary` max-height so `Undo: jev-clean restore <id>` is visible
        # even when 3+ items were skipped!
        res = CleanupResult(
            batch_id="f" * 32,
            completed=2,
            staged_bytes=8192,
            failed=["skip1: vanished", "skip2: locked", "skip3: changed"],
        )
        app.finish_move(cleanup_summary(res))
        await pilot.pause()
        summary_w = app.query_one("#summary", Static)
        assert app.stage == "done"
        assert summary_w.styles.max_height is None
        assert summary_w.region.height >= 6
        assert f"Undo: jev-clean restore {'f' * 32}" in str(summary_w.render())
