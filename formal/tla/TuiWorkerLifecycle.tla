------------------------ MODULE TuiWorkerLifecycle ------------------------
(*
 * Models: src/jev_clean/domain/tui_state.py, src/jev_clean/ui/app.py
 *
 * Models concurrent @work(thread=True) background scan, prepare, and delete workers
 * racing user Escape cancellations, mode restarts, and quit attempts.
 *)
EXTENDS Naturals

CONSTANTS MaxGen, EnforceGenerationGuard

VARIABLES
    stage,            \* "menu" | "running" | "review" | "preparing" | "deleting" | "done" | "error"
    busy,             \* UI busy indicator
    activeGen,        \* monotonic session request_gen (0..MaxGen)
    currentScanGen,   \* generation of the latest started scan
    displayedGen,     \* generation of currently installed AuditReport (0 = none)
    inFlightScans,    \* subset of 1..MaxGen currently running scan_worker threads
    inFlightPrepares, \* subset of 1..MaxGen currently running prepare_worker/export_worker threads
    inFlightDeletes,  \* subset of 1..MaxGen currently running move_worker threads
    genCancelled,     \* function [1..MaxGen -> BOOLEAN]: per-generation cancel event
    sharedCancel,     \* single mutable cancel_event (models v0.4.4 shared Event overwrite bug)
    quitted           \* BOOLEAN: whether app exited

vars == <<
    stage,
    busy,
    activeGen,
    currentScanGen,
    displayedGen,
    inFlightScans,
    inFlightPrepares,
    inFlightDeletes,
    genCancelled,
    sharedCancel,
    quitted
>>

Gens == 1..MaxGen

Init ==
    /\ stage = "menu"
    /\ busy = FALSE
    /\ activeGen = 0
    /\ currentScanGen = 0
    /\ displayedGen = 0
    /\ inFlightScans = {}
    /\ inFlightPrepares = {}
    /\ inFlightDeletes = {}
    /\ genCancelled = [g \in Gens |-> FALSE]
    /\ sharedCancel = FALSE
    /\ quitted = FALSE

DerivedBusy(s) == s \in {"running", "preparing", "deleting"}

\* User starts a scan when idle: increments activeGen and spawns scan worker `g`.
StartScan ==
    /\ ~quitted
    /\ ~busy
    /\ activeGen < MaxGen
    /\ LET g == activeGen + 1 IN
       /\ stage' = "running"
       /\ busy' = TRUE
       /\ activeGen' = g
       /\ currentScanGen' = g
       /\ displayedGen' = 0
       /\ inFlightScans' = inFlightScans \cup {g}
       /\ genCancelled' = [genCancelled EXCEPT ![g] = FALSE]
       /\ sharedCancel' = FALSE \* v0.4.4 overwrote self.cancel_event = threading.Event()!
       /\ UNCHANGED <<inFlightPrepares, inFlightDeletes, quitted>>

\* User starts selection preparation / JSON export from review: increments activeGen and enters "preparing".
StartPrepare ==
    /\ ~quitted
    /\ stage = "review"
    /\ ~busy
    /\ activeGen < MaxGen
    /\ LET g == activeGen + 1 IN
       /\ stage' = "preparing"
       /\ busy' = TRUE
       /\ activeGen' = g
       /\ inFlightPrepares' = inFlightPrepares \cup {g}
       /\ genCancelled' = [genCancelled EXCEPT ![g] = FALSE]
       /\ sharedCancel' = FALSE
       /\ UNCHANGED <<currentScanGen, displayedGen, inFlightScans, inFlightDeletes, quitted>>

\* Background prepare/export worker `g` completes (`PREPARE_DONE`), returning to review when current.
WorkerPrepareDone(g) ==
    /\ ~quitted
    /\ g \in inFlightPrepares
    /\ inFlightPrepares' = inFlightPrepares \ {g}
    /\ IF EnforceGenerationGuard
       THEN IF stage = "preparing" /\ g = activeGen
            THEN /\ stage' = "review"
                 /\ busy' = DerivedBusy("review")
            ELSE UNCHANGED <<stage, busy>>
       ELSE /\ stage' = "review"
            /\ busy' = FALSE
    /\ UNCHANGED <<activeGen, currentScanGen, displayedGen, inFlightScans, inFlightDeletes, genCancelled, sharedCancel, quitted>>

\* User presses Esc while running/preparing.
EscapeCancel ==
    /\ ~quitted
    /\ stage \in {"running", "preparing"}
    /\ activeGen \in Gens
    /\ genCancelled' = [genCancelled EXCEPT ![activeGen] = TRUE]
    /\ sharedCancel' = TRUE
    /\ IF ~EnforceGenerationGuard
       THEN \* In v0.4.4, once user cancelled or returned to menu and started a new scan,
            \* an earlier worker remained in `inFlightScans` while UI moved on!
            /\ stage' = IF stage = "preparing" THEN "review" ELSE "menu"
            /\ busy' = FALSE
            /\ displayedGen' = IF stage = "preparing" THEN displayedGen ELSE 0
            /\ UNCHANGED <<activeGen, currentScanGen, inFlightScans, inFlightPrepares, inFlightDeletes, quitted>>
       ELSE UNCHANGED <<stage, busy, activeGen, currentScanGen, displayedGen, inFlightScans, inFlightPrepares, inFlightDeletes, quitted>>

