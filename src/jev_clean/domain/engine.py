"""Canonical domain engine selector (`rattle` native `MH_DYLIB` vs `legacy` pure Python).

Defaults to the AnTT-proved `rattle` core on Apple Silicon macOS (`arm64-macos`),
while preserving the exact pure-Python `legacy` engine (`--engine legacy`,
`JEV_CLEAN_ENGINE=legacy`, or `jev-clean-legacy`).

Process-wide `set_engine(...)` and `JEV_CLEAN_ENGINE` apply across all background
worker threads (`@work(thread=True)` and `ThreadPoolExecutor`), while `use_engine(...)`
provides thread/context-scoped overrides for differential testing.
Exported module constants remain pure and environment-independent.
"""

from __future__ import annotations

import contextvars
import os
import threading
from contextlib import contextmanager
from typing import Literal

from jev_clean.domain import legacy_core, rattle_core

EngineName = Literal["rattle", "legacy"]
VALID_ENGINES: tuple[EngineName, ...] = ("rattle", "legacy")
DEFAULT_ENGINE: EngineName = "rattle"

_ENGINE_LOCK = threading.Lock()
_PROCESS_ENGINE: EngineName | None = None
_SCOPED_ENGINE: contextvars.ContextVar[EngineName | None] = contextvars.ContextVar(
    "jev_clean_scoped_engine", default=None
)


def parse_engine_name(value: str) -> EngineName:
    normalized = value.strip().lower()
    if normalized == "rattle":
        return "rattle"
    if normalized == "legacy":
        return "legacy"
    raise ValueError(f"Unknown domain engine {value!r}; choose 'rattle' or 'legacy'")


def set_engine(name: str | None) -> None:
    """Set or clear the process-wide domain engine across all threads."""
    global _PROCESS_ENGINE
    if name is None or not name.strip():
        with _ENGINE_LOCK:
            _PROCESS_ENGINE = None
        _SCOPED_ENGINE.set(None)
        return
    chosen = parse_engine_name(name)
    if chosen == "rattle":
        rattle_core.load_rattle_dylib()
    with _ENGINE_LOCK:
        _PROCESS_ENGINE = chosen
    _SCOPED_ENGINE.set(None)


@contextmanager
def use_engine(name: EngineName):
    """Temporarily override the engine in the current execution context."""
    if name == "rattle":
        rattle_core.load_rattle_dylib()
    token = _SCOPED_ENGINE.set(name)
    try:
        yield name
    finally:
        _SCOPED_ENGINE.reset(token)


def active_engine() -> EngineName:
    scoped = _SCOPED_ENGINE.get()
    if scoped is not None:
        return scoped
    with _ENGINE_LOCK:
        proc = _PROCESS_ENGINE
    if proc is not None:
        return proc
    env_raw = (os.environ.get("JEV_CLEAN_ENGINE") or "").strip()
    if env_raw:
        chosen = parse_engine_name(env_raw)
        if chosen == "rattle":
            rattle_core.load_rattle_dylib()
        return chosen
    if rattle_core.dylib_available():
        return "rattle"
    return "legacy"


def engine_diagnostics() -> dict[str, object]:
    current = active_engine()
    available = rattle_core.dylib_available()
    abi: int | None = None
    if available:
        abi = int(rattle_core.load_rattle_dylib().jev_rattle_abi_version())
    return {
        "active": current,
        "available": list(VALID_ENGINES),
        "rattle_dylib_loaded": current == "rattle" and available,
        "rattle_dylib_sha256": rattle_core.dylib_sha256(),
        "rattle_abi_version": abi,
    }


def eval_policy(
    *,
    symlink: bool,
    regular: bool,
    is_directory: bool,
    is_trash_op: bool,
    scan_complete: bool,
    owner_store_overlap: bool,
    mixed_archive: bool,
    has_existing_issue: bool,
    decision_kind: int,
    remove_prob_positive: bool,
    remove_prob_argmax: bool,
) -> tuple[int, bool, bool, bool]:
    if active_engine() == "rattle":
        return rattle_core.eval_policy_rattle(
            symlink=symlink,
            regular=regular,
            is_directory=is_directory,
            is_trash_op=is_trash_op,
            scan_complete=scan_complete,
            owner_store_overlap=owner_store_overlap,
            mixed_archive=mixed_archive,
            has_existing_issue=has_existing_issue,
            decision_kind=decision_kind,
            remove_prob_positive=remove_prob_positive,
            remove_prob_argmax=remove_prob_argmax,
        )
    return legacy_core.eval_policy_flags(
        symlink=symlink,
        regular=regular,
        is_directory=is_directory,
        is_trash_op=is_trash_op,
        scan_complete=scan_complete,
        owner_store_overlap=owner_store_overlap,
        mixed_archive=mixed_archive,
        has_existing_issue=has_existing_issue,
        decision_kind=decision_kind,
        remove_prob_positive=remove_prob_positive,
        remove_prob_argmax=remove_prob_argmax,
    )


