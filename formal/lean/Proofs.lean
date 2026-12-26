/-
  Machine-checked Lean 4 `decide` theorems over production-exported finite decision
  matrices and state transition tables (`formal/lean/Generated.lean`).

  Verify directly with:
    `uv run python scripts/run_formal_checks.py`
-/
import formal.lean.Generated

set_option maxRecDepth 4096

namespace JevClean.Proofs

open JevClean.Generated

-- 1. Policy & Execution-Readiness Matrix Theorems (256 readiness × 20 judgment = 5,120 cells)

theorem policy_readiness_table_exhaustive : policyReadinessTable.length = 256 := by
  decide

theorem policy_judgment_table_exhaustive : policyJudgmentTable.length = 40 := by
  decide

def readinessIssueConsistent (r : PolicyReadinessRow) : Bool :=
  (r.issueCode <= 5)
  && (r.eligible == (r.issueCode == 0))
  && (if !r.eligible then !r.anySelectablePossible else r.anySelectablePossible)

theorem policy_issue_partition_exact :
    policyReadinessTable.all readinessIssueConsistent = true := by
  decide

def readinessSafetyDominance (r : PolicyReadinessRow) : Bool :=
  let blocked :=
    r.symlink
    || (!r.regular && !r.isDir)
    || (!r.scanComplete)
    || r.existingIssue
    || (r.isTrash && r.storeOverlap)
    || (r.isTrash && r.mixedArchive)
  if blocked then (!r.eligible) && (!r.anySelectablePossible) && (r.issueCode != 0) else r.eligible

theorem policy_safety_dominance_exact :
    policyReadinessTable.all readinessSafetyDominance = true := by
  decide

def judgmentSelectableExact (r : PolicyJudgmentRow) : Bool :=
  let expectedRec := (r.decisionKind == 1) && r.probPos && r.probArgmax
  (r.recommended == expectedRec) && (r.selectable == (r.eligible && expectedRec))

theorem policy_selectable_iff_ready_and_remove :
    policyJudgmentTable.all judgmentSelectableExact = true := by
  decide

-- 2. Trash Journal State Machine & Crash-Recovery Theorems

theorem journal_transition_table_exhaustive : journalTransitionTable.length = 16 := by
  decide

theorem journal_recovery_table_exhaustive : journalRecoveryTable.length = 160 := by
  decide

def isCompleteDisjointPartition (partA partB whole : List Nat) : Bool :=
  whole.all (fun s => xor (partA.contains s) (partB.contains s))
  && partA.all (fun s => whole.contains s)
  && partB.all (fun s => whole.contains s)

theorem journal_partition_complete_and_disjoint :
    isCompleteDisjointPartition journalActiveStates journalTerminalStates journalAllStates = true := by
  decide

def journalEdgeSound (e : JournalEdgeRow) : Bool :=
  let terminalHasNoOutgoing :=
    if journalTerminalStates.contains e.fromState then !e.allowed else true
  let strictForward :=
    if e.allowed then decide (e.fromState < e.toState) && journalAllStates.contains e.toState else true
  terminalHasNoOutgoing && strictForward

theorem journal_terminal_final_and_acyclic :
    journalTransitionTable.all journalEdgeSound = true := by
  decide

def journalTransitionAllowed (sFrom sTo : Nat) : Bool :=
  journalTransitionTable.any (fun e => (e.fromState == sFrom) && (e.toState == sTo) && e.allowed)

