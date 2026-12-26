"""C-ABI bridge to the AnTT-proved Rattle `MH_DYLIB` core (`libjev_clean_rattle.dylib`).

Pure functional domain wrapper: loads the package-local shared library via `ctypes`,
enforces Rattle `requires` preconditions at the Python boundary (raising `ValueError`
rather than trapping on out-of-contract inputs), and exposes typed zero-side-effect
calls matching `legacy_core.py`.
"""

from __future__ import annotations

import ctypes
import hashlib
import platform
from pathlib import Path

DYLIB_PATH = Path(__file__).resolve().parent / "_bin" / "libjev_clean_rattle.dylib"
EXPECTED_ABI_VERSION = 1
MAX_SAFE_BYTES = 1_152_921_504_606_846_976  # 2^60 (1 EiB), matching Rattle `requires`

_LIB_CACHE: ctypes.CDLL | None = None
_SHA256_CACHE: str | None = None


def dylib_available() -> bool:
    return platform.system() == "Darwin" and platform.machine() == "arm64" and DYLIB_PATH.is_file()


def dylib_sha256() -> str | None:
    global _SHA256_CACHE
    if not DYLIB_PATH.is_file():
        return None
    if _SHA256_CACHE is None:
        _SHA256_CACHE = hashlib.sha256(DYLIB_PATH.read_bytes()).hexdigest()
    return _SHA256_CACHE


def reset_dylib_cache() -> None:
    global _LIB_CACHE, _SHA256_CACHE
    _LIB_CACHE = None
    _SHA256_CACHE = None


def load_rattle_dylib() -> ctypes.CDLL:
    global _LIB_CACHE
    if _LIB_CACHE is not None:
        return _LIB_CACHE
    if not dylib_available():
        raise RuntimeError(f"Rattle arm64-macos dylib unavailable at {DYLIB_PATH}")

    lib = ctypes.CDLL(str(DYLIB_PATH))

    lib.jev_rattle_abi_version.argtypes = []
    lib.jev_rattle_abi_version.restype = ctypes.c_uint32

    lib.jev_eval_policy.argtypes = [
        ctypes.c_bool,  # symlink
        ctypes.c_bool,  # regular
        ctypes.c_bool,  # is_directory
        ctypes.c_bool,  # is_trash_op
        ctypes.c_bool,  # scan_complete
        ctypes.c_bool,  # owner_store_overlap
        ctypes.c_bool,  # mixed_archive
        ctypes.c_bool,  # has_existing_issue
        ctypes.c_uint8,  # decision_kind
        ctypes.c_bool,  # remove_prob_positive
        ctypes.c_bool,  # remove_prob_argmax
    ]
    lib.jev_eval_policy.restype = ctypes.c_uint32

    lib.jev_journal_can_transition.argtypes = [ctypes.c_uint8, ctypes.c_uint8]
    lib.jev_journal_can_transition.restype = ctypes.c_bool

    lib.jev_plan_journal_recovery.argtypes = [
        ctypes.c_uint8,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_bool,
        ctypes.c_bool,
    ]
    lib.jev_plan_journal_recovery.restype = ctypes.c_uint8

    lib.jev_tui_is_busy.argtypes = [ctypes.c_uint8]
    lib.jev_tui_is_busy.restype = ctypes.c_bool

    lib.jev_tui_can_quit.argtypes = [ctypes.c_uint8]
    lib.jev_tui_can_quit.restype = ctypes.c_bool

    lib.jev_tui_reduce.argtypes = [
        ctypes.c_uint8,  # stage
        ctypes.c_bool,  # mode_is_clean
        ctypes.c_uint32,  # active_gen
        ctypes.c_uint8,  # event
        ctypes.c_uint32,  # event_gen
        ctypes.c_bool,  # was_cancelled
        ctypes.c_bool,  # is_drilling
        ctypes.c_bool,  # has_report
        ctypes.c_bool,  # is_demo
    ]
    lib.jev_tui_reduce.restype = ctypes.c_uint64

    lib.jev_treemap_split_horizontal.argtypes = [ctypes.c_uint64, ctypes.c_uint64]
    lib.jev_treemap_split_horizontal.restype = ctypes.c_bool

    lib.jev_treemap_split_cut.argtypes = [ctypes.c_uint64, ctypes.c_uint64, ctypes.c_uint64]
    lib.jev_treemap_split_cut.restype = ctypes.c_uint64

    lib.jev_usage_bar_filled.argtypes = [ctypes.c_uint64, ctypes.c_uint64]
    lib.jev_usage_bar_filled.restype = ctypes.c_uint64

    lib.jev_category_discrepancy.argtypes = [
        ctypes.c_int64,
        ctypes.c_int64,
        ctypes.c_int64,
        ctypes.c_int64,
        ctypes.POINTER(ctypes.c_int64),
    ]
    lib.jev_category_discrepancy.restype = ctypes.c_int64

    abi = int(lib.jev_rattle_abi_version())
    if abi != EXPECTED_ABI_VERSION:
        raise RuntimeError(f"Rattle dylib ABI mismatch: expected {EXPECTED_ABI_VERSION}, got {abi}")

    _LIB_CACHE = lib
    return lib