def journal_can_transition(from_state: int, to_state: int) -> bool:
    if active_engine() == "rattle":
        return rattle_core.journal_can_transition_rattle(from_state, to_state)
    return legacy_core.journal_can_transition_legacy(from_state, to_state)


def plan_journal_recovery(
    state: int,
    source_exists: bool,
    source_matches_fp: bool,
    trash_exists: bool,
    trash_matches_fp: bool,
    same_hardlink_inode: bool = False,
) -> int:
    if active_engine() == "rattle":
        return rattle_core.plan_journal_recovery_rattle(
            state,
            source_exists,
            source_matches_fp,
            trash_exists,
            trash_matches_fp,
            same_hardlink_inode,
        )
    return legacy_core.plan_journal_recovery_legacy(
        state,
        source_exists,
        source_matches_fp,
        trash_exists,
        trash_matches_fp,
        same_hardlink_inode,
    )


def tui_is_busy(stage: int) -> bool:
    if active_engine() == "rattle":
        return rattle_core.tui_is_busy_rattle(stage)
    return legacy_core.tui_is_busy_legacy(stage)


def tui_can_quit(stage: int) -> bool:
    if active_engine() == "rattle":
        return rattle_core.tui_can_quit_rattle(stage)
    return legacy_core.tui_can_quit_legacy(stage)


def tui_reduce(
    stage: int,
    mode_is_clean: bool,
    active_gen: int,
    event: int,
    event_gen: int,
    was_cancelled: bool,
    is_drilling: bool,
    has_report: bool,
    is_demo: bool,
) -> tuple[int, int, int]:
    if active_engine() == "rattle" and 0 <= active_gen < 1_000_000_000 and 0 <= event_gen <= 0xFFFFFFFF:
        return rattle_core.tui_reduce_rattle(
            stage,
            mode_is_clean,
            active_gen,
            event,
            event_gen,
            was_cancelled,
            is_drilling,
            has_report,
            is_demo,
        )
    return legacy_core.tui_reduce_legacy(
        stage,
        mode_is_clean,
        active_gen,
        event,
        event_gen,
        was_cancelled,
        is_drilling,
        has_report,
        is_demo,
    )


def treemap_split_horizontal(width: int, height: int) -> bool:
    if active_engine() == "rattle" and 0 <= width <= 1_000_000 and 0 <= height <= 1_000_000:
        return rattle_core.treemap_split_horizontal_rattle(width, height)
    return legacy_core.treemap_split_horizontal_legacy(width, height)


def treemap_split_cut(span: int, first_bytes: int, total_bytes: int) -> int:
    max_bytes = rattle_core.MAX_SAFE_BYTES
    if (
        active_engine() == "rattle"
        and 2 <= span <= 1_000_000
        and 0 <= first_bytes <= total_bytes <= max_bytes
        and total_bytes > 0
    ):
        return rattle_core.treemap_split_cut_rattle(span, first_bytes, total_bytes)
    return legacy_core.treemap_split_cut_legacy(span, first_bytes, total_bytes)


def usage_bar_filled(percent_bps: int, width: int) -> int:
    if active_engine() == "rattle" and 0 <= width <= 10_000:
        return rattle_core.usage_bar_filled_rattle(max(0, percent_bps), width)
    return legacy_core.usage_bar_filled_legacy(percent_bps, width)


def category_discrepancy(
    used_bytes: int, system_bytes: int, named_sum: int, other_bytes: int
) -> tuple[int, int]:
    max_bytes = rattle_core.MAX_SAFE_BYTES
    if active_engine() == "rattle" and all(
        0 <= v <= max_bytes for v in (used_bytes, system_bytes, named_sum, other_bytes)
    ):
        return rattle_core.category_discrepancy_rattle(used_bytes, system_bytes, named_sum, other_bytes)
    return legacy_core.category_discrepancy_legacy(used_bytes, system_bytes, named_sum, other_bytes)
