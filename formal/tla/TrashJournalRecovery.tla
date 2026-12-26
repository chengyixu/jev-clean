----------------------- MODULE TrashJournalRecovery -----------------------
(*
 * Models: src/jev_clean/domain/journal_state.py, src/jev_clean/infrastructure/trash.py
 *
 * Honest step-granularity TLA+ specification of TrashStore.move() and
 * TrashStore.restore() across process crashes and external filesystem changes.
 * Every filesystem and journal mutation is modeled as a separate indivisible action:
 *   Move path:
 *     1. WritePendingJournal  (writes "pending" before rename_exclusive)
 *     2. RenameSourceToTrash  (atomic rename_exclusive: source -> Trash/token)
 *     3. WriteStagedJournal   (updates entry state "pending" -> "staged")
 *   Restore path:
 *     1. RestoreLinkToSource  (os.link Trash/token -> source; both paths now hardlink same inode)
 *     2. RestoreUnlinkTrash   (os.unlink Trash/token; only source remains)
 *     3. RestoreWriteJournal  (updates entry state -> "restored" and fsyncs journal)
 *   Process crashes (`CrashMidMove`, `CrashMidRestore`) can fire between ANY two steps,
 *   followed by re-running `TrashStore.restore()`.
 *)
EXTENDS Naturals

CONSTANT PreRenameReconcileEnabled

VARIABLES
    pc,                \* "idle" | "after_pending" | "after_rename" | "moved"
                       \* | "restore_linked" | "restore_unlinked" | "crashed" | "recovered"
    journalState,      \* "none" | "pending" | "staged" | "restored" | "aborted_unmoved"
    sourceExists,      \* TRUE iff a file currently exists at entry["source"]
    sourceOrigin,      \* "none" | "original" | "external_new"
    trashExists,       \* TRUE iff a file currently exists at Trash/<batch>/<token>
    trashIntact,       \* TRUE iff Trash/<batch>/<token> matches recorded fingerprint/manifest
    sameHardlinkInode, \* TRUE iff source and Trash/token are hardlinks to the exact recorded inode
    restoreError       \* FALSE | TRUE

vars == <<
    pc,
    journalState,
    sourceExists,
    sourceOrigin,
    trashExists,
    trashIntact,
    sameHardlinkInode,
    restoreError
>>

Init ==
    /\ pc = "idle"
    /\ journalState = "none"
    /\ sourceExists = TRUE
    /\ sourceOrigin = "original"
    /\ trashExists = FALSE
    /\ trashIntact = FALSE
    /\ sameHardlinkInode = FALSE
    /\ restoreError = FALSE

\* Step 1 of TrashStore.move(): append "pending" entry and fsync journal before rename.
WritePendingJournal ==
    /\ pc = "idle"
    /\ sourceExists = TRUE
    /\ sourceOrigin = "original"
    /\ journalState' = "pending"
    /\ pc' = "after_pending"
    /\ UNCHANGED <<sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode, restoreError>>

\* Step 2 of TrashStore.move(): atomic rename_exclusive(source, token, parent_fd, target_fd).
RenameSourceToTrash ==
    /\ pc = "after_pending"
    /\ sourceExists = TRUE
    /\ trashExists = FALSE
    /\ sourceExists' = FALSE
    /\ sourceOrigin' = "none"
    /\ trashExists' = TRUE
    /\ trashIntact' = TRUE
    /\ sameHardlinkInode' = FALSE
    /\ pc' = "after_rename"
    /\ UNCHANGED <<journalState, restoreError>>

\* Step 3 of TrashStore.move(): transition_entry(entry, STAGED) and fsync journal.
WriteStagedJournal ==
    /\ pc = "after_rename"
    /\ journalState = "pending"
    /\ journalState' = "staged"
    /\ pc' = "moved"
    /\ UNCHANGED <<sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode, restoreError>>

\* Process crash during move(): either pre-rename (after_pending) or post-rename (after_rename).
CrashMidMove ==
    /\ pc \in {"after_pending", "after_rename"}
    /\ pc' = "crashed"
    /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode, restoreError>>

\* After move or crash, when source is absent, a user/app creates a brand-new file at source.
ExternalCreateNewSource ==
    /\ pc \in {"moved", "crashed"}
    /\ sourceExists = FALSE
    /\ sourceExists' = TRUE
    /\ sourceOrigin' = "external_new"
    /\ sameHardlinkInode' = FALSE
    /\ UNCHANGED <<pc, journalState, trashExists, trashIntact, restoreError>>

\* External modification of the staged copy in ~/.Trash before restore() starts.
ExternalTamperTrash ==
    /\ pc \in {"moved", "crashed"}
    /\ trashExists = TRUE
    /\ ~sameHardlinkInode
    /\ trashIntact = TRUE
    /\ trashIntact' = FALSE
    /\ UNCHANGED <<pc, journalState, sourceExists, sourceOrigin, trashExists, sameHardlinkInode, restoreError>>

