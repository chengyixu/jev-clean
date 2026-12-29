# Decisions and Risks Log — `jev-clean` Rattle Core Rewrite & Architectural Hardening

Author: Chengyi Xu · Nexora

## 1. Confirmed Bugs Fixed (Root Cause + Regression Proof)

1. **TrashJournal Pre-Rename & Mid-Restore Crash Stranding (`src/jev_clean/infrastructure/trash.py`, `src/jev_clean/domain/journal_state.py`)**
   - **Root cause**:
     - **Pre-rename crash**: `TrashStore.move()` writes `"state": "pending"` to `<batch>.json` before `rename_exclusive(source.name, token, parent, target)`. If the process crashed (or pre-rename re-stat failed) before `rename_exclusive`, `source` remained in place and `token` never entered `~/.Trash/jev-clean-<batch>/`. Subsequent `jev-clean restore <batch>` unconditionally required `source` to be absent, raising `"Source exists; never overwrite"` and leaving the entry permanently stranded in `"pending"`.
     - **Mid-restore crashes**: `TrashStore.restore()` performs `os.link(token -> source)` followed by `os.unlink(token)` followed by `save_private(..., "restored")`. Crashing between `os.link` and `os.unlink` left both paths hardlinked to the same inode (`nlink == recorded.nlink + 1`); crashing after `os.unlink` (or `rename_exclusive`) and before `save_private` left `"staged"` with `source` restored and `token` absent. In both crash windows, re-running `restore()` failed with `"Source exists; never overwrite"` and stranded the entry forever.
   - **Fix**: Introduced single-owner `journal_state.py` (`Pending | Staged | Restored | AbortedUnmoved`) and 9-action `RecoveryAction` planner backed by the AnTT-proved Rattle core (`jev_journal_can_transition`, `jev_plan_journal_recovery`):
     - Pre-rename `"pending"` (`source` matches fingerprint, `trash` absent) reconciles cleanly to terminal `"aborted_unmoved"`.
     - Mid-restore post-unlink `"staged"` (`source` matches fingerprint, `trash` absent) completes cleanly to terminal `"restored"` (`COMPLETE_RESTORED`).
     - Mid-restore hardlink `"pending"`/`"staged"` (`source` and `trash` share `(dev, ino)` matching recorded fingerprint with `st_nlink == recorded.nlink + 1`) unlinks only the duplicate `trash` hardlink and transitions to `"restored"` (`UNLINK_DUPLICATE_TRASH`).
     - Malformed/corrupted individual entries in `<batch>.json` are isolated into `RestoreResult.failed` instead of aborting recovery of healthy sibling entries.
     - Whenever a distinct file exists at `source`, `restore()` still refuses without overwriting (`ERR_SOURCE_EXISTS`).
   - **Proof & regression tests**:
     - AnTT contracts on `jev_journal_can_transition` & `jev_plan_journal_recovery` (`rattle_core/src/main.rt`).
     - TLA+ non-atomic step model `formal/tla/TrashJournalRecovery.tla` (`TrashJournalRecovery_Fixed.cfg` PASS; `TrashJournalRecovery_BuggyPreRenameCrash.cfg` FAIL reproduces v0.4.4 stranding).
     - Lean 4 `journal_terminal_final_and_acyclic` & `journal_recovery_never_overwrites_and_respects_transitions` over all 160 recovery rows (`formal/lean/Proofs.lean`).
     - Unit regression tests in `tests/test_hardened_state_and_toctou.py`.

2. **Root Diagnostic Trace Deletion Pathname TOCTOU (`src/jev_clean/infrastructure/system_traces.py`)**
   - **Root cause**: `delete_traces()` ran `path.lstat()` + `trace_allowed(path, info)` and then unlinked by full pathname `os.unlink(path)` as root, leaving a pathname TOCTOU window if any ancestor directory under a trace root was replaced by a symlink between `lstat()` and `unlink()`.
   - **Fix**: Pin `path.parent` step-by-step via `O_NOFOLLOW | O_DIRECTORY` descriptors (`directory_fd(path.parent)`), re-stat `os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)` right at the open descriptor, verify `trace_allowed` and max-depth bounds, and unlink via `os.unlink(path.name, dir_fd=parent_fd)`.
   - **Regression test**: `tests/test_hardened_state_and_toctou.py::test_delete_traces_blocks_ancestor_symlink_swap_and_mid_flight_inode_swap`.

