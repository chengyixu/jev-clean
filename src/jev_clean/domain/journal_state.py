"""Single authoritative owner for Trash journal entry states, transitions, and crash recovery.

Nothing outside this module may directly write `entry["state"]`.
Backed by the formally proved Rattle functional core (`engine.py`), with an
identical pure-Python fallback (`legacy_core.py`).
"""

from __future__ import annotations

from enum import IntEnum
from typing import Literal

from jev_clean.domain import engine

JournalStateName = Literal["pending", "staged", "restored", "aborted_unmoved"]


class JournalState(IntEnum):
    PENDING = 0
    STAGED = 1
    RESTORED = 2
    ABORTED_UNMOVED = 3


class RecoveryAction(IntEnum):
    SKIP_TERMINAL = 0
    RESTORE_FROM_TRASH = 1
    RECONCILE_UNMOVED = 2
    ERR_SOURCE_EXISTS = 3
    ERR_TRASH_MISSING = 4
    ERR_TRASH_CORRUPT = 5
    ERR_INVALID_STATE = 6
    COMPLETE_RESTORED = 7
    UNLINK_DUPLICATE_TRASH = 8


STATE_TO_NAME: dict[JournalState, JournalStateName] = {
    JournalState.PENDING: "pending",
    JournalState.STAGED: "staged",
    JournalState.RESTORED: "restored",
    JournalState.ABORTED_UNMOVED: "aborted_unmoved",
}

NAME_TO_STATE: dict[str, JournalState] = {v: k for k, v in STATE_TO_NAME.items()}

ACTIVE_STATES: frozenset[JournalState] = frozenset({JournalState.PENDING, JournalState.STAGED})
TERMINAL_STATES: frozenset[JournalState] = frozenset({JournalState.RESTORED, JournalState.ABORTED_UNMOVED})


def parse_journal_state(raw: object) -> JournalState | None:
    if isinstance(raw, str):
        return NAME_TO_STATE.get(raw)
    return None


def can_transition(current: JournalState, target: JournalState) -> bool:
    return engine.journal_can_transition(int(current), int(target))


def new_pending_entry(
    *,
    source: str,
    token: str,
    fingerprint_dict: dict[str, object],
    allocated_bytes: int,
    unit: str,
    manifest_digest: str,
) -> dict[str, object]:
    return {
        "source": source,
        "file": token,
        "state": STATE_TO_NAME[JournalState.PENDING],
        "fingerprint": fingerprint_dict,
        "bytes": allocated_bytes,
        "unit": unit,
        "manifest_digest": manifest_digest,
    }


def transition_entry(
    entry: dict[str, object],
    target: JournalState,
    *,
    fingerprint_dict: dict[str, object] | None = None,
) -> None:
    """Validate and perform a state transition on a journal entry in place."""
    current = parse_journal_state(entry.get("state"))
    if current is None:
        raise ValueError(f"Unknown journal state: {entry.get('state')!r}")
    if not can_transition(current, target):
        raise ValueError(f"Illegal journal transition: {STATE_TO_NAME[current]} -> {STATE_TO_NAME[target]}")
    if fingerprint_dict is not None:
        entry["fingerprint"] = fingerprint_dict
    entry["state"] = STATE_TO_NAME[target]


def plan_entry_recovery(
    raw_state: object,
    *,
    source_exists: bool,
    source_matches_fp: bool,
    trash_exists: bool,
    trash_matches_fp: bool,
    same_hardlink_inode: bool = False,
) -> RecoveryAction:
    parsed = parse_journal_state(raw_state)
    code = int(parsed) if parsed is not None else 255
    action = engine.plan_journal_recovery(
        code,
        source_exists,
        source_matches_fp,
        trash_exists,
        trash_matches_fp,
        same_hardlink_inode,
    )
    return RecoveryAction(action)
