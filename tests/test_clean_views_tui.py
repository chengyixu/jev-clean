"""Clean TUI separate views: default Trash files, Owner commands (O), and read-only Needs review (V).

Preserves ACTUAL-FILE-REGRESSION invariants:
- Default Clean view shows ONLY actual Trash file/directory paths; A selects ONLY Trash files;
  proposed Trash bytes NEVER include owner-command store upper bounds.
- Owner commands view (O) lists approved owner_prune operations separately with their own selection
  and routes Enter through prepare_selection -> ConfirmScreen (irreversible notice) -> execute_selection.
- Needs review view (V) is strictly read-only: Space/A cannot select items; Enter/I opens InfoScreen.
"""

from dataclasses import replace

import pytest
from test_contracts import candidate
from test_model_owned_judgment import answer
from textual.widgets import DataTable, Static

from jev_clean.domain.models import AuditReport, CleanupResult, ScanReport
from jev_clean.domain.policy import apply_policy
from jev_clean.ui import app as app_mod
from jev_clean.ui.app import JevCleanApp, cleanup_summary
from jev_clean.ui.screens import ConfirmScreen, InfoScreen


async def wait_for(pilot, condition):
    for _ in range(100):
        await pilot.pause(0.05)
        if condition():
            return
    raise AssertionError("TUI did not reach expected state")


def _sample_report(tmp_path):
    trash_file = apply_policy(
        replace(
            candidate(),
            id="trash-1",
            path=str(tmp_path / "Library/Caches/com.demo.app"),
            allocated_bytes=12_000_000,
        ),
        answer("remove"),
    )
    owner_cmd = apply_policy(
        replace(
            candidate(),
            id="cmd-uv",
            path=str(tmp_path / ".cache/uv"),
            operation="owner_prune",
            owner_tool="uv",
            allocated_bytes=4_000_000_000,
        ),
        answer("remove"),
    )
    review_dir = apply_policy(
        replace(
            candidate(),
            id="rev-1",
            path=str(tmp_path / "Library/Developer/Xcode/DerivedData/BigApp"),
            allocated_bytes=9_150_000_000,
            evidence={"storage_namespace": "xcode-derived-data"},
        ),
        answer("review"),
    )
    return AuditReport(
        1,
        "2026-01-01T00:00:00+00:00",
        str(tmp_path),
        "clean",
        ScanReport([owner_cmd, review_dir, trash_file]),
    )


@pytest.mark.asyncio
async def test_owner_commands_view_is_isolated_from_trash_selection_and_runs_confirm_flow(
    tmp_path, monkeypatch
):
    report = _sample_report(tmp_path)
    cmd = next(c for c in report.scan.candidates if c.id == "cmd-uv")
    executed = []
    monkeypatch.setattr(app_mod, "prepare_selection", lambda items, **kw: list(items))
    monkeypatch.setattr(
        app_mod,
        "execute_selection",
        lambda items, **kw: (
            executed.extend(items)
            or CleanupResult(
                completed=1,
                pruned=1,
                operations=[{"owner": "uv", "path": cmd.path, "operation": "owner_prune", "complete": True}],
            )
        ),
    )

    app = JevCleanApp(home=tmp_path)
    async with app.run_test(size=(120, 30)) as pilot:
        app.mode = "clean"
        app.accept_report(report)
        table = app.query_one("#results", DataTable)

        # Default view: Trash files only.
        assert app.clean_view == "trash"
        assert table.row_count == 1
        assert table.get_row_at(0)[1].plain == "~/Library/Caches/com.demo.app"
        await pilot.press("a")
        assert app.selected == {"trash-1"}
        assert app.selected_commands == set()

        # Switch to Owner commands view with 'o'.
        await pilot.press("o")
        assert app.clean_view == "commands"
        assert table.row_count == 1
        assert "uv cache prune" in table.get_row_at(0)[1].plain
        summary = str(app.query_one("#summary", Static).render())
        assert "upper bound" in summary.lower() and "irreversible" in summary.lower()

        # Select owner command without touching Trash selection.
        await pilot.press("space")
        assert app.selected_commands == {"cmd-uv"}
        assert app.selected == {"trash-1"}

        # Enter prepares & opens irreversible ConfirmScreen for ONLY the owner command.
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, ConfirmScreen))
        assert "uv cache prune" in app.screen.detail
        assert "cannot be undone" in app.screen.detail

        # Confirming runs only the owner command and summarizes it honestly (not "0 B moved to Trash").
        await pilot.press("y")
        await wait_for(pilot, lambda: app.stage == "done")
        assert [i.id for i in executed] == ["cmd-uv"]
        done_text = str(app.query_one("#summary", Static).render())
        assert "uv" in done_text and "irreversible" in done_text.lower()


