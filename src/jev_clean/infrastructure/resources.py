"""Fast native resource inventory. Location layout is discovery, never a disposal rule."""

from __future__ import annotations

import os
import stat
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from jev_clean.domain.models import Candidate
from jev_clean.domain.policy import PACKAGE_ARCHIVE_SUFFIXES
from jev_clean.infrastructure.disposal import observe_disposal
from jev_clean.infrastructure.evidence import EvidenceCollector, name_token, observe_children
from jev_clean.infrastructure.native import THROTTLED_IO, _collect, _stream_du, du_command
from jev_clean.infrastructure.operator import operator_uid
from jev_clean.infrastructure.paths import aliases_covered_elsewhere, firmlinks, logical_path
from jev_clean.infrastructure.resource_tree import directory_fd
from jev_clean.infrastructure.scanner import candidate_from_stat, fingerprint, no_symlink_ancestors
from jev_clean.infrastructure.volumes import DiskScope, normalize_roots


@dataclass
class Frontier:
    paths: list[Path] = field(default_factory=list)
    issues: list[dict] = field(default_factory=list)
    symlinks: int = 0
    aliases: int = 0


def split_locations(home: Path) -> set[Path]:
    """Organizational containers to open, not directories approved for removal.

    Every sibling remains represented. Opaque trees are measured as a resource;
    this set changes granularity only, never scope or disposition.
    """
    relative = (
        "Library",
        "Library/Caches",
        "Library/Logs",
        "Library/Application Support",
        "Library/Containers",
        "Library/Group Containers",
        "Library/Developer",
        "Library/Developer/Xcode",
        "Library/Developer/Xcode/DerivedData",
        "Library/Developer/Xcode/iOS DeviceSupport",
        "Library/Developer/CoreSimulator",
        ".cache",
        ".npm",
        ".gradle",
        "Downloads",
        "Library/pnpm",
    )
    return {
        home,
        *home.parents,
        *(home / p for p in relative),
        Path("/Library"),
        Path("/System"),
        Path("/System/Volumes"),
        Path("/private"),
        Path("/private/var"),
        Path("/opt"),
        Path("/usr"),
    }


def sandbox_container(path: Path, home: Path) -> bool:
    """Only organizational boundaries; all siblings stay in inventory."""
    try:
        parts = path.relative_to(home).parts
    except ValueError:
        return False
    if parts[:2] == ("Library", "Containers"):
        if len(parts) in (3, 4, 5):
            base = home.joinpath(*parts[:3]) / "Data/Library"
            cache = base / "Caches"
            try:
                if not cache.is_dir() or next(cache.iterdir(), None) is None:
                    return False
            except OSError:
                return False
        return (
            len(parts) == 3
            or len(parts) == 4
            and parts[3] == "Data"
            or len(parts) == 5
            and parts[3:5] == ("Data", "Library")
            or len(parts) == 6
            and parts[3:5] == ("Data", "Library")
            and parts[5] in ("Caches", "Logs")
        )
    if parts[:2] == ("Library", "Group Containers"):
        if len(parts) in (3, 4):
            base = home.joinpath(*parts[:3]) / "Library"
            cache = base / "Caches"
            try:
                if not cache.is_dir() or next(cache.iterdir(), None) is None:
                    return False
            except OSError:
                return False
        return (
            len(parts) == 3
            or len(parts) == 4
            and parts[3] == "Library"
            or len(parts) == 5
            and parts[3] == "Library"
            and parts[4] in ("Caches", "Logs")
        )
    return False


def discover_resources(
    home: Path, scope: DiskScope, cancelled=lambda: False, *, opened: frozenset[Path] = frozenset()
) -> Frontier:
    """Disjoint resources below the roots. `opened` adds directories to open, such as the
    ancestors of a nested declared cache; it changes granularity, never scope or disposition."""
    result = Frontier()
    roots = normalize_roots(scope.roots)
    mappings = firmlinks()
    split = split_locations(home) | opened
    seen: set[tuple[int, int]] = set()
    own_state = home / ".local/state/jev-clean"

    def issue(p: Path, reason: str):
        result.issues.append({"path": str(p), "reason": reason})

    for root in roots:
        if cancelled():
            break
        if not root.is_absolute() or ".." in root.parts or not no_symlink_ancestors(root):
            raise ValueError("Read scope must be absolute and non-symlink")
        aliases = aliases_covered_elsewhere(root, roots, mappings)
        try:
            device = root.stat().st_dev
        except OSError:
            issue(root, "root metadata unavailable")
            continue
        pending = [(root, True)]
        while pending and not cancelled():
            p, force_split = pending.pop()
            if any(p == a or p.is_relative_to(a) for a in aliases):
                result.aliases += 1
                continue
            try:
                st = p.lstat()
                if stat.S_ISLNK(st.st_mode):
                    result.symlinks += 1
                    continue
                if st.st_dev != device:
                    issue(p, "filesystem boundary; separately requested roots scanned independently")
                    continue
                logical = logical_path(p, mappings)
                if logical == own_state or logical.is_relative_to(own_state):
                    issue(logical, "scanner-state exclusion")
                    continue
                if stat.S_ISDIR(st.st_mode):
                    identity = (st.st_dev, st.st_ino)
                    if identity in seen:
                        result.aliases += 1
                        continue
                    seen.add(identity)
                    # Also split ancestors of excluded aliases/state and other requested
                    # mounts so native du cannot silently re-traverse those subtrees.
                    structural = any(a != p and a.is_relative_to(p) for a in aliases)
                    structural |= own_state != logical and own_state.is_relative_to(logical)
                    structural |= any(r != p and r.is_relative_to(p) for r in roots)
                    if force_split or logical in split or structural or sandbox_container(logical, home):
                        with directory_fd(p) as fd:
                            held = os.fstat(fd)
                            if (held.st_dev, held.st_ino) != identity:
                                issue(p, "directory identity changed before enumeration")
                                continue
                            with os.scandir(fd) as entries:
                                children = [p / e.name for e in entries]
                        if children:
                            pending.extend((c, False) for c in sorted(children, reverse=True))
                            continue
                    # An empty directory is also an observed resource.
                    # A mixed folder stays ineligible as a whole; each archive file is its own resource.
                    result.paths.append(logical)
                    result.paths.extend(archive_files_if_mixed(p))
                elif stat.S_ISREG(st.st_mode):
                    result.paths.append(logical)
                else:
                    issue(logical, "special entry; unsupported resource")
            except OSError:
                issue(p, "directory enumeration or metadata unavailable")
    # Aliases may have produced the same logical label. Never count it twice.
    result.paths = list(dict.fromkeys(result.paths))
    return result


