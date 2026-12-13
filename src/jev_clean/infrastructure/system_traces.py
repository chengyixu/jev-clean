"""Delete aged system diagnostic files. Nothing else.

Root is allowed for this module only. The model, Trash, and owner-cache
commands stay unprivileged. A path is deleted only when every check below
is true immediately before unlink.
"""

from __future__ import annotations

import os
import stat
import subprocess
import time
from pathlib import Path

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


def trace_allowed(
    path: Path, info: os.stat_result, *, now: float, roots: tuple[Path, ...] = TRACE_ROOTS
) -> bool:
    if not path.is_absolute() or ".." in path.parts:
        return False
    if path.suffix.lower() not in TRACE_SUFFIXES:
        return False
    if not stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode):
        return False
    if now - info.st_mtime < MIN_AGE_SECONDS:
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
    sudo=None,
) -> dict:
    """Unlink only paths that still pass trace_allowed at the moment of deletion."""
    now = time.time() if now is None else now
    privileged = os.geteuid() == 0 if privileged is None else privileged
    deleted: list[str] = []
    refused: list[str] = []
    failed: list[str] = []
    for path in paths:
        try:
            info = path.lstat()
        except OSError:
            refused.append(str(path))
            continue
        if not trace_allowed(path, info, now=now, roots=roots):
            refused.append(str(path))
            continue
        try:
            if privileged:
                unlink(path)
            else:
                runner = sudo or subprocess.run
                result = runner(
                    ["/usr/bin/sudo", "-n", "/usr/bin/unlink", str(path)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                if result.returncode != 0:
                    failed.append(str(path))
                    continue
            deleted.append(str(path))
        except (OSError, subprocess.TimeoutExpired):
            failed.append(str(path))
    return {"deleted": deleted, "refused": refused, "failed": failed}
