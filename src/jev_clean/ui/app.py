"""Minimal sequential terminal: choose → logs → model judgments → human selection."""

from __future__ import annotations

import threading
import warnings
from pathlib import Path
from typing import Literal, cast

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Input, OptionList, RichLog, Static

from jev_clean.application.service import (
    audit,
    execute_selection,
    memory_record,
    merge_status,
    prepare_selection,
    save_plan,
)
from jev_clean.domain.models import (
    AuditReport,
    Cancelled,
    Candidate,
    CleanupResult,
    human_bytes,
    ordered_candidates,
)
from jev_clean.domain.storage_map import MapEntry, recommended_ids, storage_map, toggle_selection
from jev_clean.domain.tui_state import (
    ModeName,
    StageName,
    TuiEffect,
    TuiEvent,
    TuiSessionState,
    begin_drill_in,
    choose_mode,
    force_stage,
    reduce_tui_session,
    set_session_expanding,
    set_session_mode,
)
from jev_clean.infrastructure import native
from jev_clean.infrastructure.owner_tools import action_label
from jev_clean.infrastructure.trash import TrashStore
from jev_clean.infrastructure.update import check_update
from jev_clean.ui.screens import ConfirmScreen, DepthScreen, InfoScreen
from jev_clean.ui.storage_map import StorageMap

CleanView = Literal["trash", "commands", "review"]

HELP = """1 Clean    2 Status
↑↓ / j k   Move    Space select    A all    N none
Enter      Delete / run / inspect  Esc back
Clean views  F files · O owner commands · V needs review (read-only)
Status     Click/Enter drill down · A recommendations · D review selection
/ filter   I file details   S number source   R rescan
E export   H history   U update
Q quit

Select items with Space, then Enter to confirm moving them to Trash.
Owner commands (O) run the tool's own cleanup and cannot be undone.
Technical details are available in the JSON export."""


def cleanup_summary(result: CleanupResult) -> str:
    """What happened to every confirmed item: cleaned, skipped with its reason, and how to undo."""
    owner_only = result.moved == 0 and (result.pruned > 0 or bool(result.operations))
    if result.pruned > 0 or owner_only:
        tools = (
            ", ".join(action_label(op.get("owner", "")) for op in result.operations if op.get("complete"))
            or "owner cleanup"
        )
        noun = "command" if result.pruned == 1 else "commands"
        if result.moved == 0:
            detail = f" ({tools}; irreversible)" if result.pruned > 0 else ""
            lines = [f"{result.pruned} owner {noun} ran{detail}."]
        else:
            lines = [
                f"{result.completed} items cleaned ({result.moved} moved to Trash · {human_bytes(result.staged_bytes)}; "
                f"{result.pruned} owner {noun} ran: {tools})."
            ]
    else:
        lines = [
            f"{result.completed} {'item' if result.completed == 1 else 'items'} cleaned"
            f" ({human_bytes(result.staged_bytes)} moved to Trash)."
        ]
    if result.failed:
        lines.append(f"{len(result.failed)} skipped; nothing else was affected:")
        lines.extend(f"  {reason}" for reason in result.failed)
    if result.batch_id:
        lines.append(f"Undo: jev-clean restore {result.batch_id}")
    return "\n".join(lines)


