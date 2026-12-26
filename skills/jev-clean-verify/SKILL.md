---
name: jev-clean-verify
description: "Run AnTT/Rattle core proofs, Lean 4 finite decision-table theorems, TLA+ crash/worker race models, differential property/chaos suites, and AST architecture ratchets whenever domain policy, Trash journal recovery, TUI worker lifecycle, or root trace deletion changes in jev-clean."
---

# Verify `jev-clean` Formal Invariants & Rattle Functional Core

Use this skill whenever an edit touches any of the verified subsystems below. Run the checks directly from the local workspace (`uv run sh scripts/verify.sh`); never introduce or rely on hosted CI.

## Covered Code & Sync Record

- **Base sync commit**: `22ca96e` (`v0.4.4`, branch `feat/rattle-core`)
- **Covered modules**:
  - `rattle_core/src/main.rt` & `rattle_core/proofs/Lib.antt` — Pure Rattle functional core with AnTT `requires`/`ensures` theorems (`jev_eval_policy`, `jev_journal_can_transition`, `jev_plan_journal_recovery`, `jev_tui_is_busy`, `jev_tui_can_quit`, `jev_tui_reduce`, `jev_treemap_split_horizontal`, `jev_treemap_split_cut`, `jev_usage_bar_filled`, `jev_category_discrepancy`), compiled via `rattle verdict --dylib --bodies` to `src/jev_clean/domain/_bin/libjev_clean_rattle.dylib`.
  - `src/jev_clean/domain/{engine.py,rattle_core.py,legacy_core.py,policy.py,journal_state.py,tui_state.py,storage_map.py,usage.py,models.py}` — Single-owner state machines and dual-engine (`rattle` default + `legacy` pure Python) contracts.
  - `src/jev_clean/infrastructure/trash.py` — `TrashStore.move()` and `TrashStore.restore()` journal transitions and pre-rename / post-rename / mid-restore crash recovery.
  - `src/jev_clean/infrastructure/system_traces.py` — `O_NOFOLLOW` descriptor-pinned root diagnostic trace deletion (`delete_traces`).
  - `src/jev_clean/ui/app.py` — `JevCleanApp` worker generation lifecycle and per-generation cancellation.

Move the sync commit forward only after re-running every check below and confirming that the AnTT contracts, exported Lean 4 tables, and TLA+ step granularity still honestly match the code at the new commit.

## What Each Tool Verifies (and What It Does Not)

1. **Rattle + AnTT (`sh scripts/build_rattle_core.sh`)**:
   - Proves total termination, freedom from arithmetic overflow, policy safety dominance, journal DAG finality, recovery non-overwrite (including mid-restore post-unlink and hardlink recovery), TUI stale-generation no-op, treemap interior cut bounds (`1 <= cut < span`), and category byte conservation (`discrepancy + residual == other_bytes`) at the Rattle MIR/contract level, then emits the self-signed `arm64-macos` `MH_DYLIB` directly through `rattle verdict --dylib --bodies` (no `--unproved` build step).
   - *Scope note*: Rattle's native `arm64-macos` machine-code backend is tested and Stage-0-layout-checked, not covered by an ARM64 processor semantic refinement theorem; differential tests (`tests/test_rattle_differential_properties.py`) verify bit-exact runtime equivalence between the emitted `.dylib` and `legacy_core.py`.
2. **Lean 4 (`formal/lean/Proofs.lean` over `formal/lean/Generated.lean`)**:
   - Proves 16 universal `decide` theorems over all 5,120 policy cells (`256` readiness × `20` judgment), 16 journal edges, 160 journal recovery states, and 5,120 TUI reducer transitions (`432` canonical reduced rows verified across all don't-care expansions) exported directly from live production code (`scripts/export_state_tables.py`).
3. **TLA+ TLC (`formal/tla/TrashJournalRecovery.tla`, `formal/tla/TuiWorkerLifecycle.tla`)**:
   - Model-checks non-atomic multi-step crash interleavings in `TrashStore` (`WritePending -> Rename -> WriteStaged` and `RestoreLink -> RestoreUnlink -> RestoreWriteJournal`, with `CrashMidMove` and `CrashMidRestore` between every step) and concurrent background `scan`/`prepare`/`delete` worker completions racing `Escape` and restarts in `JevCleanApp` (`MaxGen = 3`).
   - Every `*_Fixed.cfg` must pass, and every negative `*_Buggy*.cfg` must fail with an invariant violation.
4. **AST & Architecture Ratchets (`bash scripts/repo-guards.sh`)**:
   - Blocks non-owner mutations of `entry["state"]` (outside `journal_state.py`) and `TuiSessionState`/`.stage` (outside `tui_state.py`), cross-layer imports, impure env-dependent domain constants, `shell=True`/`rmtree`, and `Any` count growth in `domain/`.

## Commands

```sh
# 1. Re-prove Rattle functional core and rebuild libjev_clean_rattle.dylib (when rattle_core/ changes)
sh scripts/build_rattle_core.sh

# 2. Refresh exported Lean 4 tables when an intentional domain transition/policy change is made
uv run python scripts/export_state_tables.py

# 3. Run Lean 4 + TLA+ TLC (Fixed pass + Buggy fail) + model-sync & table-drift checks
uv run python scripts/run_formal_checks.py

# 4. Full local verification gate (Ruff, mypy, formal checks, pytest + coverage, repo-guards)
uv run sh scripts/verify.sh
```

## Interpreting Failures

- **`export_state_tables.py --check` fails**: Live Python/Rattle domain behavior changed without regenerating `formal/lean/Generated.lean`, or `rattle_core` and `legacy_core` diverged. Fix the divergence first; regenerate `Generated.lean` only if the domain change was intended, then re-verify `Proofs.lean`.
- **`Proofs.lean` fails**: A universal safety invariant (e.g., `!scan_complete -> !selectable`, `never_overwrites_source`, `stale_generations_are_noops`, or busy-exit/quiescent `Escape -> Menu`) was broken by the table change. Treat this as a real bug unless the product invariant itself is being explicitly redesigned with human approval.
- **TLC `*_Fixed.cfg` fails or `*_Buggy*.cfg` unexpectedly passes**: Do not weaken an invariant or collapse non-atomic code steps into one TLA+ action to make TLC pass.
