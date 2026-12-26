"""Preserved pure-Python v0.4.4 domain engine (`legacy` backend).

Kept side-by-side with the formally proved Rattle `MH_DYLIB` engine (`rattle_core.py`)
for portable fallback, `--engine legacy` / `jev-clean-legacy` execution, and
exhaustive differential property-based equivalence verification.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from pathlib import PurePath

from jev_clean.domain.models import Candidate, Decision

OWNER_STORE_ISSUE = "owner-managed store: only the owner-native operation is supported"
ALREADY_GONE = "Already gone: deleted or moved since the scan"
MIXED_ARCHIVE_ISSUE = "mixed directory; select an archive file instead of the whole directory"
UNSUPPORTED_KIND_ISSUE = "Executor supports regular files and non-symlink directory resources only"
INCOMPLETE_SCAN_ISSUE = "Exact target metadata unavailable"
PACKAGE_ARCHIVE_SUFFIXES = frozenset(".zip .tar .tgz .7z .rar .xip .gz .bz2 .tbz .tbz2 .crate".split())


def suffix_tokens(value: str) -> set[str]:
    found: set[str] = set()
    for component in str(value).split(",")[:8]:
        suffix, sep, _count = component.strip().rpartition(":")
        if sep:
            found.add(suffix)
    return found


def mixed_archive_directory(item: Candidate) -> bool:
    """A folder that holds an archive and something else is not one deletion."""
    if item.unit != "directory" or item.operation != "trash":
        return False
    files = suffix_tokens(item.evidence.get("file_extensions", ""))
    directories = suffix_tokens(item.evidence.get("directory_extensions", ""))
    archives = files & PACKAGE_ARCHIVE_SUFFIXES
    other = (files - PACKAGE_ARCHIVE_SUFFIXES - {"[none]"}) | (directories - {"[none]"})
    return bool(archives and other)


def owner_store_overlaps(path: PurePath, owner_stores: Sequence[PurePath]) -> bool:
    return any(path.is_relative_to(store) or store.is_relative_to(path) for store in owner_stores)


def eval_policy_flags(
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
    """Pure v0.4.4 policy decision table returning `(issue_code, eligible, recommended, selectable)`."""
    if symlink or (not regular and not is_directory):
        issue = 2
    elif not scan_complete:
        issue = 3
    elif is_trash_op and owner_store_overlap:
        issue = 4
    elif is_trash_op and not has_existing_issue and mixed_archive:
        issue = 5
    elif has_existing_issue:
        issue = 1
    else:
        issue = 0
    eligible = issue == 0
    recommended = bool(decision_kind == 1 and remove_prob_positive and remove_prob_argmax)
    selectable = bool(eligible and recommended)
    return issue, eligible, recommended, selectable


def apply_policy_legacy(
    item: Candidate, decision: Decision | None = None, owner_stores: Sequence[PurePath] = ()
) -> Candidate:
    """Original pure-Python v0.4.4 `apply_policy` implementation."""
    execution_issue = item.execution_issue
    path = PurePath(item.path)
    if item.symlink or (not item.regular and item.unit != "directory"):
        execution_issue = UNSUPPORTED_KIND_ISSUE
    elif not item.scan_complete:
        execution_issue = INCOMPLETE_SCAN_ISSUE
    elif item.operation == "trash" and owner_store_overlaps(path, owner_stores):
        execution_issue = OWNER_STORE_ISSUE
    elif item.operation == "trash" and not execution_issue and mixed_archive_directory(item):
        execution_issue = MIXED_ARCHIVE_ISSUE
    eligible = not execution_issue
    recommended = bool(
        decision
        and decision.choice == "remove"
        and decision.probabilities.get("remove", 0) > 0
        and decision.probabilities.get("remove", 0) >= max(decision.probabilities.values(), default=1)
    )
    reason = f"Model chose {decision.choice}" if decision else "Awaiting mandatory model judgment"
    if decision and decision.agreement:
        reason += f" ({decision.agreement} answer orders agree)"
    if execution_issue:
        reason += "; " + execution_issue
    return replace(
        item,
        eligible=eligible,
        reason=reason,
        decision=decision,
        recommended=recommended,
        execution_issue=execution_issue,
    )


def journal_can_transition_legacy(from_state: int, to_state: int) -> bool:
    if from_state == 0:  # pending
        return to_state in (1, 2, 3)
    if from_state == 1:  # staged
        return to_state == 2
    return False


def plan_journal_recovery_legacy(
    state: int,
    source_exists: bool,
    source_matches_fp: bool,
    trash_exists: bool,
    trash_matches_fp: bool,
    same_hardlink_inode: bool = False,
) -> int:
    if state in (2, 3):
        return 0  # RECOVERY_SKIP_TERMINAL
    if state < 0 or state > 3:
        return 6  # RECOVERY_ERR_INVALID_STATE
    if source_exists:
        if not trash_exists and source_matches_fp:
            if state == 0:
                return 2  # RECOVERY_RECONCILE_UNMOVED
            return 7  # RECOVERY_COMPLETE_RESTORED
        if trash_exists and same_hardlink_inode:
            return 8  # RECOVERY_UNLINK_DUPLICATE_TRASH
        return 3  # RECOVERY_ERR_SOURCE_EXISTS
    if not trash_exists:
        return 4  # RECOVERY_ERR_TRASH_MISSING
    if not trash_matches_fp:
        return 5  # RECOVERY_ERR_TRASH_CORRUPT
    return 1  # RECOVERY_RESTORE_FROM_TRASH


def tui_is_busy_legacy(stage: int) -> bool:
    return stage in (1, 4, 5)


def tui_can_quit_legacy(stage: int) -> bool:
    return stage != 5


def tui_reduce_legacy(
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
    """Pure Python TUI reducer returning `(next_stage, effect, next_gen)`."""
    cur = stage if 0 <= stage <= 7 else 0
    busy = cur in (1, 4, 5)
    next_stage = cur
    effect = 0
    next_gen = active_gen

    if event == 0:  # EV_START_SCAN
        if not busy:
            next_stage = 1
            effect = 1
            next_gen = active_gen + 1
    elif event == 1:  # EV_SCAN_OK
        if cur == 1 and event_gen == active_gen:
            if was_cancelled:
                if is_drilling and has_report:
                    next_stage = 3
                    effect = 4
                else:
                    next_stage = 0
                    effect = 3
            else:
                next_stage = 2 if mode_is_clean else 3
                effect = 5
    elif event == 2:  # EV_SCAN_ERR
        if cur == 1 and event_gen == active_gen:
            if is_drilling and has_report:
                next_stage = 3
                effect = 4
            else:
                next_stage = 7
                effect = 3
    elif event == 3:  # EV_START_PREPARE
        if cur in (2, 3):
            next_stage = 4
            effect = 1
            next_gen = active_gen + 1
    elif event == 4:  # EV_PREPARE_DONE
        if cur == 4 and event_gen == active_gen:
            next_stage = 2 if mode_is_clean else 3
            effect = 1
    elif event == 5:  # EV_START_DELETE
        if cur in (2, 3):
            if is_demo:
                next_stage = 6
                effect = 1
            else:
                next_stage = 5
                effect = 1
                next_gen = active_gen + 1
    elif event == 6:  # EV_DELETE_OK
        if cur == 5 and event_gen == active_gen:
            next_stage = 6
            effect = 3
    elif event == 7:  # EV_DELETE_ERR
        if cur == 5 and event_gen == active_gen:
            next_stage = 7
            effect = 3
    elif event == 8:  # EV_ESCAPE_BACK
        if cur == 5:
            next_stage = 5
            effect = 0
        elif cur in (1, 4):
            next_stage = cur
            effect = 2
        else:
            next_stage = 0
            effect = 3
    elif event == 9:  # EV_SUDO_CANCELLED
        if not busy:
            next_stage = 6
            effect = 1
    return next_stage, effect, next_gen


def treemap_split_horizontal_legacy(width: int, height: int) -> bool:
    return (width >= height * 2 and width > 1) or height == 1


def _round_half_even_ratio(num: int, den: int) -> int:
    q, rem = divmod(num, den)
    rem2 = rem * 2
    if rem2 > den:
        return q + 1
    if rem2 < den:
        return q
    return q + 1 if (q & 1) else q


def treemap_split_cut_legacy(span: int, first_bytes: int, total_bytes: int) -> int:
    rounded = _round_half_even_ratio(span * first_bytes, total_bytes)
    return max(1, min(span - 1, rounded))


def usage_bar_filled_legacy(percent_bps: int, width: int) -> int:
    clamped = min(10000, max(0, percent_bps))
    rounded = _round_half_even_ratio(clamped * width, 10000)
    return min(width, max(0, rounded))


def category_discrepancy_legacy(
    used_bytes: int, system_bytes: int, named_sum: int, other_bytes: int
) -> tuple[int, int]:
    """Return `(residual_bytes, discrepancy_bytes)`."""
    residual = used_bytes - system_bytes - named_sum
    return residual, other_bytes - residual