\* Background scan worker `g` delivers its call_from_thread(_on_scan_ok) callback.
WorkerScanComplete(g) ==
    /\ ~quitted
    /\ g \in inFlightScans
    /\ inFlightScans' = inFlightScans \ {g}
    /\ IF EnforceGenerationGuard
       THEN IF stage = "running" /\ g = activeGen
            THEN IF genCancelled[g]
                 THEN /\ stage' = "menu"
                      /\ busy' = DerivedBusy("menu")
                      /\ displayedGen' = 0
                 ELSE /\ stage' = "review"
                      /\ busy' = DerivedBusy("review")
                      /\ displayedGen' = g
            ELSE UNCHANGED <<stage, busy, displayedGen>>
       ELSE \* Buggy v0.4.4 accept_report: checked shared self.cancel_event (which was reset to FALSE
            \* by StartScan/StartPrepare of next gen!) and had no `g = activeGen` guard!
            IF sharedCancel
            THEN /\ stage' = "menu"
                 /\ busy' = FALSE
                 /\ displayedGen' = 0
            ELSE /\ stage' = "review"
                 /\ busy' = FALSE
                 /\ displayedGen' = g
    /\ UNCHANGED <<activeGen, currentScanGen, inFlightPrepares, inFlightDeletes, genCancelled, sharedCancel, quitted>>

\* Background scan worker `g` fails and delivers _on_scan_failed.
WorkerScanFail(g) ==
    /\ ~quitted
    /\ g \in inFlightScans
    /\ inFlightScans' = inFlightScans \ {g}
    /\ IF EnforceGenerationGuard
       THEN IF stage = "running" /\ g = activeGen
            THEN /\ stage' = "error"
                 /\ busy' = DerivedBusy("error")
                 /\ displayedGen' = 0
            ELSE UNCHANGED <<stage, busy, displayedGen>>
       ELSE /\ stage' = "error"
            /\ busy' = FALSE
            /\ displayedGen' = 0
    /\ UNCHANGED <<activeGen, currentScanGen, inFlightPrepares, inFlightDeletes, genCancelled, sharedCancel, quitted>>

\* User confirms deletion from review.
StartDelete ==
    /\ ~quitted
    /\ stage = "review"
    /\ ~busy
    /\ activeGen < MaxGen
    /\ LET g == activeGen + 1 IN
       /\ stage' = "deleting"
       /\ busy' = TRUE
       /\ activeGen' = g
       /\ inFlightDeletes' = inFlightDeletes \cup {g}
       /\ UNCHANGED <<currentScanGen, displayedGen, inFlightScans, inFlightPrepares, genCancelled, sharedCancel, quitted>>

\* Deletion worker `g` completes.
FinishDelete(g) ==
    /\ ~quitted
    /\ stage = "deleting"
    /\ g \in inFlightDeletes
    /\ (~EnforceGenerationGuard \/ g = activeGen)
    /\ inFlightDeletes' = inFlightDeletes \ {g}
    /\ stage' = "done"
    /\ busy' = FALSE
    /\ displayedGen' = 0
    /\ UNCHANGED <<activeGen, currentScanGen, inFlightScans, inFlightPrepares, genCancelled, sharedCancel, quitted>>

\* User presses Esc from a quiescent stage (review / done / error) to return to menu.
EscapeToMenu ==
    /\ ~quitted
    /\ stage \in {"review", "done", "error"}
    /\ stage' = "menu"
    /\ busy' = FALSE
    /\ displayedGen' = 0
    /\ UNCHANGED <<activeGen, currentScanGen, inFlightScans, inFlightPrepares, inFlightDeletes, genCancelled, sharedCancel, quitted>>

\* User presses `q` (`action_quit`): blocked during atomic `deleting`.
AttemptQuit ==
    /\ ~quitted
    /\ stage # "deleting"
    /\ quitted' = TRUE
    /\ UNCHANGED <<stage, busy, activeGen, currentScanGen, displayedGen, inFlightScans, inFlightPrepares, inFlightDeletes, genCancelled, sharedCancel>>

\* Intentional terminal stuttering only after clean app exit (`quitted = TRUE`).
\* Note: TLC deadlock checking remains ENABLED, proving every non-quitted state
\* (even at `activeGen = MaxGen`) still has a live non-stuck action (`AttemptQuit` or worker completion)!
StutterExited ==
    /\ quitted
    /\ UNCHANGED vars

Next ==
    \/ StartScan
    \/ StartPrepare
    \/ \E g \in Gens : WorkerPrepareDone(g)
    \/ EscapeCancel
    \/ \E g \in Gens : WorkerScanComplete(g)
    \/ \E g \in Gens : WorkerScanFail(g)
    \/ StartDelete
    \/ \E g \in Gens : FinishDelete(g)
    \/ EscapeToMenu
    \/ AttemptQuit
    \/ StutterExited

Spec == Init /\ [][Next]_vars

\* Invariant 1 (Fails on v0.4.4 Buggy config!):
\* A stale worker from an older scan generation MUST NEVER install its report or knock a newer active scan out of "running".
NoStaleReportDisplayed ==
    /\ ((displayedGen > 0) => (displayedGen = currentScanGen))
    /\ ((stage = "running") => (displayedGen = 0))

\* Invariant 2: `busy` is never decoupled from `stage` (errors/done/review/menu are never masked by busy=TRUE).
BusyMatchesStage ==
    busy = DerivedBusy(stage)

\* Invariant 3: Quit never tears an in-flight atomic journaled deletion.
NeverQuitDuringDeleting ==
    quitted => (stage # "deleting")

=============================================================================