@pytest.mark.asyncio
async def test_needs_review_view_is_strictly_read_only_and_inspectable(tmp_path):
    report = _sample_report(tmp_path)
    app = JevCleanApp(home=tmp_path)
    async with app.run_test(size=(120, 30)) as pilot:
        app.mode = "clean"
        app.accept_report(report)
        table = app.query_one("#results", DataTable)

        await pilot.press("v")
        assert app.clean_view == "review"
        assert table.row_count == 1
        assert "DerivedData/BigApp" in table.get_row_at(0)[1].plain
        summary = str(app.query_one("#summary", Static).render())
        assert "read-only" in summary.lower() and "9.15 GB" in summary

        # Space and A must NEVER select review items.
        await pilot.press("space", "a")
        assert app.selected == set()
        assert app.selected_commands == set()

        # Enter opens read-only InfoScreen (never ConfirmScreen).
        await pilot.press("enter")
        await wait_for(pilot, lambda: isinstance(app.screen, InfoScreen))
        assert "DerivedData/BigApp" in app.screen.message
        assert "review" in app.screen.message.lower()

        # Dismiss InfoScreen, then Esc pops from 'review' view back to default 'trash' view (not menu!).
        await pilot.press("escape")
        await wait_for(pilot, lambda: len(app.screen_stack) == 1)
        await pilot.press("escape")
        assert app.stage == "review"
        assert app.clean_view == "trash"
        assert table.row_count == 1
        assert table.get_row_at(0)[1].plain == "~/Library/Caches/com.demo.app"


def test_cleanup_summary_distinguishes_owner_commands_from_trash_moves():
    only_owner = CleanupResult(
        completed=1,
        moved=0,
        pruned=1,
        staged_bytes=0,
        operations=[{"owner": "brew", "path": "/x", "operation": "owner_prune", "complete": True}],
    )
    text = cleanup_summary(only_owner)
    assert "brew cleanup" in text and "irreversible" in text.lower()
    assert "0 B moved to Trash" not in text

    failed_owner = CleanupResult(
        completed=0,
        moved=0,
        pruned=0,
        staged_bytes=0,
        operations=[{"owner": "brew", "path": "/x", "operation": "owner_prune", "complete": False}],
        failed=["brew: owner cleanup failed"],
    )
    failed_text = cleanup_summary(failed_owner)
    assert "0 owner commands ran" in failed_text and "0 B moved to Trash" not in failed_text


@pytest.mark.asyncio
async def test_view_switch_clears_search_and_owner_filter_and_left_out_deselect_work(tmp_path, monkeypatch):
    trash_file = apply_policy(
        replace(
            candidate(),
            id="trash-1",
            path=str(tmp_path / "Library/Caches/com.demo.app"),
            allocated_bytes=12_000_000,
        ),
        answer("remove"),
    )
    owner_cmd = apply_policy(
        replace(
            candidate(),
            id="cmd-uv",
            path=str(tmp_path / ".cache/uv"),
            operation="owner_prune",
            owner_tool="uv",
            allocated_bytes=4_000_000_000,
        ),
        answer("remove"),
    )
    owner_review = apply_policy(
        replace(
            candidate(),
            id="cmd-pip-rev",
            path=str(tmp_path / "Library/Caches/pip"),
            operation="owner_prune",
            owner_tool="pip",
            allocated_bytes=50_000_000,
        ),
        answer("review"),
    )
    file_review = apply_policy(
        replace(
            candidate(),
            id="file-pip-rev",
            path=str(tmp_path / "Library/Caches/pip"),
            operation="trash",
            allocated_bytes=50_000_000,
        ),
        answer("review"),
    )
    report = AuditReport(
        1,
        "2026-01-01T00:00:00+00:00",
        str(tmp_path),
        "clean",
        ScanReport([owner_cmd, owner_review, file_review, trash_file]),
    )
    # Prepare rejects cmd-uv as now unselectable (e.g. uv became active).
    monkeypatch.setattr(
        app_mod,
        "prepare_selection",
        lambda items, **kw: [replace(i, eligible=False, execution_issue="Owner active") for i in items],
    )

    app = JevCleanApp(home=tmp_path)
    async with app.run_test(size=(120, 30)) as pilot:
        app.mode = "clean"
        app.accept_report(report)
        table = app.query_one("#results", DataTable)

        # Needs review (V) excludes owner_prune duplicates and does not double-count store bytes.
        await pilot.press("v")
        assert table.row_count == 1
        assert "50.00 MB" in str(app.query_one("#summary", Static).render())

        # Active search filter on Trash must clear when switching to Commands (O).
        await pilot.press("f")
        await pilot.press("/")
        search = app.query_one("#search")
        search.value = "nonexistent-filter"
        await pilot.press("enter")
        assert table.row_count == 0
        await pilot.press("o")
        assert search.value == ""
        assert table.row_count == 1

        # Filtering by "~/" in Commands must match both rendered rows and action_all ('a').
        await pilot.press("/")
        search.value = "~/"
        await pilot.press("enter")
        assert table.row_count == 1
        await pilot.press("a")
        assert app.selected_commands == {"cmd-uv"}

        # Preparing a command that became unselectable must clear it from selected_commands and re-render.
        await pilot.press("enter")
        await wait_for(pilot, lambda: app.stage == "review" and not app.busy)
        assert app.selected_commands == set()
        assert table.row_count == 0