3. **TUI Shared `cancel_event` Overwrite, Coupled Mutable Flags, Clipped Undo Command & Modal Report Loss (`src/jev_clean/ui/app.py`, `src/jev_clean/domain/tui_state.py`)**
   - **Root cause**:
     - `JevCleanApp` mutated `self.stage`, `self.busy`, `self.expanding`, and `self.cancel_event = threading.Event()` independently without a generation token; starting a new scan/prepare overwrote `self.cancel_event`, allowing an older worker's late callback to clobber newer UI state.
     - In `"done"` and `"error"` stages, `#summary` remained capped at `max-height: 3` while `#trace` was hidden in `"done"`, clipping `Undo: jev-clean restore <batch_id>` whenever 2+ items were skipped.
     - Pressing `1` (`choose("clean")`) from an existing `Status` report cleared `self.report` before `DepthScreen` confirmation, losing the report if the user pressed `Esc` on `DepthScreen`; `#search` lacked `Input.Submitted` focus return; `_present_update` ignored generation staleness.
   - **Fix**: Replaced coupled flags with immutable `TuiSessionState` (`tui_state.py`) and pure total reducer `reduce_tui_session` backed by Rattle (`jev_tui_reduce`, `jev_tui_is_busy`, `jev_tui_can_quit`), derived `busy` purely from `stage`, isolated per-generation `threading.Event` tokens, uncapped `#summary` height in `"done"`/`"error"`, deferred report clearing until `DepthScreen` confirmation, added `@on(Input.Submitted, "#search")`, and gated `_present_update` on active generation and idle state.
   - **Proof & regression tests**:
     - TLA+ `formal/tla/TuiWorkerLifecycle_Fixed.cfg` (PASS, covering `running`, `preparing`, `deleting`) & `TuiWorkerLifecycle_BuggySharedCancelEvent.cfg` (FAIL reproduces v0.4.4 race).
     - Lean 4 `tui_stale_generations_are_noops`, `tui_totality_monotonicity_and_no_user_stuck`, & `tui_every_busy_stage_exits_to_menu_reachable_quiescent`.
     - Chaos suite `tests/test_tui_lifecycle_chaos.py` (6,000 randomized steps across both engines) & `tests/test_hardened_state_and_toctou.py`.

4. **Cross-Thread & Sudo Subprocess Engine Selection Propagation (`src/jev_clean/domain/engine.py`, `src/jev_clean/cli.py`)**
   - **Root cause**: `set_engine("legacy")` stored the choice only in a `ContextVar`, which Python does not copy to `@work(thread=True)` / `ThreadPoolExecutor` worker threads, causing TUI background scans in `--engine legacy` to silently call the Rattle dylib on worker threads; `jev-clean --engine legacy traces` sudo re-exec also omitted `--engine`.
   - **Fix**: Split `set_engine()` (process-wide lock-guarded default inherited by all worker threads, plus `JEV_CLEAN_ENGINE` fallback inside `active_engine()`) from `use_engine()` (thread/task-local `ContextVar` override for differential tests), and forwarded `--engine` across `traces` sudo re-exec.

## 2. Pure Structural / DRY Cleanups & Performance Improvements (Behavior-Preserving)

1. **Dual-Engine Architecture (`rattle` Proved `MH_DYLIB` + Preserved `legacy` Pure Python)**:
   - Added `rattle_core/` (`src/main.rt`, `proofs/Lib.antt`) compiled via `rattle-macos prove --dylib` (`rattle verdict --dylib --bodies`) to `src/jev_clean/domain/_bin/libjev_clean_rattle.dylib`.
   - Preserved exact pure-Python v0.4.4 domain logic in `src/jev_clean/domain/legacy_core.py`, selectable via `--engine legacy`, `JEV_CLEAN_ENGINE=legacy`, or `jev-clean-legacy`.
   - Exhaustive differential equivalence tests (`tests/test_rattle_differential_properties.py`) verify 100% parity across all 5,120 policy cells, 192 journal recovery inputs (`6` states × `32` flag combinations), 9,504 sampled TUI transitions (`5,120` canonical stage×event×flag cells), treemap cuts, usage bars, and category residuals.
2. **Owner-Tool Discovery Deduplication (`src/jev_clean/infrastructure/owner_tools.py`)**:
   - Snapshots `/bin/ps` once per `owner_observations()` call (instead of once per installed package manager) and avoids re-querying primary store paths in `protected_stores(observations)` when already observed.
3. **Hermetic Test Suite Isolation & >2.5x Speedup (`tests/conftest.py`)**:
   - Isolated leaked host-wide `/usr/sbin/lsof`, `/usr/bin/log`, `/usr/sbin/diskutil`, and host `npm`/`pnpm`/`go`/`uv`/`pip3` subprocesses when tests run with default `executables=None`, cutting full test runtime (even *with* coverage instrumentation enabled) from **191.26s** down to **~75s** (~45s without coverage) while keeping direct `native.open_files` and `owner_tools` unit tests 100% real.
