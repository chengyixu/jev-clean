"""Differential equivalence & algebraic property tests between Rattle MH_DYLIB and legacy Python."""

from __future__ import annotations

import itertools
import platform
import random
from pathlib import PurePath

import pytest

from jev_clean.domain import engine, legacy_core, rattle_core
from jev_clean.domain.models import Candidate, Decision, Fingerprint
from jev_clean.domain.policy import apply_policy
from jev_clean.domain.storage_map import MapEntry, layout_tiles, recommended_ids, toggle_selection


def _sample_candidate(
    *,
    path: str = "/Users/demo/Library/Caches/pkg/item",
    symlink: bool = False,
    regular: bool = True,
    unit: str = "file",
    operation: str = "trash",
    scan_complete: bool = True,
    execution_issue: str = "",
    mixed: bool = False,
) -> Candidate:
    evidence = (
        {"file_extensions": ".zip:1,.txt:2", "directory_extensions": "[none]:0"}
        if mixed
        else {"file_extensions": ".bin:3", "directory_extensions": "[none]:0"}
    )
    return Candidate(
        id=path,
        path=path,
        kind="cache",
        allocated_bytes=4096,
        age_seconds=86400.0,
        fingerprint=Fingerprint(1, 2, 4096, 100, 100, 501, 1),
        regular=regular,
        symlink=symlink,
        scan_complete=scan_complete,
        evidence=evidence,
        execution_issue=execution_issue,
        unit=unit,
        operation=operation,
    )


def test_rattle_dylib_is_default_engine_on_apple_silicon():
    if platform.system() == "Darwin" and platform.machine() == "arm64":
        assert rattle_core.dylib_available()
        assert engine.active_engine() == "rattle"
        diag = engine.engine_diagnostics()
        assert diag["active"] == "rattle"
        assert diag["rattle_dylib_loaded"] is True
        assert diag["rattle_abi_version"] == 1
        assert isinstance(diag["rattle_dylib_sha256"], str) and len(str(diag["rattle_dylib_sha256"])) == 64


@pytest.mark.skipif(not rattle_core.dylib_available(), reason="arm64-macos Rattle MH_DYLIB required")
def test_exhaustive_policy_matrix_rattle_vs_legacy_equivalence():
    """Exhaustively check all 2^10 * 5 = 5,120 cells of the policy decision matrix."""
    bools = (False, True)
    for (
        symlink,
        regular,
        is_dir,
        is_trash,
        scan_ok,
        store_overlap,
        mixed,
        existing_issue,
        prob_pos,
        prob_argmax,
    ) in itertools.product(bools, repeat=10):
        for decision_kind in (0, 1, 2, 3, 4):
            r_out = rattle_core.eval_policy_rattle(
                symlink=symlink,
                regular=regular,
                is_directory=is_dir,
                is_trash_op=is_trash,
                scan_complete=scan_ok,
                owner_store_overlap=store_overlap,
                mixed_archive=mixed,
                has_existing_issue=existing_issue,
                decision_kind=decision_kind,
                remove_prob_positive=prob_pos,
                remove_prob_argmax=prob_argmax,
            )
            l_out = legacy_core.eval_policy_flags(
                symlink=symlink,
                regular=regular,
                is_directory=is_dir,
                is_trash_op=is_trash,
                scan_complete=scan_ok,
                owner_store_overlap=store_overlap,
                mixed_archive=mixed,
                has_existing_issue=existing_issue,
                decision_kind=decision_kind,
                remove_prob_positive=prob_pos,
                remove_prob_argmax=prob_argmax,
            )
            assert r_out == l_out

            # Safety dominance invariants proved in AnTT & Lean 4:
            _, eligible, recommended, selectable = r_out
            if symlink or (not regular and not is_dir) or not scan_ok or existing_issue:
                assert not eligible and not selectable
            if is_trash and (store_overlap or mixed):
                assert not eligible and not selectable
            if selectable:
                assert eligible and recommended and decision_kind == 1 and prob_pos and prob_argmax