def journalRecoverySound (r : JournalRecoveryRow) : Bool :=
  (r.action <= 8)
  && (if journalTerminalStates.contains r.state then r.action == 0 else true)
  && (if r.state > 3 then r.action == 6 else true)
  && (if r.action == 1 then
        (!r.sourceExists) && r.trashExists && r.trashMatchesFp && journalTransitionAllowed r.state 2
      else true)
  && (if r.action == 2 then
        (r.state == 0) && r.sourceExists && r.sourceMatchesFp && (!r.trashExists)
        && journalTransitionAllowed r.state 3
      else true)
  && (if r.action == 7 then
        (r.state == 1) && r.sourceExists && r.sourceMatchesFp && (!r.trashExists)
        && journalTransitionAllowed r.state 2
      else true)
  && (if r.action == 8 then
        (r.state <= 1) && r.sourceExists && r.trashExists && r.sameHardlinkInode
        && journalTransitionAllowed r.state 2
      else true)
  && (if (r.state <= 1) && r.sourceExists && r.trashExists && (!r.sameHardlinkInode) then
        r.action == 3
      else true)
  && (if (r.state <= 1) && r.sourceExists && (!r.trashExists) && (!r.sourceMatchesFp) then
        r.action == 3
      else true)

theorem journal_recovery_never_overwrites_and_respects_transitions :
    journalRecoveryTable.all journalRecoverySound = true := by
  decide

-- 3. TUI Pure Reducer, Stale-Generation Isolation & "No User Stuck" Theorems

theorem tui_transition_table_exhaustive : tuiTransitionTable.length = 432 := by
  decide

theorem tui_busy_quiescent_partition :
    isCompleteDisjointPartition tuiBusyStages tuiQuiescentStages tuiAllStages = true := by
  decide

theorem tui_deleting_is_sole_non_quittable_stage :
    tuiCanQuitTable.all (fun p => p.2 == (p.1 != 5)) = true := by
  decide

def isWorkerCompletionEvent (ev : Nat) : Bool :=
  (ev == 1) || (ev == 2) || (ev == 4) || (ev == 6) || (ev == 7)

def tuiStaleGenerationIgnored (r : TuiTransitionRow) : Bool :=
  if isWorkerCompletionEvent r.event && (!r.genMatches) then
    (r.nextStage == r.stage) && (r.effect == 0) && (r.genDelta == 0)
  else
    true

theorem tui_stale_generations_are_noops :
    tuiTransitionTable.all tuiStaleGenerationIgnored = true := by
  decide

def tuiStepInvariants (r : TuiTransitionRow) : Bool :=
  tuiAllStages.contains r.nextStage
  && (r.genDelta <= 1)
  && (if (r.stage == 5) && (r.event == 8) then (r.nextStage == 5) && (r.effect == 0) else true)
  && (if tuiQuiescentStages.contains r.stage && (r.event == 8) then
        (r.nextStage == 0) && (r.effect == 3)
      else true)
  && (if ((r.stage == 1) || (r.stage == 4)) && (r.event == 8) then
        (r.nextStage == r.stage) && (r.effect == 2)
      else true)

theorem tui_totality_monotonicity_and_no_user_stuck :
    tuiTransitionTable.all tuiStepInvariants = true := by
  decide

def quiescentCanEscapeToMenu (s : Nat) : Bool :=
  tuiQuiescentStages.contains s
  && tuiTransitionTable.any (fun r => (r.stage == s) && (r.event == 8) && (r.nextStage == 0))

def busyCompletionExitsToMenuReachableQuiescent : Bool :=
  let runningExits :=
    tuiTransitionTable.all (fun r =>
      if (r.stage == 1) && r.genMatches && ((r.event == 1) || (r.event == 2)) then
        quiescentCanEscapeToMenu r.nextStage
      else true)
  let preparingExits :=
    tuiTransitionTable.all (fun r =>
      if (r.stage == 4) && r.genMatches && (r.event == 4) then
        quiescentCanEscapeToMenu r.nextStage
      else true)
  let deletingExits :=
    tuiTransitionTable.all (fun r =>
      if (r.stage == 5) && r.genMatches && ((r.event == 6) || (r.event == 7)) then
        quiescentCanEscapeToMenu r.nextStage
      else true)
  runningExits && preparingExits && deletingExits

theorem tui_every_busy_stage_exits_to_menu_reachable_quiescent :
    busyCompletionExitsToMenuReachableQuiescent = true := by
  decide

end JevClean.Proofs
