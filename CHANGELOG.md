# Changelog

## 0.6.0 — v10 observations, v4 learned adapter, expanded owner tools, and Clean TUI views

- **v10 observation contract (`evidence.py`, `model.py`).** Adds structural PEP 405 `pyvenv.cfg` detection (walking enclosing directories below `HOME` to mirror `CACHEDIR.TAG` inheritance so `.venv` and subdirectories like `.venv/lib` are identified as `python-virtualenv` regardless of folder name or `CACHEDIR.TAG` presence), plus exact canonical storage roles for `~/.cargo` (`cargo-home`), `~/.gradle` (`gradle-home`), and `~/.cache/huggingface` (`huggingface-cache`). Bumps `INPUT_CONTRACT` to `learned-file-purpose-structural-observations-v10` so stale v9 cache entries are never silently reused.
- **v4 learned cleanup adapter (`jev-cleanup-laya-runtime-observations-v4`).** Published at Hugging Face `ChengyiX/jev-clean-cleanup-adapter` revision `bed935513a0569b93d34b28599437d3be88b7910` (SHA-256 `2ee300dee2fa27180ea8c1e939c78dd805f41a48cd161de596f51e29b5345da6`). Unmodified six-order ensemble evaluation: **337/337** core v9 (100.0%, `0/0` FR, 100% recall on Xcode DerivedData & DeviceSupport vs v3's 0%), **212/212** frozen Stress OOD (`0/0` FR), **179/184** frozen Novel OOD (`0/0` FR), **48/48** frozen new v10 storage roles (`0/0` FR including `CACHEDIR.TAG` collisions), **7/7** idle recall and **7/7** active keep across all 7 owner tools (`1` FR on unknown-activity `pip`, mechanically refused by `owner_execution.py`), and **14/14** (`0` FR) on real temporary-filesystem scanner + policy checks. Plain-English authority diagnostic: 21/24 with 1 inherited base-Laya false removal (`offline_model`).
- **Fixed `uv 0.13+` owner detection and expanded safe owner interfaces (`owner_tools.py`).** `uv` now matches both the pre-0.13 and `0.13+` `uv cache prune --help` wording. Added verified non-force owner interfaces for `brew cleanup` and `xcrun simctl delete unavailable` (handling `simctl help delete` writing to `stderr` and checking `Simulator`/`launchd_sim`/`xcodebuild`/`simctl` for active conflicts). Protected `~/.cargo` (`$CARGO_HOME`) and `~/.gradle` (`$GRADLE_USER_HOME`) as managed stores whenever `cargo` or `gradle` is installed, without offering arbitrary global deletes.
- **Separate Clean TUI views (`ui/app.py`).** Default Clean view (`F`) remains strictly the actual-path Trash file/directory checklist (`A` selects Trash files only; proposed Trash bytes never include owner-command store upper bounds). Press `O` for an isolated Owner commands view with its own selection set (`Space`/`A`/`Enter` → fresh recheck → irreversible `ConfirmScreen` → owner execution and accurate command summary), and `V` for a strictly read-only Needs review view (`Enter`/`I` opens `InfoScreen` with storage role and model probabilities; `Space`/`A` cannot select items; `Esc` pops back to Files).

## 0.5.0 — Proved Rattle functional core, single-owner state machines, and crash/race hardening

- **Proved Rattle `MH_DYLIB` functional core + preserved pure-Python engine.** Policy readiness/selectability, Trash journal transitions and crash-recovery planning, TUI stage/generation reducer, treemap geometry splits, usage bars, and category discrepancy math now execute through an AnTT-proved native Apple Silicon Rattle shared library (`libjev_clean_rattle.dylib`) by default. The pure-Python v0.4.4 domain implementation remains available at any time via `jev-clean-legacy`, `--engine legacy`, or `JEV_CLEAN_ENGINE=legacy`.
- **Fixed Trash journal pre-rename and mid-restore crash stranding.** `journal_state.py` is now the sole authoritative owner of journal entry transitions (`pending | staged | restored | aborted_unmoved`). Crashing after writing `"pending"` and before moving a source file reconciles cleanly to `"aborted_unmoved"`; crashing mid-restore (after `os.link` duplicate hardlink or post-unlink before journal write) completes cleanly to `"restored"`; malformed sibling entries are isolated without aborting healthy restores; existing external source files are never overwritten.
- **Fixed root trace deletion pathname TOCTOU.** `jev-clean traces` now pins parent directories step-by-step via `O_NOFOLLOW | O_DIRECTORY` descriptors, re-validates metadata at the open descriptor, and unlinks via `os.unlink(name, dir_fd=parent_fd)`.
- **Hardened TUI worker generations and result summary layout.** `tui_state.py` owns immutable `TuiSessionState` transitions with monotonic `request_gen` tokens and per-generation cancellation events so late background worker callbacks can never overwrite newer UI state. The `"done"` and `"error"` screens uncap `#summary` height so `Undo: jev-clean restore <batch_id>` is never clipped when multiple items are skipped; pressing `Esc` on `DepthScreen` preserves an active `Status` report; pressing `Enter` in `#search` returns focus to the active list/table.
- **Formal verification & faster hermetic tests.** Added 16 Lean 4 `decide` theorems over production-exported decision/transition tables (`formal/lean/`), 2 step-granularity TLA+ TLC crash and worker-race specifications with negative bug-reproducing configs (`formal/tla/`), differential and 6,000-step TUI chaos tests, single-snapshot `/bin/ps` owner discovery, hardened AST state-owner/layer guards (`scripts/repo-guards.sh`), and hermetic test isolation cutting full suite runtime >3x (448 tests, 85.41% coverage).

## 0.4.4 — sudo runs the cleanup

- **`sudo jev-clean` works after the password.** Clean, Status, apply, restore, and the model use the account that typed the password. They do not look at `/var/root`, and a bare root shell is refused.
- **Trash and state stay yours.** Files created during that sudo session are given back to your user, so the next run without sudo can open them.
- **Owner commands stay yours.** npm, uv, pip, pnpm, and Go run as your user, not as root.
- **Traces ask once.** `jev-clean traces` asks for the password through sudo, then deletes only the same aged diagnostic files as before.

## 0.4.3 — Root traces, one archive, and owner commands

- **System traces.** `jev-clean traces --confirm TRACES` deletes diagnostic files older than 7 days. It is the only command that may run as root. It unlinks regular files under `/private/var/db/diagnostics`, `/private/var/db/DiagnosticPipeline`, and `/private/var/log`. It refuses new files, other suffixes, symlinks, and every other path. The model and Trash still refuse to run as root.
- **One archive.** A folder that contains an archive and anything else is no longer one deletion. Each archive file is its own candidate. The folder itself cannot be moved to Trash.
- **Owner commands.** When the model chooses remove for an idle npm, uv, pip, pnpm, or Go store, that owner command stays in the plan. Apply runs the tool's own command after `--confirm CLEAN`. It does not move the store to Trash.

## 0.4.2 — One vanished item never stops a cleanup

- **Fixed: a confirmed cleanup could clean nothing.** On a real run, 154 resources (about 18 GB) were confirmed, one `.ruff_cache` was deleted by its own tool after the scan, and the whole cleanup reported "0 items cleaned. 1 skipped." Every item is now checked on its own just before it moves. An item that was deleted or moved since the scan is skipped as "Already gone", a changed item is skipped with its reason, and a new model answer other than remove skips only that item. All other items still pass every identity, manifest, activity and model check and move to the Trash. Invalid model output still stops the whole operation.
- **The result screen says what happened to every item:** how many were cleaned, how many bytes moved to the Trash, each skipped path with its reason, and the `jev-clean restore` command. Before, reasons went only to a hidden log.
- **The confirmation counts only items that are still ready.** Items that changed or vanished while the selection was prepared are left out of the question and named in the log; if none are left, nothing is asked.
- **Fixed: uv's stores were offered for the Trash.** uv 0.13 reworded its `cache prune` help text, so uv went undetected and `~/.cache/uv` plus uv's installed tools were proposed. Store protection now depends only on the owner tool reporting its store, never on its help wording; the wording only decides whether the owner's own prune command is offered. uv's tool directory (`uv tool dir`) and managed Pythons (`uv python dir`) are protected stores too.
- **Fixed: `jev-clean apply` refused whole-disk plans** larger than 16 MB as "Invalid report/journal file". The limit is now 256 MB.

## 0.4.1 — Model memory stays flat

- **Fixed runaway memory during scans.** MLX keeps freed GPU buffers in a cache whose default limit is about the size of RAM (65.3 GB on a 64 GB Mac). Real resources give the model inputs of many different lengths, so cached buffers were rarely reused and the cache grew by about 1.3 GB per model judgment. A scan of `~/Library/Caches` alone passed 6 GB within seconds; a whole-disk scan could fill RAM and swap until macOS jetsam killed system processes. jev-clean now loads the model with no buffer cache.
- Measured after the fix: `~/Library` (2,235 resources, 404 fresh judgments) peaked at 2.28 GB for the whole process tree with no swap growth; `~/Library/Caches` (114 fresh judgments) took 14.7 s against 14.1–21.2 s with a 1 GB cache, so inference is not measurably slower.
- **Scans give way to the system.** New measurements pause at macOS "warn" memory pressure and the scan stops like a cancel at "critical", keeping what it measured. `du` runs with throttled disk I/O, so paging and foreground apps keep the disk.
- **Stopping always stops.** A stuck native reader can no longer raise or block a scan: readers are stopped and drained without re-reading pipes, and `sudo` is never sent SIGKILL (that would orphan its root reader). SIGTERM now unwinds like Ctrl-C, so no `du` outlives jev-clean.
- **One run at a time.** A per-user lock refuses a second concurrent TUI, scan, apply or model check instead of letting two runs double memory and fight over state.
- **Esc works during long steps.** Plan export and selection preparation run off the interface thread and stop on Esc; a stopped or failed drill-in keeps the parent map.
- **Faster selection.** One manifest walk per apply instead of two, cancellable per directory; hard-link bookkeeping no longer grows with tree size; overlap checks and the recommended selection are no longer quadratic (20,000 proposals: over 300 s before, under 1 s now).
- **Owner-managed stores are never trashed.** A path equal to, inside or containing a store that an owner tool manages (uv, pnpm, npm, pip, Go) is shown with its owner-native operation only.
- **Model agreement is visible.** Clean shows how many of the six answer orders agree with each choice, and the confirmation names the least agreement among the selected paths.
- **Nested declared caches are found.** A `CACHEDIR.TAG` cache inside an opaque project tree (a `target/` or `.pytest_cache`) now becomes its own resource with its own model judgment; before, it was hidden inside its parent.
- **Reports record memory per stage** (after model load, scan, preparation and export).
- **Model input v9.** The model now sees verified storage roles at exact canonical roots (Xcode DerivedData, DeviceSupport and Archives, Simulator devices, Finder device backups, Downloads, Mail, Messages, iCloud Drive, SSH/GnuPG keys), `.git`-style dotfile tokens, a canonical extension order (the input no longer depends on directory order) and wider format groups (documents, archives, mail). Scan and selection refresh build identical input. Cached v8 decisions are not reused.
- **Adapter stays v3.** A v9 retraining from v3 was rejected: every trained checkpoint made 2–7 false removals on the development set. Under the v9 input, v3 makes **zero false removals** on the 38 frozen controls (38/38), 89 new role controls (69/89) and the 210-case final set (190/210). All its errors are conservative (keep or remove answered as review), so the new role facts do not yet raise proposals; they wait for a future adapter.

## 0.4.0 — Status treemap, actual-path Clean and the learned cleanup adapter

First public release of the 0.4.0 line; the dev entries below record how it was built.

- **Interactive Status treemap.** Apple's storage category labels as nested proportional maps with mouse/keyboard drilldown. Recorded native totals stay separate from estimated path allocations. A selects known approved actual Trash paths; D reviews them with the existing manifests and No-default consent.
- **Resource-first Clean.** One model judgment per measured resource with native parallel measurement; Clean lists actual file/directory paths only. Owner-tool cache operations are technical advisories and never inflate proposed file bytes.
- **Learned cleanup adapter v3** (`jev-cleanup-laya-runtime-observations-v3`). Published at [ChengyiX/jev-clean-cleanup-adapter](https://huggingface.co/ChengyiX/jev-clean-cleanup-adapter) and pinned by revision and SHA-256. jev-clean downloads it automatically into a private 0600 file, verifies the checksum, then atomically installs it; a tampered installed adapter is refused, and a failed download stops the operation with no fallback. `install.py --adapter` is removed.
- **Plan export survives live caches.** A resource that changes after the scan becomes unselectable with a rescan issue instead of discarding the whole report and plan. Selection, confirmation and apply still fail closed.
- **Model evidence.** Frozen 38-observation native control 34 → 38/38 and authored 120-case regression 114 → 120/120, both with zero false removals; six-order final diagnostic 718/720 with **one false removal**. These are authored controls, not a deletion-safety guarantee — review every proposal.
- **Upgrading.** `jev-clean update --apply` installs 0.4.0 and provisions the adapter during its model-readiness check. The first install or operation downloads about 1.15 GB (base checkpoint and adapter).
- Verification is local (`scripts/verify.sh`); the hosted GitHub Actions workflow is removed.

## 0.4.0.dev5 — Interactive Status treemap (local preview)

### Post-training update — v3 learned adapter

- Locally post-trained the existing Laya encoder-tail/head on observation-shaped counterfactuals from the unchanged v8 production formatter. No scanner, evidence, prompt, ensemble, selection or execution implementation changed; only the learned adapter ID/SHA pins changed.
- Accepted adapter `jev-cleanup-laya-runtime-observations-v3`, SHA256 `5b65d16deeb20ac8c9e6ab43cb3c9fe4478896df8e2326e5744559797546bd33`. The starting adapter is retained and was selectable during development.
- Frozen 38-observation native control: starting34/38, candidate38/38, both zero false removals. Authored120-case native regression: starting114/120, candidate120/120, zero false removals. Six-order final diagnostic718/720 with one false removal; raw error retained.
- Same949 live resource frames: starting0 selectable, candidate32/disjoint declared-cache paths/38.435GB allocated. Full startup94 paths/6.254GB allocated with44 explicit measurement gaps; independent declaration inventory174 roots,0new in the last round. These are model/coverage comparisons, not exclusive reclaim or deletion-safety guarantees.
- **319 tests/82.56% coverage**, Ruff/format/mypy/guards, clean wheel/sdist, native readiness, installed source parity and ``doctor --verify-model`` passed. No files moved/pruned, no remote CI or public release. Methods/sources: [POSTTRAINING-PARITY.md](docs/POSTTRAINING-PARITY.md).

- Apple screenshot's exact ten category labels, nested proportional maps, mouse/keyboard drilldown and one-level back navigation; keyboard list keeps unknown/tiny items reachable.
- Retain actual-path Laya recommendations in Status. Green recommendations, amber selected paths; A selects known approved Trash paths only, Space toggles, D reviews with unchanged manifests and No-default final consent.
- Separate recorded native category totals from estimated path allocations. No invented per-file Apple membership, stale-parent double counting or all-System-Data fallback; typed hierarchy shared with JSON.
- Keep the dev4 actual-path Clean workflow. The post-training update above changes only learned-model provenance; no user cleanup or public release is implied. Research/license/limitations in docs/STATUS-TREEMAP.md.

## 0.4.0.dev4 — Restore actual-file cleanup findings

- Correct command-only regression: Clean lists actual file/directory paths only. Owner actions remain technical advisories and store totals cannot inflate proposed file bytes.
- Restore verified canonical macOS cache/log namespace purpose and descriptive structural facts as learned-model evidence, not disposal permission. Explore nonempty sandbox cache subtrees without dropping opaque account-state siblings.
- Retrain native Laya encoder/head on exact file-resource records; fix evaluation deduplication that had removed sensitive controls from heldouts. Failed runs retained, no perfect-safety claim.
- Candidate read-only benchmark181resources50actualpaths914.9MBallocation31.473s, no personal proposals. Independent60/84control grids0unsupported removes. No files cleaned, no public release assumed.

## 0.4.0.dev3 — Locally trained Laya encoder/head preview

- Actually adapt four native Laya encoder layers and decision head/scorer; pin learned FP16 artifact by checksum. No silent base-model fallback. Batched option-permutation ensemble reduces label-order bias.
- Replace arbitrary path-label cleanup inputs with bounded typed structural/activity facts. Renaming or injected names cannot change classifier state. Unknown facts remain unknown.
- Remove cache-tag disposal admission: tags are observations only, model decides keep/review/remove. Human selection, exact identities/manifests and technical execution checks remain.
- Assess verified installed owner cache operations first (uv/pnpm prune, npm verification, pip purge, Go build-cache cleanup); native pruning is distinct from reversible Trash. Explicit irreversible dialog or CLI CLEAN confirmation, fresh tool/path/activity/model checks, no force flags/arbitrary commands.
- Measured candidate: fresh label-free authored24set22/24correct,0false removals,6/8cleanup positives. Live6roots161resources15.390s,0personal proposals,two native owner opportunities(~3.06GBallocation upper bound). No cleanup/safety guarantee or public release.
- Deep sources, failed runs and limitations are preserved in DEEPER-LAYA-RESEARCH.md; diagnostics never hide raw classifier errors.

## 0.4.0.dev2 — Repair unsupported personal-folder removal proposals

- Require independently observed valid CACHEDIR.TAG cache declarations in addition to model approval; raw remove alone no longer authorizes personal/mixed/unknown data. No folder-name blacklist.
- Revalidate live marker/header/scope at preparation, apply and staging; reject forged/missing/changed plans and declarations. Preserve raw model mistakes in JSON.
- Keep resource speed, simple checkboxes and existing undo. Current cleanup coverage is narrower: untagged app caches/logs/downloads need future verified owner contracts.
- Real synthetic evaluation: 10/20 raw unsupported removes, 0/20 selectable; 4/4 declared cache controls selectable. Live six-root/163-resource read-only check 18.494s, no personal proposals selectable, 12 cache proposals / 7.746 GB allocated. No cleanup or safety-guarantee claim.

## 0.4.0.dev1 — Checkbox-only Clean results

- Show only selectable cleanup items with `[ ]` / `[x]`; remove `?` and `!` rows.
- Remove investigation/unavailable counts, scan-gap banners and inference counters from the Clean results summary.
- Keep model decisions, coverage and errors in the JSON report. No change to model judgments, eligibility, confirmation or execution checks.

## 0.4.0.dev0 — Local resource-first preview

- Replace default per-file neural scanning with disjoint resource discovery, four native measurement workers and mandatory model judgments per resource. No child-file AI coverage claim.
- Show largest-first findings, proposed versus selected bytes, resource counters and explicit incomplete measurements.
- Preserve enclosing resource context for deep paths; use a new exact-input cache namespace.
- Seal selected directory membership before final human confirmation/export; stage whole resources to journaled Trash, revalidate membership and use atomic no-overwrite directory undo.
- Keep both modes, no root deletion or permanent cleanup. Native reads have per-resource deadlines; selected resources may cost extra metadata work. Laya accuracy remains unvalidated.
- Benchmarks: eight explicit roots/175 resources in 20.391s; warm startup scope/2,020 resources in 90.092s with 36 measurement gaps. Not a cold/full-access or reclaimed-space claim.

## 0.3.0 — 2026-09-30

**Breaking change: the model alone decides keep/review/remove.** The previous
four-root, extension-list and fixed-retention mutation policy is removed. This is
the accepted consequence of [ADR 0005](docs/adr/0005-model-owned-judgment.md).

- Delete directory allowlists, protected extension/component lists and 14/30-day
  retention gates. Code no longer classifies a path, extension, age, open handle
  or hard-link count as trash or as worth keeping.
- `recommended` now records exactly what the model decided; `eligible` records
  only whether the executor can stage that exact target. A mechanical refusal no
  longer rewrites a remove answer into a keep.
- Enrich model evidence with bounded local directory labels, file extension,
  measured filesystem facts and installed application identifier/version read
  from bounded `Info.plist` metadata. Reference, regenerability and obsolescence
  stay explicitly `unknown` until actually measured. No resource contents or
  basenames enter inference.
- Refresh metadata, activity and manifest observations before mandatory
  re-inference when a plan is applied; refuse a changed target identity and
  refuse a changed activity observation at the rename boundary.
- Key the decision cache by the full input, question, label mapping, input
  contract and pinned runtime so legacy coarse-input decisions cannot be reused.
  Reject model inputs that exceed the real token budget instead of silently
  truncating evidence.
- Use neutral A/B/C choice labels and translate them to dispositions, after
  measuring that descriptive labels biased the checkpoint toward one answer.
- Show `?` for model review and `!` for removal proposals the executor cannot
  stage, next to selectable removals. Same two modes, same minimal UI.
- Known model failures retained and published: 24 synthetic scenarios
  answered 16/24 with structured application-style input, including two
  incorrect-remove answers (unique private key, required offline model weights).
  The owner reviewed and accepted this risk. Human review of every file is the
  load-bearing safeguard; no rule hides the errors.
- No hosted model, no metadata upload, no official Jev API call and no
  credentials. Installed weights and runtime remain pinned as before.

## 0.2.0 — 2026-09-28

- Default Clean and Status to whole accessible startup-container filesystem scope, not a cache-root sample. Remove default directory/file/total-duration caps.
- Assess every observed regular file with the model before safety vetoes, including protected and zero-byte files.
- Stream metadata with no-follow directory descriptors; support fixed native elevated find/stat reads; handle APFS snapshot/firmlink aliases and explicit mount/permission gaps.
- Add private exact-input decision caching and restart checkpoints. Show observed/assessed/fresh/reused/approved separately; no pretending cached assignments are new inference.
- Report observed allocated-byte shares and complete-versus-finished coverage separately. First full passes can take a long time.
- Keep existing user confirmation, limited mutation scope, identity/open-handle checks, Trash recovery and automatic model-ready installation.
- Verification distinguishes a complete 7,008,034-file traversal-only check from an interrupted 746,119-file real-model pass; no full neural-pass completion claim.

## 0.1.3 — 2026-09-28

- Fix real discovery failures: model-prioritized concrete locations replace vague-root skip-all; file inference is no longer exhausted classifying every immediate directory entry.
- Preserve timed-out native output, independently measure slow HOME children, consume elevated root measurements, retain partial sizes and expose usable children under incomplete ancestors.
- Replace misleading “Nothing to clean” with observed/assessed/approved/protected or unavailable/incomplete outcomes.
- Label native System Data totals with source/time; S shows exact bytes and provenance. No hardcoded live total.
- Add left/right focus to sudo and deletion Yes/No questions.
- Keep the accepted minimal UI, mandatory model, per-file safety vetoes and human confirmation. No actual cleanup occurred during verification.

## 0.1.2 — 2026-09-28

- Replace the dashboard with a plain two-choice terminal menu.
- Clean: sudo Yes/No → agent logs → file selection → deletion Yes/No. Both questions default to No; existing model/identity/Trash safeguards remain.
- Status: agent logs → locations with usage bars and percentages. Percentages use complete measured rows at one level, never nested parent/child sums; unknowns remain `?`.
- Remove permanent banners, captions, footer, progress panels, debug tables and B toggle. Details/utilities stay on demand.
- Fix literal checkbox rendering and keep percentage columns visible at small terminal widths.
- Refresh actual real-model TUI demo assets. Automatic model-ready installation remains included.

## 0.1.1 — 2026-09-27

- Make **Clean mysterious macOS System Data** the primary Clean workflow and product headline, not a Status-only feature.
- Persistent System Data context in Clean, in-mode investigation/review toggle (`B`), and shared `system_data` JSON evidence for agents.
- Turnkey installer provisions the app, pinned model, checksum validation and real inference before reporting ready; no separate setup command.
- Advanced direct installs automatically provision a missing checkpoint on first operation. Confirmed updates verify the new installation's model.
- Remove the obsolete manual `model setup` command. Integrity/network/inference errors stop readiness without fallback.
- Add installation cold-cache/failure, checksum and Clean-context tests; refresh real-inference TUI demo assets.

## 0.1.0 — 2026-09-27

Initial alpha release, Nexora family.

- Two model-driven modes: Clean and Status.
- Mandatory pinned local Laya-MLX for directory exploration, storage classification and cleanup disposition; no model-free fallback.
- Real decision traces, distributions and inference timing in a keyboard-first Textual TUI.
- Native sudo read-only grounding; timestamp-grouped macOS Storage residual accounting with explicit attribution/coverage limits.
- Explicit all/partial approved-file selection, confirmation, model re-assessment, filesystem vetoes, private journaled Trash staging and no-overwrite restore.
- Shared JSON API and agent skill; private expiring review plans.
- Release checks and explicit confirmed updates; bash/zsh/fish completion, help, doctor and history.
- Synthetic-metadata demo with real model inference; published small diagnostic evaluation including errors and limitations.

Alpha limitations: Apple Silicon only for the model; no promise of complete disk exploration, exact per-file Apple Storage category membership, or safe model judgment. Root cleanup, app uninstall, VM/model/database deletion and automatic Trash emptying are intentionally unsupported.