@pytest.mark.skipif(not rattle_core.dylib_available(), reason="arm64-macos Rattle MH_DYLIB required")
def test_end_to_end_apply_policy_rattle_matches_legacy_core():
    rng = random.Random(20261226)
    decisions = [
        None,
        Decision(
            "remove",
            {"remove": 0.9, "review": 0.05, "keep": 0.05},
            "test",
            1.0,
            orders_agreeing=6,
            orders_total=6,
        ),
        Decision("remove", {"remove": 0.4, "review": 0.5, "keep": 0.1}, "test", 1.0),
        Decision("remove", {"remove": 0.0, "review": 0.0, "keep": 0.0}, "test", 1.0),
        Decision("review", {"remove": 0.2, "review": 0.7, "keep": 0.1}, "test", 1.0),
        Decision("keep", {"remove": 0.05, "review": 0.05, "keep": 0.9}, "test", 1.0),
    ]
    stores = (PurePath("/Users/demo/.local/share/uv"),)
    for _ in range(300):
        in_store = rng.choice((False, True))
        path = (
            "/Users/demo/.local/share/uv/tools/ruff" if in_store else "/Users/demo/Library/Caches/tool/entry"
        )
        cand = _sample_candidate(
            path=path,
            symlink=rng.choice((False, True)),
            regular=rng.choice((False, True)),
            unit=rng.choice(("file", "directory")),
            operation=rng.choice(("trash", "owner_prune")),
            scan_complete=rng.choice((False, True)),
            execution_issue=rng.choice(("", "Changed after the scan")),
            mixed=rng.choice((False, True)),
        )
        dec = rng.choice(decisions)
        with engine.use_engine("rattle"):
            via_rattle = apply_policy(cand, dec, stores)
        via_legacy = legacy_core.apply_policy_legacy(cand, dec, stores)
        assert via_rattle == via_legacy
        assert via_rattle.selectable == via_legacy.selectable


@pytest.mark.skipif(not rattle_core.dylib_available(), reason="arm64-macos Rattle MH_DYLIB required")
def test_exhaustive_journal_transitions_and_recovery_rattle_vs_legacy():
    for s_from, s_to in itertools.product(range(6), range(6)):
        assert rattle_core.journal_can_transition_rattle(s_from, s_to) == (
            legacy_core.journal_can_transition_legacy(s_from, s_to)
        )

    bools = (False, True)
    for state in range(6):
        for se, sm, te, tm, sh in itertools.product(bools, repeat=5):
            r_act = rattle_core.plan_journal_recovery_rattle(state, se, sm, te, tm, sh)
            l_act = legacy_core.plan_journal_recovery_legacy(state, se, sm, te, tm, sh)
            assert r_act == l_act
            if r_act == 1:  # RESTORE_FROM_TRASH
                assert not se and te and tm and state in (0, 1)
            if r_act == 2:  # RECONCILE_UNMOVED
                assert state == 0 and se and sm and not te
            if r_act == 7:  # COMPLETE_RESTORED
                assert state == 1 and se and sm and not te
            if r_act == 8:  # UNLINK_DUPLICATE_TRASH
                assert state in (0, 1) and se and te and sh

    # Boundary precondition guards (#8): out-of-range u8/span/total raise ValueError cleanly
    # rather than silently truncating via `& 0xFF` or violating proved AnTT preconditions!
    assert rattle_core.eval_policy_rattle(
        symlink=False,
        regular=True,
        is_directory=False,
        is_trash_op=True,
        scan_complete=True,
        owner_store_overlap=False,
        mixed_archive=False,
        has_existing_issue=False,
        decision_kind=257,  # 257 & 0xFF == 1 (DECISION_REMOVE), must NOT become selectable!
        remove_prob_positive=True,
        remove_prob_argmax=True,
    ) == legacy_core.eval_policy_flags(
        symlink=False,
        regular=True,
        is_directory=False,
        is_trash_op=True,
        scan_complete=True,
        owner_store_overlap=False,
        mixed_archive=False,
        has_existing_issue=False,
        decision_kind=257,
        remove_prob_positive=True,
        remove_prob_argmax=True,
    )
    assert rattle_core.journal_can_transition_rattle(256, 1) is False
    assert legacy_core.journal_can_transition_legacy(256, 1) is False
    assert rattle_core.usage_bar_filled_rattle(1 << 64, 10) == 10
    assert legacy_core.usage_bar_filled_legacy(1 << 64, 10) == 10
    with pytest.raises(ValueError, match="out of Rattle contract bounds"):
        rattle_core.treemap_split_cut_rattle(1, 0, 10)
    with pytest.raises(ValueError, match="out of Rattle contract bounds"):
        rattle_core.tui_reduce_rattle(0, True, -1, 0, 0, False, False, False, False)