\* Restore planner + non-filesystem terminal outcomes (SKIP_TERMINAL, RECONCILE_UNMOVED,
\* COMPLETE_RESTORED, and refusal errors).
BeginRestoreOrReconcile ==
    /\ pc \in {"moved", "crashed"}
    /\ IF journalState \in {"restored", "aborted_unmoved", "none"}
       THEN /\ pc' = "recovered"
            /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode, restoreError>>
       ELSE IF sourceExists
            THEN IF /\ PreRenameReconcileEnabled
                    /\ sourceOrigin = "original"
                    /\ ~trashExists
                 THEN \* Fixed: pre-rename crash ("pending" -> "aborted_unmoved") or
                      \* mid-restore post-unlink crash ("staged" -> "restored").
                      /\ journalState' = IF journalState = "pending" THEN "aborted_unmoved" ELSE "restored"
                      /\ restoreError' = FALSE
                      /\ pc' = "recovered"
                      /\ UNCHANGED <<sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode>>
                 ELSE IF /\ PreRenameReconcileEnabled
                         /\ trashExists
                         /\ sameHardlinkInode
                      THEN \* Fixed: mid-restore hardlink crash -> resume at unlink step!
                           /\ restoreError' = FALSE
                           /\ pc' = "restore_linked"
                           /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode>>
                      ELSE \* Refuse overwrite when distinct source exists.
                           /\ restoreError' = TRUE
                           /\ pc' = "recovered"
                           /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode>>
            ELSE IF ~trashExists \/ ~trashIntact
                 THEN /\ restoreError' = TRUE
                      /\ pc' = "recovered"
                      /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode>>
                 ELSE \* Step 1 of RESTORE_FROM_TRASH: os.link(Trash/token -> source).
                      /\ sourceExists' = TRUE
                      /\ sourceOrigin' = "original"
                      /\ sameHardlinkInode' = TRUE
                      /\ restoreError' = FALSE
                      /\ pc' = "restore_linked"
                      /\ UNCHANGED <<journalState, trashExists, trashIntact>>

\* Step 2 of RESTORE_FROM_TRASH (and UNLINK_DUPLICATE_TRASH): os.unlink(Trash/token).
RestoreUnlinkTrash ==
    /\ pc = "restore_linked"
    /\ trashExists = TRUE
    /\ sameHardlinkInode = TRUE
    /\ trashExists' = FALSE
    /\ trashIntact' = FALSE
    /\ sameHardlinkInode' = FALSE
    /\ pc' = "restore_unlinked"
    /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, restoreError>>

\* Step 3 of RESTORE_FROM_TRASH: write journalState = "restored" and fsync.
RestoreWriteJournal ==
    /\ pc = "restore_unlinked"
    /\ sourceExists = TRUE
    /\ ~trashExists
    /\ journalState' = "restored"
    /\ restoreError' = FALSE
    /\ pc' = "recovered"
    /\ UNCHANGED <<sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode>>

\* Process crash mid-restore: either between link and unlink, or between unlink and journal write.
CrashMidRestore ==
    /\ pc \in {"restore_linked", "restore_unlinked"}
    /\ pc' = "crashed"
    /\ UNCHANGED <<journalState, sourceExists, sourceOrigin, trashExists, trashIntact, sameHardlinkInode, restoreError>>

StutterDone ==
    /\ pc = "recovered"
    /\ UNCHANGED vars

Next ==
    \/ WritePendingJournal
    \/ RenameSourceToTrash
    \/ WriteStagedJournal
    \/ CrashMidMove
    \/ ExternalCreateNewSource
    \/ ExternalTamperTrash
    \/ BeginRestoreOrReconcile
    \/ RestoreUnlinkTrash
    \/ RestoreWriteJournal
    \/ CrashMidRestore
    \/ StutterDone

Spec == Init /\ [][Next]_vars

\* Invariant 1: An external new file created at source is NEVER overwritten or lost.
NeverOverwritesExternalSource ==
    (sourceOrigin = "external_new") => sourceExists = TRUE

\* Invariant 2: Original user payload is never destroyed (always at source or in Trash).
OriginalDataConserved ==
    (sourceExists /\ sourceOrigin = "original") \/ trashExists

\* Invariant 3: Terminal states stay valid and only arise when consistent with filesystem truth.
TerminalStateSoundness ==
    /\ (journalState = "restored") => (sourceExists /\ sourceOrigin = "original" /\ ~trashExists)
    /\ (journalState = "aborted_unmoved") => (sourceExists /\ sourceOrigin = "original" /\ ~trashExists)

\* Invariant 4 (Fails on v0.4.4 Buggy config!):
\* If a crash happened pre-rename or mid-restore (original source intact and either Trash absent
\* or still hardlinked to the exact same inode), running restore() MUST reconcile cleanly without
\* stranding the entry in "pending"/"staged" or raising an error.
NoStrandedPreRenamePending ==
    (pc = "recovered" /\ sourceExists /\ sourceOrigin = "original" /\ (~trashExists \/ sameHardlinkInode))
        => (journalState \in {"restored", "aborted_unmoved"} /\ restoreError = FALSE)

=============================================================================