class JevCleanApp(App):
    TITLE = "jev-clean"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: #171717; color: #dedede; padding: 1 2; }
    #title { height: 2; text-style: bold; }
    #menu { height: 2; border: none; padding: 0; background: #171717; }
    #menu > .option-list--option-highlighted { background: #303030; color: #ffffff; }
    #summary { height: auto; margin-bottom: 1; }
    #trace { height: 1fr; border: none; background: #171717; }
    #results { height: 1fr; border: none; background: #171717; }
    DataTable > .datatable--cursor { background: #383838; color: #ffffff; text-style: bold; }
    #search { height: 3; border: none; background: #252525; }
    #hint { height: 1; margin-top: 1; color: #999999; }
    .question { width: 60; max-width: 95%; height: auto; padding: 1 2; background: #202020; border: solid #666666; }
    .question-title { text-style: bold; margin-bottom: 1; }
    ModalScreen { align: center middle; background: #000000 60%; }
    .answers { height: 3; margin-top: 1; }
    Button { width: 12; min-width: 8; border: none; background: #303030; margin-right: 2; }
    Button:focus { background: #555555; text-style: bold; }
    """
    BINDINGS = [
        Binding(key, action, label, show=False)
        for key, action, label in [
            ("1", "clean", "Clean"),
            ("2", "status", "Status"),
            ("space", "toggle_item", "Select"),
            ("a,A", "all", "All"),
            ("n", "none", "None"),
            ("enter", "review", "Review"),
            ("d", "delete_selection", "Review selection"),
            ("f", "view_trash", "Files"),
            ("o", "view_commands", "Owner commands"),
            ("v", "view_review", "Needs review"),
            ("/", "search", "Filter"),
            ("?", "help", "Help"),
            ("r", "rescan", "Rescan"),
            ("u", "update", "Update"),
            ("e", "export", "Export"),
            ("h", "history", "History"),
            ("i", "details", "Details"),
            ("s", "source", "Source"),
            ("j", "down", "Down"),
            ("k", "up", "Up"),
            ("escape", "cancel", "Back"),
            ("q", "quit", "Quit"),
        ]
    ]

    def __init__(self, *, home: Path | None = None, demo: bool = False, initial: str | None = None):
        super().__init__()
        self.home = home or Path.home()
        self.demo = demo
        self.initial = initial
        self._session = TuiSessionState()
        self._gen_cancels: dict[int, threading.Event] = {0: threading.Event()}
        self._update_busy = False
        self.report: AuditReport | None = None
        self.map_root: MapEntry | None = None  # built once per report; filters and selection only redraw
        self.clean_view: CleanView = "trash"
        self.selected: set[str] = set()
        self.selected_commands: set[str] = set()
        self.candidate_by_id: dict[str, Candidate] = {}
        self.scope: list[Path] | None = None
        self.deep = False

    @property
    def stage(self) -> StageName:
        return self._session.stage_name

    @property
    def mode(self) -> ModeName:
        return self._session.mode

    @mode.setter
    def mode(self, value: str) -> None:
        if value not in ("welcome", "clean", "status"):
            raise ValueError(f"Unknown TUI mode: {value!r}")
        self._session = set_session_mode(self._session, cast(ModeName, value))

    @property
    def expanding(self) -> str | None:
        return self._session.expanding

    @expanding.setter
    def expanding(self, value: str | None) -> None:
        self._session = set_session_expanding(self._session, value)

    @property
    def busy(self) -> bool:
        return self._session.busy

    @busy.setter
    def busy(self, value: bool) -> None:
        if value and not self._session.busy:
            self._session = force_stage(self._session, "running")
        elif not value and self._session.busy:
            quiescent: StageName = (
                "review" if self.mode == "clean" else "status" if self.mode == "status" else "menu"
            )
            self._session = force_stage(self._session, quiescent)

    @property
    def request_gen(self) -> int:
        return self._session.request_gen

    @property
    def cancel_event(self) -> threading.Event:
        return self._gen_cancels.setdefault(self._session.request_gen, threading.Event())

    def _new_gen_cancel(self, gen: int) -> threading.Event:
        # Keep only the active generation's event plus any in-flight event references held by workers.
        ev = threading.Event()
        self._gen_cancels = {gen: ev}
        return ev

    def on_unmount(self) -> None:
        for ev in self._gen_cancels.values():
            ev.set()

    def compose(self) -> ComposeResult:
        yield Static("jev-clean", id="title", markup=False)
        yield OptionList("1. Clean", "2. Status", id="menu")
        yield Static("", id="summary", markup=False)
        yield RichLog(id="trace", markup=False, wrap=True, auto_scroll=True, max_lines=500)
        yield Input(placeholder="Filter", id="search")
        yield DataTable(id="results", show_header=False, cursor_type="row")
        yield StorageMap()
        yield Static("↑↓ Enter · q quit", id="hint", markup=False)

    def on_mount(self) -> None:
        self._apply_stage_widgets("menu")
        if self.initial:
            self.choose(self.initial)

    def show_stage(self, stage: StageName) -> None:
        self._session = force_stage(self._session, stage)
        self._apply_stage_widgets(self._session.stage_name)

    def _apply_stage_widgets(self, stage: StageName) -> None:
        if not self.is_running and not self.query("#menu"):
            return
        self.query_one("#menu").display = stage == "menu"
        self.query_one("#trace").display = stage in ("running", "preparing", "deleting", "error")
        self.query_one("#results").display = stage == "review"
        self.query_one(StorageMap).display = stage == "status"
        self.query_one("#search").display = False
        summary_widget = self.query_one("#summary")
        summary_widget.display = stage not in ("menu", "running", "preparing", "deleting")
        summary_widget.styles.max_height = None if stage in ("done", "error") else 3
        self.query_one("#title", Static).update(
            "jev-clean" if stage == "menu" else self.mode.title() + (" (demo)" if self.demo else "")
        )
        review_hint = "Space select · a all · Enter delete"
        if self.clean_view == "commands":
            review_hint = "Space select · a all · Enter run command · f files · v review · Esc files"
        elif self.clean_view == "review":
            review_hint = "Read-only · Enter/i details · f files · o commands · Esc files"
        else:
            extras = []
            if self.report:
                cmd_count = sum(
                    c.selectable and c.operation == "owner_prune" for c in self.report.scan.candidates
                )
                rev_count = sum(
                    c.operation == "trash" and c.decision is not None and c.decision.choice == "review"
                    for c in self.report.scan.candidates
                )
                if cmd_count:
                    extras.append(f"o commands ({cmd_count})")
                if rev_count:
                    extras.append(f"v review ({rev_count})")
            if extras:
                review_hint += " · " + " · ".join(extras)
            review_hint += " · Esc back"
        hints = {
            "menu": "↑↓ Enter · q quit",
            "running": "Esc cancel",
            "preparing": "Checking selected resource contents… · Esc cancel",
            "deleting": "Finishing…",
            "review": review_hint,
            "status": "Click/Enter open · Space select · a recommended · d review · Esc back",
            "error": "Esc back",
            "done": "Esc back",
        }
        self.query_one("#hint", Static).update(hints.get(stage, "Esc back"))
        if stage == "menu":
            self.query_one("#menu", OptionList).focus()
        elif stage == "status":
            self.query_one("#map-list", OptionList).focus()
        elif stage == "review":
            self.query_one("#results", DataTable).focus()
        else:
            self.query_one("#trace", RichLog).focus()

    def _clear_report_state(self) -> None:
        self.report = None
        self.map_root = None
        self.clean_view = "trash"
        self.selected.clear()
        self.selected_commands.clear()
        self.candidate_by_id.clear()
        self.scope = None

    @on(OptionList.OptionSelected, "#menu")
    def menu_selected(self, event: OptionList.OptionSelected) -> None:
        self.choose("clean" if event.option_index == 0 else "status")

    def choose(self, mode: str) -> None:
        if mode not in ("clean", "status") or self.busy:
            return
        if mode == "clean" and not self.demo:
            self.push_screen(DepthScreen(), self.depth_selected)
            return
        chosen = choose_mode(self._session, cast((ModeName), mode))  # type: ignore[arg-type]
        if chosen is None:
            return
        self._session = chosen
        self._clear_report_state()
        self.query_one("#search", Input).value = ""
        self.start_scan(False)

    def depth_selected(self, deep: bool | None) -> None:
        if deep is None:
            if self.report is None:
                self.show_stage("menu")
            else:
                self._apply_stage_widgets(self.stage)
            return
        chosen = choose_mode(self._session, "clean")
        if chosen is None:
            return
        self._session = chosen
        self._clear_report_state()
        self.query_one("#search", Input).value = ""
        if deep:
            try:
                with self.suspend():
                    authorized = native.authorize()
            except (Exception, KeyboardInterrupt):
                authorized = False
            if not authorized:
                next_state, eff = reduce_tui_session(self._session, TuiEvent.SUDO_CANCELLED)
                if eff != TuiEffect.NONE:
                    self._session = next_state
                    self.query_one("#summary", Static).update("Sudo cancelled.")
                    self._apply_stage_widgets(self.stage)
                return
        self.start_scan(deep)

    def start_scan(self, deep: bool) -> None:
        next_state, eff = reduce_tui_session(self._session, TuiEvent.START_SCAN)
        if eff == TuiEffect.NONE:
            return
        self.deep = deep
        self._session = next_state
        gen = self._session.request_gen
        cancel_ev = self._new_gen_cancel(gen)
        self.query_one("#trace", RichLog).clear()
        self._apply_stage_widgets(self.stage)
        self.scan_worker(deep, gen, cancel_ev, self.mode, self.scope)

    @work(thread=True)
    def scan_worker(
        self,
        deep: bool,
        gen: int,
        cancel_ev: threading.Event,
        mode: str,
        scope: list[Path] | None,
    ) -> None:
        try:
            with warnings.catch_warnings(record=True) as captured:
                report = audit(
                    self.home,
                    mode,
                    deep=deep,
                    demo=self.demo,
                    roots=scope,
                    progress=lambda line: self._thread_trace(line, gen),
                    cancelled=cancel_ev.is_set,
                )
            if captured:
                report.diagnostics["model_warnings"] = [str(w.message) for w in captured]
            if self.is_running:
                self.call_from_thread(self._on_scan_ok, report, gen, cancel_ev.is_set())
        except Exception as error:
            if self.is_running:
                self.call_from_thread(self._on_scan_failed, str(error), gen)

    def _thread_trace(self, line: str, gen: int) -> None:
        if self.is_running:
            self.call_from_thread(self._trace_if_current, line, gen)

    def _trace_if_current(self, line: str, gen: int) -> None:
        if self.is_running and gen == self._session.request_gen:
            self.trace(line)

    def trace(self, line: str) -> None:
        if self.is_running or self.query("#trace"):
            self.query_one("#trace", RichLog).write(Text(line))

    def _on_scan_failed(self, message: str, gen: int) -> None:
        if not self.is_running:
            return
        next_state, eff = reduce_tui_session(
            self._session,
            TuiEvent.SCAN_ERR,
            event_gen=gen,
            has_report=self.report is not None,
        )
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        if eff == TuiEffect.PRESERVE_DRILL_PARENT:
            self.scope = None
            self._apply_stage_widgets(self.stage)
            self.query_one("#summary", Static).update("Drill-in failed: " + message)
            return
        self._clear_report_state()
        self.query_one("#summary", Static).update("Stopped: " + message)
        self.trace(message)
        self._apply_stage_widgets(self.stage)

    def scan_failed(self, message: str) -> None:
        """Direct helper used by callers/tests without an explicit generation."""
        if not self._session.busy:
            self._clear_report_state()
            self.query_one("#summary", Static).update("Stopped: " + message)
            self.trace(message)
            self.show_stage("error")
            return
        self._on_scan_failed(message, self._session.request_gen)

    def _on_scan_ok(self, report: AuditReport, gen: int, was_cancelled: bool) -> None:
        if not self.is_running:
            return
        expanded = self._session.expanding
        next_state, eff = reduce_tui_session(
            self._session,
            TuiEvent.SCAN_OK,
            event_gen=gen,
            was_cancelled=was_cancelled,
            has_report=self.report is not None,
        )
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        if eff == TuiEffect.PRESERVE_DRILL_PARENT:
            self.scope = None
            self._apply_stage_widgets(self.stage)
            self.query_one("#summary", Static).update("Drill-in cancelled")
            return
        if eff == TuiEffect.CLEAR_REPORT:
            self._clear_report_state()
            self._apply_stage_widgets(self.stage)
            return
        self._install_report(report, expanded=expanded)

    def accept_report(self, report: AuditReport) -> None:
        """Accept a report directly (supports unit-test injection as well as active scans)."""
        if self._session.stage_name == "running":
            self._on_scan_ok(report, self._session.request_gen, self.cancel_event.is_set())
            return
        expanded = self._session.expanding
        target_stage: StageName = "review" if self.mode == "clean" else "status"
        self._session = force_stage(self._session, target_stage)
        self._install_report(report, expanded=expanded)

    def _install_report(self, report: AuditReport, *, expanded: str | None) -> None:
        if expanded and self.report:
            report = merge_status(self.report, report, expanded)
        else:
            self.query_one(StorageMap).stack = []
            self.query_one(StorageMap).current = self.query_one(StorageMap).root
        self.scope = None
        self.report = report
        self.clean_view = "trash"
        self.map_root = storage_map(report) if report.mode == "status" else None
        self.candidate_by_id = {c.id: c for c in report.scan.candidates}
        self.selected.intersection_update(
            c.id for c in report.scan.candidates if c.selectable and c.operation == "trash"
        )
        self.selected_commands.intersection_update(
            c.id for c in report.scan.candidates if c.selectable and c.operation == "owner_prune"
        )
        self.render_report()
        if expanded:
            view = self.query_one(StorageMap)
            view.open_path(expanded)
        self._apply_stage_widgets("review" if self.mode == "clean" else "status")

    def _command_label(self, c: Candidate) -> str:
        display_path = c.path.replace(str(self.home), "~", 1)
        return f"{action_label(c.owner_tool)} · {display_path}"

    def _command_matches(self, c: Candidate, query: str) -> bool:
        return query in self._command_label(c).casefold() or query in c.path.casefold()

    def render_report(self) -> None:
        if not self.report:
            return
        report = self.report
        table = self.query_one("#results", DataTable)
        table.clear(columns=True)
        query = self.query_one("#search", Input).value.casefold()
        if self.mode == "clean":
            if self.clean_view == "commands":
                table.add_column("Pick", width=3)
                table.add_column("Command", width=max(15, self.size.width - 31))
                table.add_column("Agree", width=5)
                table.add_column("Size", width=10)
                commands = [
                    c
                    for c in ordered_candidates(report.scan.candidates)
                    if c.selectable and c.operation == "owner_prune"
                ]
                for c in commands:
                    if not self._command_matches(c, query):
                        continue
                    table.add_row(
                        Text("[x]" if c.id in self.selected_commands else "[ ]"),
                        Text(self._command_label(c)),
                        c.decision.agreement if c.decision else "",
                        human_bytes(c.allocated_bytes),
                        key=c.id,
                    )
                sel_bytes = sum(
                    self.candidate_by_id[i].allocated_bytes
                    for i in self.selected_commands
                    if i in self.candidate_by_id
                )
                if commands:
                    summary = (
                        f"Owner commands · {len(self.selected_commands)}/{len(commands)} selected · "
                        f"{human_bytes(sel_bytes)} store upper bound (irreversible)"
                    )
                else:
                    summary = "Owner commands · No approved owner commands."
                self.query_one("#summary").styles.max_height = 3
            elif self.clean_view == "review":
                table.add_column("Kind", width=4)
                table.add_column("Files", width=max(15, self.size.width - 32))
                table.add_column("Agree", width=5)
                table.add_column("Size", width=10)
                review_items = [
                    c
                    for c in ordered_candidates(report.scan.candidates)
                    if c.operation == "trash" and c.decision is not None and c.decision.choice == "review"
                ]
                for c in review_items:
                    if query not in c.path.casefold():
                        continue
                    table.add_row(
                        Text("dir" if c.unit == "directory" else "file"),
                        Text(c.path.replace(str(self.home), "~", 1)),
                        c.decision.agreement if c.decision else "",
                        human_bytes(c.allocated_bytes),
                        key=c.id,
                    )
                review_bytes = sum(c.allocated_bytes for c in review_items)
                if review_items:
                    summary = (
                        f"Needs review (read-only) · {len(review_items)} items · "
                        f"{human_bytes(review_bytes)} · Enter/i inspect"
                    )
                else:
                    summary = "Needs review (read-only) · No items."
                self.query_one("#summary").styles.max_height = 3
            else:
                table.add_column("Pick", width=3)
                table.add_column("Files", width=max(15, self.size.width - 31))
                table.add_column("Agree", width=5)
                table.add_column("Size", width=10)
                approved = [
                    c
                    for c in ordered_candidates(report.scan.candidates)
                    if c.selectable and c.operation == "trash"
                ]
                for c in approved:
                    if query not in c.path.casefold():
                        continue
                    table.add_row(
                        Text("[x]" if c.id in self.selected else "[ ]"),
                        Text(c.path.replace(str(self.home), "~", 1)),
                        c.decision.agreement if c.decision else "",
                        human_bytes(c.allocated_bytes),
                        key=c.id,
                    )
                size = sum(
                    self.candidate_by_id[i].allocated_bytes
                    for i in self.selected
                    if i in self.candidate_by_id
                )
                if approved:
                    proposed_bytes = sum(c.allocated_bytes for c in approved)
                    summary = f"{len(self.selected)}/{len(approved)} selected · {human_bytes(size)} · {human_bytes(proposed_bytes)} proposed"
                else:
                    summary = "No items to select."
                self.query_one("#summary").styles.max_height = 3
                if report.categories:
                    recorded = report.categories.timestamp.split(" ")[1].split(".")[0]
                    label = "demo" if report.demo else "macOS log " + recorded
                    summary += f" | System Data {human_bytes(report.categories.other_bytes)} ({label})"

        else:
            view = self.query_one(StorageMap)
            if self.map_root is not None and view.root is not self.map_root:
                view.set_root(self.map_root, self.selected, query)
            else:
                view.selected, view.query_text = set(self.selected), query
                view.refresh_view()
            summary = self.status_summary()
        self.query_one("#summary", Static).update(summary)

    def status_summary(self) -> str:
        view = self.query_one(StorageMap)
        size = sum(
            self.candidate_by_id[i].allocated_bytes for i in self.selected if i in self.candidate_by_id
        )
        basis = (
            "Observed allocations · estimated category paths"
            if view.current.id != "disk"
            else (
                "Synthetic category totals · not your Mac"
                if self.report and self.report.demo
                else f"macOS log {self.report.categories.timestamp.split('.')[0]} · paths are estimates"
                if self.report and self.report.categories
                else "Observed allocations · estimated categories"
            )
        )
        return f"{view.breadcrumb}\n{basis} · {len(self.selected)} selected · {human_bytes(size)}"

    @on(StorageMap.Navigated)
    def map_navigated(self) -> None:
        if self.report and self.is_running and self.query("#summary"):
            self.query_one("#summary", Static).update(self.status_summary())

    @on(StorageMap.InspectPath)
    def map_inspect(self, event: StorageMap.InspectPath) -> None:
        entry = event.entry
        if self.busy or not self.report:
            return
        item = self.candidate_by_id.get(entry.candidate_id)
        if not entry.is_dir and item and item.selectable and item.operation == "trash":
            self.selected = toggle_selection(self.selected, item, list(self.candidate_by_id.values()))
            self.render_report()
        elif entry.is_dir and not self.demo:
            drilling = begin_drill_in(self._session, entry.path)
            if drilling is None:
                return
            self._session = drilling
            self.scope = [Path(entry.path)]
            self.start_scan(False)
        else:
            item = self.candidate_by_id.get(entry.candidate_id)
            text = f"{entry.path}\n{human_bytes(entry.allocated_bytes)}\n{entry.basis}"
            if item:
                text += f"\nLaya: {item.decision.choice if item.decision else 'unknown'} · {item.reason}"
            self.push_screen(InfoScreen(text))

    def on_resize(self) -> None:
        if self.report and self.stage == "review":
            self.render_report()

    @on(DataTable.RowSelected, "#results")
    def row_selected(self) -> None:
        self.action_review()

    @on(Input.Changed, "#search")
    def filter_changed(self) -> None:
        self.render_report()

    @on(Input.Submitted, "#search")
    def search_submitted(self) -> None:
        if self.stage == "status":
            self.query_one("#map-list", OptionList).focus()
        elif self.stage == "review":
            self.query_one("#results", DataTable).focus()

    def action_toggle_item(self) -> None:
        if self.busy:
            return
        if self.stage == "status":
            entry = self.query_one(StorageMap).focused_entry
            item = self.candidate_by_id.get(entry.candidate_id) if entry else None
            if item:
                self.selected = toggle_selection(self.selected, item, list(self.candidate_by_id.values()))
                self.render_report()
            return
        if self.stage != "review" or self.clean_view == "review":
            return
        table = self.query_one("#results", DataTable)
        if table.row_count:
            key = str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
            item = self.candidate_by_id.get(key)
            if self.clean_view == "commands":
                if key in self.selected_commands or (
                    item and item.selectable and item.operation == "owner_prune"
                ):
                    self.selected_commands.symmetric_difference_update({key})
                    row = table.cursor_row
                    self.render_report()
                    table.move_cursor(row=row)
            elif key in self.selected or (item and item.selectable and item.operation == "trash"):
                self.selected.symmetric_difference_update({key})
                row = table.cursor_row
                self.render_report()
                table.move_cursor(row=row)

    def _switch_clean_view(self, view: CleanView) -> None:
        if self.stage != "review" or self.busy or not self.report:
            return
        if self.clean_view != view:
            self.clean_view = view
            self.query_one("#search", Input).value = ""
            self.render_report()
            self._apply_stage_widgets(self.stage)

    def action_view_trash(self) -> None:
        self._switch_clean_view("trash")

    def action_view_commands(self) -> None:
        self._switch_clean_view("commands")

    def action_view_review(self) -> None:
        self._switch_clean_view("review")

    def action_all(self) -> None:
        if self.stage == "status" and not self.busy:
            self.selected = recommended_ids(list(self.candidate_by_id.values()))
            self.render_report()
        elif self.stage == "review" and not self.busy:
            if self.clean_view == "review":
                return
            query = self.query_one("#search", Input).value.casefold()
            if self.clean_view == "commands":
                self.selected_commands.update(
                    c.id
                    for c in self.candidate_by_id.values()
                    if c.selectable and c.operation == "owner_prune" and self._command_matches(c, query)
                )
            else:
                self.selected.update(
                    c.id
                    for c in self.candidate_by_id.values()
                    if c.selectable and c.operation == "trash" and query in c.path.casefold()
                )
            self.render_report()

    def action_none(self) -> None:
        if not self.busy:
            if self.stage == "review" and self.clean_view == "commands":
                self.selected_commands.clear()
            elif self.stage == "review" and self.clean_view == "review":
                return
            else:
                self.selected.clear()
            self.render_report()

    def action_review(self) -> None:
        if self.busy:
            return
        if self.stage == "review":
            if self.clean_view == "review":
                self.action_details()
                return
            if self.clean_view == "commands":
                if self.selected_commands:
                    items = [
                        self.candidate_by_id[i] for i in self.selected_commands if i in self.candidate_by_id
                    ]
                    if not self.demo:
                        self.start_preparing(items)
                    else:
                        self.present_confirmation(items)
                return
            if self.selected:
                items = [self.candidate_by_id[i] for i in self.selected if i in self.candidate_by_id]
                if not self.demo and any(i.unit == "directory" for i in items):
                    self.start_preparing(items)
                else:
                    self.present_confirmation(items)
        elif self.stage == "status" and self.report:
            view = self.query_one(StorageMap)
            if view.focused_entry:
                view.open_entry(view.focused_entry)

    def action_delete_selection(self) -> None:
        if self.stage != "status" or self.busy or not self.selected:
            return
        items = [self.candidate_by_id[i] for i in self.selected if i in self.candidate_by_id]
        if not self.demo and any(i.unit == "directory" for i in items):
            self.start_preparing(items)
        else:
            self.present_confirmation(items)

    def _begin_preparing_generation(self) -> tuple[int, threading.Event] | None:
        next_state, eff = reduce_tui_session(self._session, TuiEvent.START_PREPARE)
        if eff == TuiEffect.NONE:
            return None
        self._session = next_state
        gen = self._session.request_gen
        cancel_ev = self._new_gen_cancel(gen)
        self.query_one("#trace", RichLog).clear()
        self._apply_stage_widgets(self.stage)
        return gen, cancel_ev

    def preparation_stopped(self, message: str) -> None:
        """Preparing or exporting reads the selection again; stopping it keeps the report and selection."""
        if self.stage == "preparing":
            next_state, eff = reduce_tui_session(
                self._session, TuiEvent.PREPARE_DONE, event_gen=self._session.request_gen
            )
            if eff != TuiEffect.NONE:
                self._session = next_state
        self._apply_stage_widgets("review" if self.mode == "clean" else "status")
        self.query_one("#summary", Static).update(message)

    def start_preparing(self, items: list[Candidate]) -> None:
        started = self._begin_preparing_generation()
        if started is None:
            return
        gen, cancel_ev = started
        self.prepare_worker(items, gen, cancel_ev)

    @work(thread=True)
    def prepare_worker(self, items: list[Candidate], gen: int, cancel_ev: threading.Event) -> None:
        try:
            sealed = prepare_selection(items, home=self.home, cancelled=cancel_ev.is_set)
            if self.is_running:
                self.call_from_thread(self._on_prepare_done, sealed, None, gen, cancel_ev.is_set())
        except Cancelled:
            if self.is_running:
                self.call_from_thread(self._on_prepare_done, None, "Preparation cancelled", gen, True)
        except Exception as error:
            if self.is_running:
                self.call_from_thread(
                    self._on_prepare_done,
                    None,
                    f"Could not prepare the selection: {error}",
                    gen,
                    cancel_ev.is_set(),
                )

    def _on_prepare_done(
        self,
        items: list[Candidate] | None,
        stop_message: str | None,
        gen: int,
        was_cancelled: bool,
    ) -> None:
        if not self.is_running:
            return
        next_state, eff = reduce_tui_session(
            self._session,
            TuiEvent.PREPARE_DONE,
            event_gen=gen,
            was_cancelled=was_cancelled,
            has_report=self.report is not None,
        )
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        if was_cancelled or items is None:
            self._apply_stage_widgets(self.stage)
            self.query_one("#summary", Static).update(stop_message or "Preparation cancelled")
            return
        self._present_ready_confirmation(items)

    def present_confirmation(self, items: list[Candidate]) -> None:
        if self.stage == "preparing":
            self._on_prepare_done(items, None, self._session.request_gen, self.cancel_event.is_set())
            return
        self._present_ready_confirmation(items)

    def _present_ready_confirmation(self, items: list[Candidate]) -> None:
        for item in items:
            self.candidate_by_id[item.id] = item
        if self.report:
            self.report.scan.candidates = [
                self.candidate_by_id.get(c.id, c) for c in self.report.scan.candidates
            ]
            if not self.demo:
                self.report.diagnostics.setdefault("memory", {})["after_prepare"] = memory_record()
        ready = [i for i in items if i.selectable]
        left_out = [i for i in items if not i.selectable]
        for item in left_out:
            self.selected.discard(item.id)
            self.selected_commands.discard(item.id)
            self.trace(f"Left out: {item.path}: {item.execution_issue or item.reason}")
        if left_out and self.report:
            self.render_report()
        if not ready:
            self._apply_stage_widgets("review" if self.mode == "clean" else "status")
            self.query_one("#summary", Static).update(
                f"Nothing left to clean: all {len(left_out)} selected items changed since the scan. Rescan."
            )
            return
        self._apply_stage_widgets("review" if self.mode == "clean" else "status")
        self.push_screen(
            ConfirmScreen(ready, left_out=len(left_out)),
            lambda yes: self.move_selected(ready) if yes else None,
        )

    def move_selected(self, items: list[Candidate]) -> None:
        next_state, eff = reduce_tui_session(self._session, TuiEvent.START_DELETE, is_demo=self.demo)
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        if self.demo:
            self.query_one("#summary", Static).update("Demo. No files deleted.")
            self._apply_stage_widgets(self.stage)
            return
        gen = self._session.request_gen
        self._new_gen_cancel(gen)
        self._apply_stage_widgets(self.stage)
        self.move_worker(items, gen)

    @work(thread=True)
    def move_worker(self, items: list[Candidate], gen: int) -> None:
        try:
            result = execute_selection(items, home=self.home)
            text = cleanup_summary(result)
            for line in text.splitlines()[1:]:
                self._thread_trace(line, gen)
            if self.is_running:
                self.call_from_thread(self._on_move_done, text, None, gen)
        except Exception as error:
            if self.is_running:
                self.call_from_thread(self._on_move_done, None, str(error), gen)

    def _on_move_done(self, text: str | None, error_msg: str | None, gen: int) -> None:
        if not self.is_running:
            return
        ev = TuiEvent.DELETE_ERR if error_msg is not None else TuiEvent.DELETE_OK
        next_state, eff = reduce_tui_session(self._session, ev, event_gen=gen)
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        self._clear_report_state()
        if error_msg is not None:
            self.query_one("#summary", Static).update("Stopped: " + error_msg)
            self.trace(error_msg)
        else:
            self.query_one("#summary", Static).update(text or "")
        self._apply_stage_widgets(self.stage)

    def finish_move(self, text: str) -> None:
        if self.stage == "deleting":
            self._on_move_done(text, None, self._session.request_gen)
            return
        self._clear_report_state()
        self.query_one("#summary", Static).update(text)
        self.show_stage("done")

    def action_cancel(self) -> None:
        if len(self.screen_stack) > 1:
            return
        if not self.busy:
            search = self.query_one("#search", Input)
            if search.display:
                search.display = False
                (
                    self.query_one("#map-list", OptionList).focus()
                    if self.stage == "status"
                    else self.query_one("#results", DataTable).focus()
                )
                return
            if self.stage == "status" and self.query_one(StorageMap).back():
                self.query_one("#search", Input).value = ""
                return
            if self.stage == "review" and self.clean_view != "trash":
                self.clean_view = "trash"
                self.query_one("#search", Input).value = ""
                self.render_report()
                self._apply_stage_widgets(self.stage)
                return
        next_state, eff = reduce_tui_session(
            self._session, TuiEvent.ESCAPE_BACK, has_report=self.report is not None
        )
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        if eff == TuiEffect.SIGNAL_CANCEL:
            self.cancel_event.set()
            self.query_one("#hint", Static).update("Cancelling…")
            return
        if eff == TuiEffect.CLEAR_REPORT:
            self._clear_report_state()
        self._apply_stage_widgets(self.stage)

    def action_search(self) -> None:
        if self.stage in ("review", "status"):
            self.query_one("#search").display = True
            self.query_one("#search", Input).focus()

    def action_details(self) -> None:
        if self.stage == "status":
            entry = self.query_one(StorageMap).focused_entry
            if entry:
                text = f"{entry.path or entry.label}\n{human_bytes(entry.allocated_bytes)}\n{entry.basis}\nEstimated namespace group, not proven Apple per-file membership."
                item = self.candidate_by_id.get(entry.candidate_id)
                if item:
                    text += f"\nLaya: {item.decision.choice if item.decision else 'unknown'} · {item.reason}"
                self.push_screen(InfoScreen(text))
            return
        table = self.query_one("#results", DataTable)
        if self.stage != "review" or not table.row_count:
            return
        key = str(table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value)
        item = self.candidate_by_id.get(key)
        if item is None:
            return
        lines = [item.path, human_bytes(item.allocated_bytes), item.reason]
        if item.operation == "owner_prune":
            lines.insert(0, f"Owner command: {action_label(item.owner_tool)} (irreversible)")
        role = item.evidence.get("storage_namespace")
        if role:
            lines.append(f"Storage role: {role}")
        if item.decision and item.decision.probabilities:
            probs = " · ".join(f"{k} {v:.0%}" for k, v in item.decision.probabilities.items())
            lines.append(f"Model distribution: {probs}")
        self.push_screen(InfoScreen("\n".join(lines)))

    def action_source(self) -> None:
        if not self.report:
            return
        category = self.report.categories
        if category:
            text = (
                f"System Data: {category.other_bytes} bytes\n"
                f"Source: {category.source}\n"
                f"Recorded: {category.timestamp}\n"
                f"Review created: {self.report.created_at}\n"
                f"Field: StorageLogInvestigation - Other\n"
                f"Recomputed residual: {category.residual_bytes} bytes\n"
                "A recorded native value, not instantaneous free space."
            )
        else:
            text = "Native System Data value unavailable. No substitute is invented."
        self.push_screen(InfoScreen(text))

    def action_help(self) -> None:
        self.push_screen(InfoScreen(HELP))

    def action_down(self) -> None:
        if self.stage == "menu":
            self.query_one("#menu", OptionList).action_cursor_down()
        elif self.stage == "status":
            self.query_one("#map-list", OptionList).action_cursor_down()
        elif self.stage == "review":
            self.query_one("#results", DataTable).action_cursor_down()

    def action_up(self) -> None:
        if self.stage == "menu":
            self.query_one("#menu", OptionList).action_cursor_up()
        elif self.stage == "status":
            self.query_one("#map-list", OptionList).action_cursor_up()
        elif self.stage == "review":
            self.query_one("#results", DataTable).action_cursor_up()

    def action_rescan(self) -> None:
        if self.mode in ("clean", "status"):
            self.choose(self.mode)

    def action_clean(self) -> None:
        self.choose("clean")

    def action_status(self) -> None:
        self.choose("status")

    async def action_quit(self) -> None:
        if not self._session.can_quit:
            return
        for ev in self._gen_cancels.values():
            ev.set()
        self.exit()

    def action_export(self) -> None:
        if self.report and not self.busy and self.stage in ("review", "status"):
            started = self._begin_preparing_generation()
            if started is None:
                return
            gen, cancel_ev = started
            self.export_worker(self.report, gen, cancel_ev)

    @work(thread=True)
    def export_worker(self, report: AuditReport, gen: int, cancel_ev: threading.Event) -> None:
        path = self.home / ".local/state/jev-clean/latest-plan.json"
        try:
            save_plan(path, report, cancelled=cancel_ev.is_set)
            msg = "Export cancelled" if cancel_ev.is_set() else f"Saved {path}"
        except Cancelled:
            msg = "Export cancelled"
        except Exception as error:
            msg = f"Export failed: {error}"
        if self.is_running:
            self.call_from_thread(self._on_export_done, msg, gen, cancel_ev.is_set())

    def _on_export_done(self, message: str, gen: int, was_cancelled: bool) -> None:
        if not self.is_running:
            return
        next_state, eff = reduce_tui_session(
            self._session,
            TuiEvent.PREPARE_DONE,
            event_gen=gen,
            was_cancelled=was_cancelled,
            has_report=self.report is not None,
        )
        if eff == TuiEffect.NONE:
            return
        self._session = next_state
        self._apply_stage_widgets(self.stage)
        self.query_one("#summary", Static).update(message)

    def action_history(self) -> None:
        try:
            rows = TrashStore(self.home).history() if not self.demo else []
            text = (
                "\n".join(f"{r['id']} · {len(r['entries'])} files" for r in rows[:8]) or "No cleanup history."
            )
            self.push_screen(InfoScreen(text + "\n\njev-clean restore <id>"))
        except Exception as error:
            self.notify(str(error), severity="error")

    def action_update(self) -> None:
        if self._update_busy or self.stage == "deleting":
            return
        self._update_busy = True
        self._update_worker(self._session.request_gen)

    @work(thread=True)
    def _update_worker(self, gen: int) -> None:
        try:
            result = check_update()
            text = f"{result['installed']} → {result['latest']}\n\njev-clean update --apply"
        except Exception as error:
            text = f"Update unavailable: {error}"
        if self.is_running:
            self.call_from_thread(self._present_update, text, gen)

    def _present_update(self, text: str, gen: int) -> None:
        self._update_busy = False
        if self.is_running and gen == self._session.request_gen and not self.busy:
            self.push_screen(InfoScreen(text))
