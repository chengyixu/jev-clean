"""Delete aged system diagnostic files. Nothing else.

The CLI asks for the sudo password once, then this module unlinks as root.
A path is deleted only when every check below is true immediately before unlink,
pinned to an `O_NOFOLLOW` parent directory descriptor to prevent pathname TOCTOU.
"""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path

from jev_clean.infrastructure.resource_tree import directory_fd

TRACE_ROOTS = (
    Path("/private/var/db/diagnostics"),
    Path("/private/var/db/DiagnosticPipeline"),
    Path("/private/var/log"),
)
TRACE_SUFFIXES = frozenset({".tracev3", ".asl", ".diag", ".ips", ".crash", ".spin", ".log"})
MIN_AGE_SECONDS = 7 * 24 * 60 * 60
MAX_DEPTH = 5


def _under_root(path: Path, roots: tuple[Path, ...]) -> bool:
    for root in roots:
        if path == root or path.is_relative_to(root):
            return True
    return False


def _matching_root(path: Path, roots: tuple[Path, ...]) -> Path | None:
    for root in roots:
        if path != root and path.is_relative_to(root):
            return root
    return None


def _parents_are_real(path: Path) -> bool:
    current = path.parent
    while True:
        try:
            if current.is_symlink():
                return False
        except OSError:
            return False
        if current == current.parent:
            return True
        current = current.parent


def _stat_allowed(path: Path, info: os.stat_result, *, now: float) -> bool:
    if path.suffix.lower() not in TRACE_SUFFIXES:
        return False
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        return False
    return now - info.st_mtime >= MIN_AGE_SECONDS


def trace_allowed(
    path: Path, info: os.stat_result, *, now: float, roots: tuple[Path, ...] = TRACE_ROOTS
) -> bool:
    if not path.is_absolute() or ".." in path.parts:
        return False
    root = _matching_root(path, roots)
    if root is None or len(path.parent.relative_to(root).parts) > MAX_DEPTH:
        return False
    if not _stat_allowed(path, info, now=now):
        return False
    if not _parents_are_real(path) or not _under_root(path, roots):
        return False
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return False
    return resolved == path and _under_root(resolved, roots)


def discover_traces(roots: tuple[Path, ...] = TRACE_ROOTS, *, now: float | None = None) -> list[Path]:
    now = time.time() if now is None else now
    found: list[Path] = []
    for root in roots:
        try:
            if not root.is_dir() or root.is_symlink():
                continue
        except OSError:
            continue
        for directory, dirnames, filenames in os.walk(root, followlinks=False):
            current = Path(directory)
            depth = len(current.relative_to(root).parts)
            if depth >= MAX_DEPTH:
                dirnames[:] = []
            else:
                dirnames[:] = [name for name in dirnames if not (current / name).is_symlink()]
            for name in filenames:
                path = current / name
                try:
                    info = path.lstat()
                except OSError:
                    continue
                if trace_allowed(path, info, now=now, roots=roots):
                    found.append(path)
    return found


def delete_traces(
    paths: list[Path],
    *,
    now: float | None = None,
    roots: tuple[Path, ...] = TRACE_ROOTS,
    unlink=os.unlink,
    privileged: bool | None = None,
) -> dict:
    """Unlink only paths that still pass trace_allowed at an O_NOFOLLOW parent descriptor."""
    now = time.time() if now is None else now
    privileged = os.geteuid() == 0 if privileged is None else privileged
    deleted: list[str] = []
    refused: list[str] = []
    failed: list[str] = []
    for path in paths:
        if not path.is_absolute() or ".." in path.parts:
            refused.append(str(path))
            continue
        root = _matching_root(path, roots)
        if root is None or len(path.parent.relative_to(root).parts) > MAX_DEPTH:
            refused.append(str(path))
            continue
        try:
            # Open the parent chain step-by-step with O_NOFOLLOW | O_DIRECTORY so
            # no ancestor symlink swap can redirect the subsequent stat or unlink.
            with directory_fd(path.parent) as parent_fd:
                pinned_info = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                if not _stat_allowed(path, pinned_info, now=now):
                    refused.append(str(path))
                    continue
                # Verify full path identity before unlinking.
                if not trace_allowed(path, pinned_info, now=now, roots=roots):
                    refused.append(str(path))
                    continue
                if not privileged:
                    failed.append(str(path))
                    continue
                try:
                    if unlink is os.unlink:
                        os.unlink(path.name, dir_fd=parent_fd)
                    else:
                        # Re-stat at the descriptor right before invoking an injected test double.
                        recheck = os.stat(path.name, dir_fd=parent_fd, follow_symlinks=False)
                        if (
                            recheck.st_dev != pinned_info.st_dev
                            or recheck.st_ino != pinned_info.st_ino
                            or not _stat_allowed(path, recheck, now=now)
                        ):
                            refused.append(str(path))
                            continue
                        unlink(path)
                    deleted.append(str(path))
                except OSError:
                    failed.append(str(path))
        except (OSError, ValueError):
            refused.append(str(path))
    return {"deleted": deleted, "refused": refused, "failed": failed}
