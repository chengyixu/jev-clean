"""Chaos & randomized trace simulations for TUI lifecycle ("no user ever gets stuck")."""

from __future__ import annotations

import random

from jev_clean.domain import engine, rattle_core
from jev_clean.domain.tui_state import (
    TuiEffect,
    TuiEvent,
    TuiSessionState,
    TuiStage,
    begin_drill_in,
    choose_mode,
    reduce_tui_session,
)


def _assert_quiescent_exit_reachable(state: TuiSessionState, has_report: bool) -> None:
    """Every non-Deleting state MUST have a deterministic 1- or 2-step exit back to Menu
    (or quiescent Review/Status when cancelling Preparation or Drill-in)."""
    if state.stage == TuiStage.DELETING:
        # Deleting must exit cleanly once its own generation completes or errors.
        done_s, eff = reduce_tui_session(
            state, TuiEvent.DELETE_OK, event_gen=state.request_gen, has_report=has_report
        )
        assert eff == TuiEffect.CLEAR_REPORT and done_s.stage == TuiStage.DONE and not done_s.busy
        menu_s, _ = reduce_tui_session(done_s, TuiEvent.ESCAPE_BACK)
        assert menu_s.stage == TuiStage.MENU and not menu_s.busy
        return

    if state.stage == TuiStage.RUNNING:
        s1, eff1 = reduce_tui_session(state, TuiEvent.ESCAPE_BACK, has_report=has_report)
        assert eff1 == TuiEffect.SIGNAL_CANCEL and s1.stage == TuiStage.RUNNING
        s2, _ = reduce_tui_session(
            s1,
            TuiEvent.SCAN_OK,
            event_gen=s1.request_gen,
            was_cancelled=True,
            has_report=has_report,
        )
        assert not s2.busy and s2.stage in (TuiStage.MENU, TuiStage.STATUS)
        if s2.stage != TuiStage.MENU:
            s3, _ = reduce_tui_session(s2, TuiEvent.ESCAPE_BACK, has_report=has_report)
            assert s3.stage == TuiStage.MENU and not s3.busy
        return

    if state.stage == TuiStage.PREPARING:
        s1, eff1 = reduce_tui_session(state, TuiEvent.ESCAPE_BACK, has_report=has_report)
        assert eff1 == TuiEffect.SIGNAL_CANCEL and s1.stage == TuiStage.PREPARING
        s2, _ = reduce_tui_session(
            s1,
            TuiEvent.PREPARE_DONE,
            event_gen=s1.request_gen,
            was_cancelled=True,
            has_report=has_report,
        )
        assert not s2.busy and s2.stage in (TuiStage.REVIEW, TuiStage.STATUS)
        s3, _ = reduce_tui_session(s2, TuiEvent.ESCAPE_BACK, has_report=has_report)
        assert s3.stage == TuiStage.MENU and not s3.busy
        return

    # Quiescent stages (Menu, Review, Status, Done, Error): 1 Escape reaches Menu!
    assert not state.busy
    s_menu, _ = reduce_tui_session(state, TuiEvent.ESCAPE_BACK, has_report=has_report)
    assert s_menu.stage == TuiStage.MENU and not s_menu.busy


def _run_chaos_simulation(engine_name: engine.EngineName) -> None:
    rng = random.Random(20261226)
    all_events = list(TuiEvent)

    with engine.use_engine(engine_name):
        for _session_idx in range(150):
            state = TuiSessionState()
            has_report = False
            in_flight_gens: list[int] = [0]

            for _step in range(40):
                action_roll = rng.random()
                if action_roll < 0.15:
                    chosen = choose_mode(state, rng.choice(("clean", "status")))
                    if chosen is not None:
                        assert not state.busy
                        state = chosen
                        has_report = False
                elif action_roll < 0.25 and state.stage == TuiStage.STATUS:
                    drilled = begin_drill_in(state, "/Users/demo/Library/Caches")
                    if drilled is not None:
                        state = drilled
                else:
                    ev = rng.choice(all_events)
                    # Mix current generation with stale/out-of-order historical generations!
                    ev_gen = state.request_gen if rng.random() < 0.65 else rng.choice(in_flight_gens)
                    was_cancelled = rng.choice((False, True))
                    is_demo = rng.choice((False, True))
                    prev_state = state
                    next_state, eff = reduce_tui_session(
                        state,
                        ev,
                        event_gen=ev_gen,
                        was_cancelled=was_cancelled,
                        has_report=has_report,
                        is_demo=is_demo,
                    )

                    # Invariant 1: Monotonic request_gen.
                    assert next_state.request_gen >= prev_state.request_gen
                    if next_state.request_gen not in in_flight_gens:
                        in_flight_gens.append(next_state.request_gen)

                    # Invariant 2: Stale worker events NEVER mutate state.
                    if (
                        ev
                        in (
                            TuiEvent.SCAN_OK,
                            TuiEvent.SCAN_ERR,
                            TuiEvent.PREPARE_DONE,
                            TuiEvent.DELETE_OK,
                            TuiEvent.DELETE_ERR,
                        )
                        and ev_gen != prev_state.request_gen
                    ):
                        assert eff == TuiEffect.NONE
                        assert next_state == prev_state

                    # Invariant 3: Busy is strictly coupled to {RUNNING, PREPARING, DELETING}.
                    assert next_state.busy == (
                        next_state.stage in (TuiStage.RUNNING, TuiStage.PREPARING, TuiStage.DELETING)
                    )

                    # Invariant 4: Deleting blocks quit and Escape.
                    if prev_state.stage == TuiStage.DELETING and ev == TuiEvent.ESCAPE_BACK:
                        assert next_state.stage == TuiStage.DELETING and eff == TuiEffect.NONE

                    # Update simulated report presence according to reducer effect.
                    if eff == TuiEffect.ACCEPT_REPORT:
                        has_report = True
                    elif eff == TuiEffect.CLEAR_REPORT:
                        has_report = False
                    elif eff == TuiEffect.PRESERVE_DRILL_PARENT:
                        assert has_report is True

                    state = next_state

                # Invariant 5: No user is ever stuck in any reachable state!
                _assert_quiescent_exit_reachable(state, has_report)


def test_tui_lifecycle_chaos_legacy_engine():
    _run_chaos_simulation("legacy")


def test_tui_lifecycle_chaos_rattle_engine():
    if rattle_core.dylib_available():
        _run_chaos_simulation("rattle")