4. **Local Executable Ratchets (`scripts/repo-guards.sh`, `scripts/verify.sh`)**:
   - Added recursive AST non-owner state-write ratchets (`entry["state"]` across `Assign`/`AnnAssign`/`AugAssign`/`Delete`/tuple-unpacking/dict literals/`.update`/`.setdefault`, and `.stage` / `setattr` / `dataclasses.replace` outside `tui_state.py`), cross-layer alias-aware UI/domain import checks, pure domain constant check, `domain` `Any` count ratchet (`8/8`), Rattle dylib signature check, Lean table-drift check, and TLA+ Fixed/Buggy verification directly into local `scripts/verify.sh` (no hosted CI).

## 3. Ambiguous Behavior Notes & Honest Verification Boundaries (For Human Review)

1. **New Terminal Journal State Name (`"aborted_unmoved"`)**:
   - Journal files (`~/.local/state/jev-clean/<batch>.json`) remain schema version `1` and gain `"aborted_unmoved"` only when a `"pending"` entry never moved out of its source path before a crash/error. Existing `"pending"`, `"staged"`, and `"restored"` entries remain 100% compatible; external scripts parsing `history` JSON that enumerate `entry["state"]` exhaustively should accept `"aborted_unmoved"`.
2. **Honest Rattle `arm64-macos` Verification Boundary**:
   - All functions in `rattle_core/src/main.rt` are machine-checked by AnTT (`rattle theorem` + `rattle verdict --dylib --bodies`, with zero `--unproved` build step) for totality, overflow freedom, and functional contracts, and Stage 0 `RattleMacOS` proves structural Mach-O / `MH_DYLIB` / flag-encoding / errno-injectivity theorems in `antt-core --kernel proved`. As documented in `rattle/bootstrap/macos/README.md`, Rattle's native `arm64-macos` code generator does not carry an ARM64 ISA semantic refinement theorem (unlike upstream `x86_64-linux`); runtime equivalence of `libjev_clean_rattle.dylib` is pinned by exhaustive differential testing against `legacy_core.py` and 16 Lean 4 `decide` theorems over the exported tables.

## 4. v0.6.0 — v10 Observations, v4 Adapter, Owner Interfaces & Clean TUI Views

1. **Confirmed Bugs Fixed**:
   - **`.venv/lib` ancestor role asymmetry (`src/jev_clean/infrastructure/evidence.py`)**: Live read-only validation caught `.venv/lib` inheriting `CACHEDIR.TAG` from `.venv` via `observe_disposal` without inheriting `python-virtualenv` from `.venv/pyvenv.cfg`. Fixed via `_in_python_virtualenv(path, home)` mirroring `observe_disposal`'s ancestor walk; pinned by `tests/test_observation_v10.py`.
   - **`uv 0.13+` help-phrase drift and `xcrun simctl help delete` stderr output (`src/jev_clean/infrastructure/owner_tools.py`)**: `uv 0.13.6` changed its prune help wording so `uv cache prune` stopped being offered, and `xcrun simctl help delete` writes its help text to `stderr` with exit code `0`. Fixed by supporting tuple phrases and matching normalized `stdout + stderr` on exit code `0`; pinned by `tests/test_owner_v10.py`.
   - **Owner-only cleanup summary misreporting (`src/jev_clean/ui/app.py`)**: `cleanup_summary()` reported `"0 B moved to Trash"` when only `owner_prune` operations ran. Fixed to distinguish Trash moves from irreversible owner commands; pinned by `tests/test_clean_views_tui.py`.
2. **Product & Model Changes**:
   - Added v10 verified storage roles (`python-virtualenv`, `cargo-home`, `gradle-home`, `huggingface-cache`), protected `cargo`/`gradle` toolchain homes in `managed_stores()`, added `brew cleanup` and `xcrun simctl delete unavailable`, and pinned `jev-cleanup-laya-runtime-observations-v4` (`bed935513a0569b93d34b28599437d3be88b7910`, SHA-256 `2ee300dee2fa27180ea8c1e939c78dd805f41a48cd161de596f51e29b5345da6`).
   - Added isolated Clean TUI sub-views (`F` default Trash files, `O` Owner commands with separate selection set, `V` strictly read-only Needs review) preserving all `ACTUAL-FILE-REGRESSION.md` invariants.
   - Known model errors retained transparently: `v4` has 1 marginal false removal on `pip` with unknown process activity (mechanically blocked at apply time by `owner_execution.py`) and 1 inherited base-Laya false removal on plain-English `offline_model`.
