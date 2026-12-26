"""File-level, journaled Trash moves. No recursive deletes.

A sudo session cleans the invoking user's files. New state is handed back to that user.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import stat
import uuid
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path

from jev_clean.domain.journal_state import (
    JournalState,
    RecoveryAction,
    new_pending_entry,
    parse_journal_state,
    plan_entry_recovery,
    transition_entry,
)
from jev_clean.domain.models import Candidate, Fingerprint, MoveResult
from jev_clean.domain.policy import ALREADY_GONE, apply_policy
from jev_clean.infrastructure.operator import hand_back, operator_uid
from jev_clean.infrastructure.resource_tree import directory_fd, rename_exclusive, tree_manifest
from jev_clean.infrastructure.scanner import fingerprint, no_symlink_ancestors


def secure_dir(path: Path) -> None:
    if not no_symlink_ancestors(path):
        raise ValueError("Symlink in private state/Trash path")
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.geteuid() == 0 and path.lstat().st_uid == 0:
        hand_back(path)
    st = path.stat()
    if st.st_uid != operator_uid() or st.st_mode & 0o022:
        raise ValueError("Private directory must be owned and not writable by other users")


def save_private(path: Path, data: dict) -> None:
    secure_dir(path.parent)
    with directory_fd(path.parent) as parent:
        temporary = f".write-{uuid.uuid4().hex}"
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        try:
            with os.fdopen(fd, "w") as output:
                json.dump(data, output, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.rename(temporary, path.name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
            hand_back(path)
        finally:
            try:
                os.unlink(temporary, dir_fd=parent)
            except FileNotFoundError:
                pass


# A whole-disk plan is over 20 MB; the limit only refuses an absurd file.
PRIVATE_FILE_LIMIT = 256 * 1024 * 1024


def read_private(path: Path) -> dict:
    with directory_fd(path.parent) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=parent)
        with os.fdopen(fd) as source:
            st = os.fstat(source.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != operator_uid() or st.st_size > PRIVATE_FILE_LIMIT:
                raise ValueError("Invalid report/journal file")
            return json.load(source)


def _matches_recorded_identity(st: os.stat_result, recorded: Fingerprint) -> bool:
    now = fingerprint(st)
    # Rename changes ctime; compare stable inode/device/size/mtime/uid/nlink fields.
    return (now.device, now.inode, now.size, now.mtime_ns, now.uid, now.nlink) == (
        recorded.device,
        recorded.inode,
        recorded.size,
        recorded.mtime_ns,
        recorded.uid,
        recorded.nlink,
    )


class TrashStore:
    def __init__(self, home: Path):
        self.home = Path(os.path.abspath(home))
        self.state = self.home / ".local/state/jev-clean"

    @contextmanager
    def locked(self):
        secure_dir(self.state)
        with directory_fd(self.state) as parent:
            fd = os.open(".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600, dir_fd=parent)
            hand_back(self.state / ".lock")
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                yield
            finally:
                os.close(fd)

    def move(self, selected: list[Candidate], *, open_paths: set[str] | None) -> MoveResult:
        result = MoveResult(uuid.uuid4().hex)
        with self.locked():
            batch = self.home / ".Trash" / f"jev-clean-{result.batch_id}"
            secure_dir(batch)
            journal_path = self.state / f"{result.batch_id}.json"
            journal: dict = {"schema_version": 1, "id": result.batch_id, "entries": []}
            save_private(journal_path, journal)
            seen: set[str] = set()
            with directory_fd(batch) as target:
                for item in selected:
                    pending_entry: dict | None = None
                    try:
                        source = Path(item.path)
                        if not apply_policy(item, item.decision).selectable:
                            raise ValueError("Mandatory model approval or execution readiness absent")
                        if item.path in seen:
                            raise ValueError("Duplicate selection")
                        seen.add(item.path)
                        self.validate_source(source)
                        if item.operation != "trash":
                            raise ValueError("Owner-native operations cannot be moved to Trash")
                        if not item.scan_complete:
                            raise ValueError("Original scan incomplete")
                        with directory_fd(source.parent) as parent:
                            current = os.stat(source.name, dir_fd=parent, follow_symlinks=False)
                            if fingerprint(current) != item.fingerprint:
                                raise ValueError("File identity changed since review")
                            directory = item.unit == "directory"
                            if directory:
                                if not item.manifest_digest:
                                    raise ValueError("Directory requires a reviewed metadata manifest")
                                if not stat.S_ISDIR(current.st_mode):
                                    raise ValueError("Resource type changed")
                                if tree_manifest(source)[0] != item.manifest_digest:
                                    raise ValueError("Resource membership changed since review")
                            elif not stat.S_ISREG(current.st_mode):
                                raise ValueError("Executor requires a regular file or reviewed directory")
                            if current.st_uid != operator_uid():
                                raise ValueError("Executor requires current-user ownership")
                            active = (
                                None
                                if open_paths is None
                                else any(
                                    p == str(source) or (directory and p.startswith(str(source) + "/"))
                                    for p in open_paths
                                )
                            )
                            if active != item.open_file:
                                raise ValueError("Activity evidence changed since model review; reassess")
                            # Verify again immediately before journaling; parent directory held open.
                            if (
                                fingerprint(os.stat(source.name, dir_fd=parent, follow_symlinks=False))
                                != item.fingerprint
                            ):
                                raise ValueError("File changed at execution")
                            token = uuid.uuid4().hex
                            pending_entry = new_pending_entry(
                                source=str(source),
                                token=token,
                                fingerprint_dict=asdict(item.fingerprint),
                                allocated_bytes=item.allocated_bytes,
                                unit=item.unit,
                                manifest_digest=item.manifest_digest,
                            )
                            journal["entries"].append(pending_entry)
                            save_private(journal_path, journal)
                            if (
                                fingerprint(os.stat(source.name, dir_fd=parent, follow_symlinks=False))
                                != item.fingerprint
                            ):
                                raise ValueError("File changed at execution")
                            rename_exclusive(source.name, token, parent, target)
                            after = os.stat(token, dir_fd=target, follow_symlinks=False)
                            transition_entry(
                                pending_entry,
                                JournalState.STAGED,
                                fingerprint_dict=asdict(fingerprint(after)),
                            )
                            save_private(journal_path, journal)
                            result.moved += 1
                            result.staged_bytes += item.allocated_bytes
                    except (OSError, ValueError) as error:
                        if (
                            pending_entry is not None
                            and parse_journal_state(pending_entry.get("state")) == JournalState.PENDING
                        ):
                            try:
                                os.stat(pending_entry["file"], dir_fd=target, follow_symlinks=False)
                            except FileNotFoundError:
                                transition_entry(pending_entry, JournalState.ABORTED_UNMOVED)
                                save_private(journal_path, journal)
                        reason = error if os.path.lexists(item.path) else ALREADY_GONE
                        result.failed.append(f"{item.path}: {reason}")
            return result

    def validate_source(self, source: Path) -> None:
        if not source.is_absolute() or ".." in source.parts:
            raise ValueError("Expected canonical absolute target")
        # The mover cannot relocate its own transaction state or a staged item.
        if any(
            source.is_relative_to(p) or p.is_relative_to(source) for p in (self.state, self.home / ".Trash")
        ):
            raise ValueError("Target conflicts with the executor's journal/Trash")

    def history(self) -> list[dict]:
        if not self.state.exists():
            return []
        return [
            read_private(p)
            for p in sorted(self.state.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
            if re.fullmatch("[a-f0-9]{32}.json", p.name)
        ]

    def restore(self, batch_id: str) -> MoveResult:
        if not re.fullmatch("[a-f0-9]{32}", batch_id):
            raise ValueError("Invalid batch ID")
        result = MoveResult(batch_id)
        with self.locked():
            journal_path = self.state / f"{batch_id}.json"
            journal = read_private(journal_path)
            batch = self.home / ".Trash" / f"jev-clean-{batch_id}"
            with directory_fd(batch) as trash:
                for entry in journal["entries"]:
                    try:
                        if not isinstance(entry, dict):
                            raise TypeError("Malformed journal entry")
                        state_enum = parse_journal_state(entry.get("state"))
                        if state_enum in (JournalState.RESTORED, JournalState.ABORTED_UNMOVED):
                            continue
                        if state_enum is None:
                            raise ValueError("Invalid journal entry state")
                        path = Path(entry["source"])
                        self.validate_source(path)
                        if not re.fullmatch("[a-f0-9]{32}", entry["file"]):
                            raise ValueError("Invalid journal entry")
                        old = Fingerprint(**entry["fingerprint"])
                        is_directory = entry.get("unit") == "directory"
                        with directory_fd(path.parent) as parent:
                            source_st: os.stat_result | None = None
                            try:
                                source_st = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                            except FileNotFoundError:
                                source_st = None

                            trash_st: os.stat_result | None = None
                            try:
                                trash_st = os.stat(entry["file"], dir_fd=trash, follow_symlinks=False)
                            except FileNotFoundError:
                                trash_st = None

                            source_ok = False
                            if source_st is not None and _matches_recorded_identity(source_st, old):
                                if is_directory:
                                    source_ok = bool(
                                        stat.S_ISDIR(source_st.st_mode)
                                        and entry.get("manifest_digest")
                                        and tree_manifest(path)[0] == entry["manifest_digest"]
                                    )
                                else:
                                    source_ok = stat.S_ISREG(source_st.st_mode)

                            trash_ok = False
                            corrupt_reason = "Staged file changed"
                            if trash_st is not None:
                                if not _matches_recorded_identity(trash_st, old):
                                    corrupt_reason = "Staged file changed"
                                elif trash_st.st_uid != operator_uid():
                                    corrupt_reason = "Unsafe staged owner"
                                elif is_directory:
                                    if not stat.S_ISDIR(trash_st.st_mode) or not entry.get("manifest_digest"):
                                        corrupt_reason = "Invalid staged directory manifest"
                                    elif tree_manifest(batch / entry["file"])[0] != entry["manifest_digest"]:
                                        corrupt_reason = "Staged resource changed"
                                    else:
                                        trash_ok = True
                                elif not stat.S_ISREG(trash_st.st_mode):
                                    corrupt_reason = "Unsafe staged file"
                                else:
                                    trash_ok = True

                            same_hardlink = False
                            if (
                                not is_directory
                                and source_st is not None
                                and trash_st is not None
                                and stat.S_ISREG(source_st.st_mode)
                                and stat.S_ISREG(trash_st.st_mode)
                                and source_st.st_uid == operator_uid()
                                and (source_st.st_dev, source_st.st_ino)
                                == (trash_st.st_dev, trash_st.st_ino)
                                == (old.device, old.inode)
                                and (source_st.st_size, source_st.st_mtime_ns, source_st.st_uid)
                                == (old.size, old.mtime_ns, old.uid)
                                and source_st.st_nlink == old.nlink + 1
                            ):
                                same_hardlink = True

                            action = plan_entry_recovery(
                                entry.get("state"),
                                source_exists=source_st is not None,
                                source_matches_fp=source_ok,
                                trash_exists=trash_st is not None,
                                trash_matches_fp=trash_ok,
                                same_hardlink_inode=same_hardlink,
                            )

                            if action == RecoveryAction.SKIP_TERMINAL:
                                continue
                            if action == RecoveryAction.RECONCILE_UNMOVED:
                                transition_entry(entry, JournalState.ABORTED_UNMOVED)
                                save_private(journal_path, journal)
                                continue
                            if action == RecoveryAction.COMPLETE_RESTORED:
                                transition_entry(entry, JournalState.RESTORED)
                                save_private(journal_path, journal)
                                result.moved += 1
                                continue
                            if action == RecoveryAction.UNLINK_DUPLICATE_TRASH:
                                os.unlink(entry["file"], dir_fd=trash)
                                transition_entry(entry, JournalState.RESTORED)
                                save_private(journal_path, journal)
                                result.moved += 1
                                continue
                            if action == RecoveryAction.ERR_SOURCE_EXISTS:
                                raise ValueError("Source exists; never overwrite")
                            if action == RecoveryAction.ERR_TRASH_MISSING:
                                raise FileNotFoundError("Staged file missing in Trash")
                            if action == RecoveryAction.ERR_TRASH_CORRUPT:
                                raise ValueError(corrupt_reason)
                            if action != RecoveryAction.RESTORE_FROM_TRASH:
                                raise ValueError("Invalid journal entry state")

                            if is_directory:
                                rename_exclusive(entry["file"], path.name, trash, parent)
                            else:
                                # Link is atomic and refuses an existing destination.
                                os.link(
                                    entry["file"],
                                    path.name,
                                    src_dir_fd=trash,
                                    dst_dir_fd=parent,
                                    follow_symlinks=False,
                                )
                                os.unlink(entry["file"], dir_fd=trash)
                            transition_entry(entry, JournalState.RESTORED)
                            save_private(journal_path, journal)
                            result.moved += 1
                    except (OSError, ValueError, TypeError, KeyError) as error:
                        src_label = (
                            entry.get("source", "<malformed-entry>")
                            if isinstance(entry, dict)
                            else "<malformed-entry>"
                        )
                        result.failed.append(f"{src_label}: {error}")
        return result