def eval_policy_rattle(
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
    lib = load_rattle_dylib()
    # Clamp unknown/out-of-u8 decision codes to `4` ("other"), never wrapping `257 & 0xFF -> 1`!
    dk = decision_kind if 0 <= decision_kind <= 3 else 4
    packed = int(
        lib.jev_eval_policy(
            symlink,
            regular,
            is_directory,
            is_trash_op,
            scan_complete,
            owner_store_overlap,
            mixed_archive,
            has_existing_issue,
            dk,
            remove_prob_positive,
            remove_prob_argmax,
        )
    )
    issue = packed & 0xF
    recommended = bool(packed & 0x10)
    eligible = bool(packed & 0x20)
    selectable = bool(packed & 0x40)
    return issue, eligible, recommended, selectable


def journal_can_transition_rattle(from_state: int, to_state: int) -> bool:
    if not (0 <= from_state <= 255 and 0 <= to_state <= 255):
        return False
    return bool(load_rattle_dylib().jev_journal_can_transition(from_state, to_state))


def plan_journal_recovery_rattle(
    state: int,
    source_exists: bool,
    source_matches_fp: bool,
    trash_exists: bool,
    trash_matches_fp: bool,
    same_hardlink_inode: bool = False,
) -> int:
    code = state if 0 <= state <= 255 else 255
    return int(
        load_rattle_dylib().jev_plan_journal_recovery(
            code,
            source_exists,
            source_matches_fp,
            trash_exists,
            trash_matches_fp,
            same_hardlink_inode,
        )
    )


def tui_is_busy_rattle(stage: int) -> bool:
    if not (0 <= stage <= 255):
        return False
    return bool(load_rattle_dylib().jev_tui_is_busy(stage))


def tui_can_quit_rattle(stage: int) -> bool:
    if not (0 <= stage <= 255):
        return True
    return bool(load_rattle_dylib().jev_tui_can_quit(stage))


def tui_reduce_rattle(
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
    if not (0 <= active_gen < 1_000_000_000 and 0 <= event_gen <= 0xFFFFFFFF):
        raise ValueError("tui_reduce_rattle generation out of Rattle contract bounds")
    st = stage if 0 <= stage <= 255 else 255
    ev = event if 0 <= event <= 255 else 255
    packed = int(
        load_rattle_dylib().jev_tui_reduce(
            st,
            mode_is_clean,
            active_gen,
            ev,
            event_gen,
            was_cancelled,
            is_drilling,
            has_report,
            is_demo,
        )
    )
    next_stage = packed & 0x7
    effect = (packed >> 3) & 0x7
    next_gen = packed >> 6
    return next_stage, effect, next_gen


def treemap_split_horizontal_rattle(width: int, height: int) -> bool:
    if not (0 <= width <= 0xFFFFFFFFFFFFFFFF and 0 <= height <= 1_000_000):
        raise ValueError("treemap_split_horizontal_rattle dimensions out of Rattle contract bounds")
    return bool(load_rattle_dylib().jev_treemap_split_horizontal(width, height))


def treemap_split_cut_rattle(span: int, first_bytes: int, total_bytes: int) -> int:
    if not (2 <= span <= 1_000_000 and 0 <= first_bytes <= total_bytes <= MAX_SAFE_BYTES and total_bytes > 0):
        raise ValueError("treemap_split_cut_rattle arguments out of Rattle contract bounds")
    return int(load_rattle_dylib().jev_treemap_split_cut(span, first_bytes, total_bytes))


def usage_bar_filled_rattle(percent_bps: int, width: int) -> int:
    if not (0 <= width <= 10_000):
        raise ValueError("usage_bar_filled_rattle width out of Rattle contract bounds")
    clamped_bps = min(max(0, percent_bps), 10_000)
    return int(load_rattle_dylib().jev_usage_bar_filled(clamped_bps, width))


def category_discrepancy_rattle(
    used_bytes: int, system_bytes: int, named_sum: int, other_bytes: int
) -> tuple[int, int]:
    if not all(0 <= v <= MAX_SAFE_BYTES for v in (used_bytes, system_bytes, named_sum, other_bytes)):
        raise ValueError("category_discrepancy_rattle byte totals out of Rattle contract bounds")
    out_res = ctypes.c_int64(0)
    disc = int(
        load_rattle_dylib().jev_category_discrepancy(
            used_bytes, system_bytes, named_sum, other_bytes, ctypes.byref(out_res)
        )
    )
    return int(out_res.value), disc