@pytest.mark.skipif(not rattle_core.dylib_available(), reason="arm64-macos Rattle MH_DYLIB required")
def test_exhaustive_tui_reducer_rattle_vs_legacy():
    bools = (False, True)
    for stage in range(9):
        assert rattle_core.tui_is_busy_rattle(stage) == legacy_core.tui_is_busy_legacy(stage)
        assert rattle_core.tui_can_quit_rattle(stage) == legacy_core.tui_can_quit_legacy(stage)
        for event in range(11):
            for active_gen, event_gen in ((0, 0), (3, 3), (3, 2)):
                for clean, cancelled, drilling, has_rep, demo in itertools.product(bools, repeat=5):
                    r = rattle_core.tui_reduce_rattle(
                        stage, clean, active_gen, event, event_gen, cancelled, drilling, has_rep, demo
                    )
                    l_res = legacy_core.tui_reduce_legacy(
                        stage, clean, active_gen, event, event_gen, cancelled, drilling, has_rep, demo
                    )
                    assert r == l_res


@pytest.mark.skipif(not rattle_core.dylib_available(), reason="arm64-macos Rattle MH_DYLIB required")
def test_treemap_geometry_usage_bar_and_category_conservation_properties():
    rng = random.Random(424242)
    for _ in range(500):
        w = rng.randint(1, 240)
        h = rng.randint(1, 80)
        assert rattle_core.treemap_split_horizontal_rattle(w, h) == (
            legacy_core.treemap_split_horizontal_legacy(w, h)
        )
        span = rng.randint(2, 500)
        total = rng.randint(1, 10**15)
        first = rng.randint(0, total)
        cut_r = rattle_core.treemap_split_cut_rattle(span, first, total)
        cut_l = legacy_core.treemap_split_cut_legacy(span, first, total)
        assert cut_r == cut_l
        assert 1 <= cut_r < span

        pct_bps = rng.randint(0, 12000)
        bw = rng.randint(0, 60)
        bf_r = rattle_core.usage_bar_filled_rattle(pct_bps, bw)
        bf_l = legacy_core.usage_bar_filled_legacy(pct_bps, bw)
        assert bf_r == bf_l and 0 <= bf_r <= bw

        used = rng.randint(0, 10**15)
        sys_b = rng.randint(0, 10**15)
        named_b = rng.randint(0, 10**15)
        other_b = rng.randint(0, 10**15)
        res_r, disc_r = rattle_core.category_discrepancy_rattle(used, sys_b, named_b, other_b)
        res_l, disc_l = legacy_core.category_discrepancy_legacy(used, sys_b, named_b, other_b)
        assert (res_r, disc_r) == (res_l, disc_l)
        assert res_r + disc_r == other_b

    # Randomized full layout_tiles area-conservation & zero-overlap invariant:
    for _ in range(80):
        width = rng.randint(1, 120)
        height = rng.randint(1, 40)
        count = rng.randint(1, 14)
        entries = [MapEntry(f"e{i}", f"e{i}", rng.randint(1, 10**12)) for i in range(count)]
        with engine.use_engine("rattle"):
            tiles_r = layout_tiles(entries, width, height)
        with engine.use_engine("legacy"):
            tiles_l = layout_tiles(entries, width, height)
        assert tiles_r == tiles_l
        total_area = sum(t.width * t.height for t in tiles_r)
        assert total_area == width * height
        for idx, a in enumerate(tiles_r):
            assert a.width >= 1 and a.height >= 1
            assert 0 <= a.x and a.x + a.width <= width
            assert 0 <= a.y and a.y + a.height <= height
            for b in tiles_r[idx + 1 :]:
                disjoint = (
                    a.x + a.width <= b.x
                    or b.x + b.width <= a.x
                    or a.y + a.height <= b.y
                    or b.y + b.height <= a.y
                )
                assert disjoint


def test_selection_disjointness_algebra_under_random_toggles():
    rng = random.Random(99)
    paths = [
        "/a",
        "/a/b",
        "/a/b/c",
        "/a/d",
        "/x",
        "/x/y",
        "/z",
    ]
    decision = Decision("remove", {"remove": 0.95, "review": 0.03, "keep": 0.02}, "test", 1.0)
    items = [apply_policy(_sample_candidate(path=p), decision) for p in paths]
    by_id = {c.id: PurePath(c.path) for c in items}

    selected = recommended_ids(items)
    assert selected == {"/a", "/x", "/z"}

    for _ in range(300):
        chosen = rng.choice(items)
        selected = toggle_selection(selected, chosen, items)
        ordered = sorted(selected)
        for idx, left_id in enumerate(ordered):
            for right_id in ordered[idx + 1 :]:
                lp, rp = by_id[left_id], by_id[right_id]
                assert not lp.is_relative_to(rp) and not rp.is_relative_to(lp)