def archive_files_if_mixed(path: Path) -> list[Path]:
    """Immediate archive files only when the directory also holds something else."""
    archives: list[Path] = []
    other = False
    try:
        with directory_fd(path) as fd:
            with os.scandir(fd) as entries:
                for entry in entries:
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISREG(info.st_mode) and name_token(entry.name) in PACKAGE_ARCHIVE_SUFFIXES:
                        archives.append(path / entry.name)
                    else:
                        other = True
    except OSError:
        return []
    return archives if archives and other else []


def directory_evidence(path: Path, facts: dict[str, str], evidence: EvidenceCollector) -> dict[str, str]:
    """Directory facts shared by the scan and the selection refresh, so both ask the model the same question."""
    return {
        **facts,
        "location": evidence.collect(path / "[resource]")["location"],
        "measurement": "native allocated subtree total; descendants not individually model-assessed",
        "membership": "exact descendant manifest captured only for selected review",
        **observe_children(path),
    }


def measure_resource(
    path: Path,
    home: Path,
    evidence: EvidenceCollector,
    opened: set[str] | None,
    *,
    deep: bool = False,
    cancelled=lambda: False,
    timeout: float = 30,
) -> Candidate:
    if not no_symlink_ancestors(path):
        raise ValueError("Symlink resource refused")
    before = path.lstat()
    item = candidate_from_stat(path, before, home, opened, evidence)
    if stat.S_ISREG(before.st_mode):
        return item
    if not stat.S_ISDIR(before.st_mode):
        raise ValueError("Unsupported resource type")
    # du reads descendants natively without returning millions of Python objects.
    # A timeout is an explicit measurement gap, not zero or a completed subtree.
    command = du_command(["/usr/bin/du", "-x", "-k", "-s", str(path)], sudo=deep)
    code, out, err = _stream_du(command, timeout, cancelled, lambda _: None)
    amount, sep, label = out.partition("\t")
    valid = bool(sep and amount.strip().isdigit() and label == str(path) + "\n")
    size = int(amount) * 1024 if valid else 0
    after = path.lstat()
    unchanged = fingerprint(before) == fingerprint(after)
    complete = code == 0 and not err.strip() and valid and unchanged and not cancelled()
    facts = directory_evidence(path, item.evidence, evidence)
    active = None if opened is None else any(p == str(path) or p.startswith(str(path) + "/") for p in opened)
    return replace(
        item,
        unit="directory",
        regular=False,
        allocated_bytes=size,
        scan_complete=complete,
        open_file=active,
        evidence=facts,
        eligible=False,
        reason="Awaiting mandatory resource model judgment",
        execution_issue=(
            "Current-user staging cannot act for another owner"
            if before.st_uid != operator_uid()
            else "Native resource measurement incomplete"
            if not complete
            else ""
        ),
        age_seconds=max(0, time.time() - before.st_mtime),
    )


def nested_declarations(
    path: Path, home: Path, *, timeout: float, cancelled=lambda: False
) -> tuple[list[Path], bool]:
    """Outermost validated cache declarations strictly inside `path`, and whether the search finished.

    One throttled native find right after du, while the metadata is still cached. A marker
    only makes the scan open its ancestors; the declared directory still gets a model judgment.
    """
    command = [*THROTTLED_IO, "/usr/bin/find", "-x", str(path), "-mindepth", "2"]
    command += ["-name", "CACHEDIR.TAG", "-type", "f", "-print0"]
    code, out, _err, stopped = _collect(command, timeout, cancelled, None, 4 * 1024 * 1024)
    found = []
    for raw in out.split(b"\0"):
        if raw.endswith(b"/CACHEDIR.TAG"):
            directory = Path(os.fsdecode(raw)).parent
            declared = observe_disposal(directory, home, directory=True)
            if declared is not None and declared.scope == str(directory):
                found.append(directory)
    outermost: list[Path] = []
    for directory in sorted(found, key=lambda d: len(d.parts)):
        if not any(directory.is_relative_to(o) for o in outermost):
            outermost.append(directory)
    return outermost, code == 0 and not stopped


def declared_frontier(path: Path, home: Path, markers: list[Path], cancelled=lambda: False) -> Frontier:
    """Re-split one measured resource so each outermost declared cache is its own resource."""
    opened = {path}
    for marker in markers:
        opened.update(a for a in marker.parents if a.is_relative_to(path))
    return discover_resources(home, DiskScope([path], kind="custom"), cancelled, opened=frozenset(opened))
