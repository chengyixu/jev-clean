"""Single authoritative owner for TUI session state, busy derivation, and worker generations.

Replaces coupled mutable flags (`stage`, `busy`, `expanding`, shared `cancel_event`)
with an immutable discriminated state (`TuiSessionState`) and a total pure reducer
backed by the formally proved Rattle functional core (`engine.py`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import IntEnum
from typing import Literal

from jev_clean.domain import engine

StageName = Literal["menu", "running", "review", "status", "preparing", "deleting", "done", "error"]
ModeName = Literal["welcome", "clean", "status"]


class TuiStage(IntEnum):
    MENU = 0
    RUNNING = 1
    REVIEW = 2
    STATUS = 3
    PREPARING = 4
    DELETING = 5
    DONE = 6
    ERROR = 7


class TuiEvent(IntEnum):
    START_SCAN = 0
    SCAN_OK = 1
    SCAN_ERR = 2
    START_PREPARE = 3
    PREPARE_DONE = 4
    START_DELETE = 5
    DELETE_OK = 6
    DELETE_ERR = 7
    ESCAPE_BACK = 8
    SUDO_CANCELLED = 9


class TuiEffect(IntEnum):
    NONE = 0
    TRANSITION = 1
    SIGNAL_CANCEL = 2
    CLEAR_REPORT = 3
    PRESERVE_DRILL_PARENT = 4
    ACCEPT_REPORT = 5


STAGE_TO_NAME: dict[TuiStage, StageName] = {
    TuiStage.MENU: "menu",
    TuiStage.RUNNING: "running",
    TuiStage.REVIEW: "review",
    TuiStage.STATUS: "status",
    TuiStage.PREPARING: "preparing",
    TuiStage.DELETING: "deleting",
    TuiStage.DONE: "done",
    TuiStage.ERROR: "error",
}

NAME_TO_STAGE: dict[str, TuiStage] = {v: k for k, v in STAGE_TO_NAME.items()}


@dataclass(frozen=True)
class TuiSessionState:
    stage: TuiStage = TuiStage.MENU
    mode: ModeName = "welcome"
    request_gen: int = 0
    expanding: str | None = None

    @property
    def stage_name(self) -> StageName:
        return STAGE_TO_NAME[self.stage]

    @property
    def busy(self) -> bool:
        return engine.tui_is_busy(int(self.stage))

    @property
    def can_quit(self) -> bool:
        return engine.tui_can_quit(int(self.stage))


def choose_mode(state: TuiSessionState, mode: Literal["clean", "status"]) -> TuiSessionState | None:
    """Select `clean` or `status` when idle; returns `None` if busy."""
    if state.busy:
        return None
    return replace(state, mode=mode, expanding=None)


def begin_drill_in(state: TuiSessionState, path: str) -> TuiSessionState | None:
    """Mark a Status drill-in target before `START_SCAN`; returns `None` if busy."""
    if state.busy:
        return None
    return replace(state, expanding=path)


def force_stage(state: TuiSessionState, stage_name: StageName) -> TuiSessionState:
    """Synchronize initial mount or modal cancellation back to a quiescent stage."""
    target = NAME_TO_STAGE[stage_name]
    expanding = state.expanding if target == TuiStage.RUNNING else None
    return replace(state, stage=target, expanding=expanding)


def set_session_mode(state: TuiSessionState, mode: ModeName) -> TuiSessionState:
    """Authoritative owner setter for TUI mode (used by direct property assignment/tests)."""
    return replace(state, mode=mode)


def set_session_expanding(state: TuiSessionState, expanding: str | None) -> TuiSessionState:
    """Authoritative owner setter for TUI drill-in target."""
    return replace(state, expanding=expanding)


def reduce_tui_session(
    state: TuiSessionState,
    event: TuiEvent,
    *,
    event_gen: int | None = None,
    was_cancelled: bool = False,
    has_report: bool = False,
    is_demo: bool = False,
) -> tuple[TuiSessionState, TuiEffect]:
    """Pure, total TUI state transition enforcing monotonic generation ownership."""
    gen = state.request_gen if event_gen is None else event_gen
    next_stage_int, effect_int, next_gen = engine.tui_reduce(
        int(state.stage),
        state.mode == "clean",
        state.request_gen,
        int(event),
        gen,
        was_cancelled,
        state.expanding is not None,
        has_report,
        is_demo,
    )
    next_stage = TuiStage(next_stage_int)
    effect = TuiEffect(effect_int)
    if effect == TuiEffect.NONE:
        return state, effect

    next_expanding: str | None = state.expanding
    if (
        effect
        in (
            TuiEffect.CLEAR_REPORT,
            TuiEffect.PRESERVE_DRILL_PARENT,
            TuiEffect.ACCEPT_REPORT,
        )
        or next_stage != TuiStage.RUNNING
    ):
        next_expanding = None

    return (
        replace(
            state,
            stage=next_stage,
            request_gen=next_gen,
            expanding=next_expanding,
        ),
        effect,
    )
