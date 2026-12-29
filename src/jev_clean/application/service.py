"""Mandatory-model workflows shared by TUI and agent skill: Clean and Status only."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from jev_clean.application.resources import investigate_resources
from jev_clean.domain.models import (
    AuditReport,
    Cancelled,
    Candidate,
    CategoryReport,
    CleanupResult,
    DiskNode,
    DisposalEvidence,
    Fingerprint,
    Measurement,
    ScanReport,
)
from jev_clean.domain.policy import ALREADY_GONE, apply_policy
from jev_clean.infrastructure import native, owner_tools
from jev_clean.infrastructure.evidence import EvidenceCollector
from jev_clean.infrastructure.model import LayaAdvisor, mlx_peak_memory
from jev_clean.infrastructure.operator import operator_uid
from jev_clean.infrastructure.owner_execution import prune_selected
from jev_clean.infrastructure.resource_tree import tree_manifest
from jev_clean.infrastructure.resources import directory_evidence
from jev_clean.infrastructure.scanner import candidate_from_stat, no_symlink_ancestors
from jev_clean.infrastructure.trash import read_private, save_private


def demo_report(home: Path, mode: str, advisor: LayaAdvisor, progress: Callable[[str], None]) -> AuditReport:
    """Synthetic FILE METADATA, real model exploration/classification/removal decisions."""
    specs = [
        ("Library/Caches/demo.builder/old-artifact", "user-cache", 840_000_000, 72, False),
        ("Library/Logs/demo.editor/render.log.4", "rotated-log", 125_000_000, 42, False),
        ("Library/Caches/demo.browser/active-cache", "user-cache", 310_000_000, 1, True),
        ("Library/Caches/demo.app/history.sqlite", "database", 950_000_000, 90, False),
        ("Library/Caches/demo.pipeline/unknown-blob", "unknown", 62_000_000, 61, False),
    ]
    candidates = []
    nodes = []
    steps = []
    remaining = list(enumerate(specs))
    while remaining:
        options = [DiskNode(str(home / Path(s[0]).parent), s[2], True, 1) for _, s in remaining]
        choice = advisor.choose_directory(options, mode)
        position = int(choice.choice.removeprefix("n"))
        if not 0 <= position < len(remaining):
            raise ValueError("Model selected an unavailable demo directory")
        i, (path, kind, size, age, active) = remaining.pop(position)
        node = options[position]
        node.decision = choice
        node.purpose = advisor.classify(node)
        nodes.append(asdict(node))
        steps.append(
            {
                "path": node.path,
                "decision": asdict(node.decision),
                "children_seen": 1,
            }
        )
        progress(
            f"Laya explorer → {Path(path).parent.name} → {node.decision.choice} · {node.decision.elapsed_ms:.1f} ms"
        )
        item = Candidate(
            str(i),
            str(home / path),
            kind,
            size,
            age * 86400,
            Fingerprint(1, i + 1, size, 0, 0, operator_uid(), 1),
            True,
            False,
            True,
            active,
            disposal=DisposalEvidence("cachedir-tag-v1", str(home / Path(path).parent), "0" * 64)
            if i == 0
            else None,
            evidence={
                "location": str(Path(path).parent),
                "disposal_basis": "synthetic owner cache declaration" if i == 0 else "none observed",
                "references": "unknown",
                "regenerability": "unknown",
            },
        )
        if mode == "status":
            from jev_clean.infrastructure.evidence import observe_storage_role

            facts = {
                **item.evidence,
                **observe_storage_role(Path(item.path), home),
                "sampled_entries": "8",
                "file_extensions": ".sqlite:1" if i == 3 else ".bin:8",
                "directory_extensions": "unknown",
                "observation_scope": "all immediate entries; descendants uninspected",
            }
            item = replace(item, evidence=facts, disposal=None, unit="directory", regular=False)
        proposed = advisor.predict(item)
        candidates.append(apply_policy(item, proposed))
        nodes[-1] = asdict(DiskNode(item.path, size, item.unit == "directory", 1, decision=proposed))
        progress(
            f"Laya → {proposed.choice.upper()} {max(proposed.probabilities.values()):.0%} · {proposed.elapsed_ms:.1f} ms"
        )
    return AuditReport(
        1,
        datetime.now(timezone.utc).isoformat(),
        str(home),
        mode,
        ScanReport(candidates, files_seen=len(specs)),
        [Measurement("Synthetic cache inventory", 1_212_000_000, True, "Fixture; not your disk")],
        categories=CategoryReport(
            "2026-01-01 00:00:00.000 (DEMO)",
            500 * 10**9,
            20 * 10**9,
            {"com.apple.STMExtension.Documents": 200 * 10**9}
            if mode == "clean"
            else {
                "com.apple.STMExtension.Applications": 60 * 10**9,
                "com.apple.STMExtension.Developer": 40 * 10**9,
                "com.apple.STMExtension.Documents": 100 * 10**9,
                "com.apple.CloudDocsDaemon.StorageManagement": 20 * 10**9,
                "com.apple.STMExtension.Mail": 4 * 10**9,
                "com.apple.Music.MusicStorageExtension": 8 * 10**9,
                "com.apple.Photos.StorageManagementExtension": 24 * 10**9,
                "com.apple.STMExtension.OtherUsers": 4 * 10**9,
            },
            (280 if mode == "clean" else 220) * 10**9,
            source="Synthetic category arithmetic; not your Mac",
        ),
        diagnostics={
            "disk_total": 10**12,
            "disk_free": 190 * 10**9,
            "memory_percent": 54,
            "cpu_percent": 12,
            "swap_used": 2 * 10**9,
            "coverage": "Synthetic file metadata; real inference; no filesystem changes",
        },
        model_status=f"REAL Laya-MLX · load {advisor.load_ms:.0f} ms · synthetic file metadata",
        demo=True,
        exploration={"nodes": nodes, "steps": steps, "complete": True, "warnings": []},
    )


def merge_status(previous: AuditReport, expansion: AuditReport, parent: str) -> AuditReport:
    """Merge a read-only drilldown without refreshing old actionable metadata age."""

    def inside(path: str) -> bool:
        return Path(path).is_relative_to(parent)

    prior_parent = next((n for n in previous.exploration.get("nodes", []) if n["path"] == parent), None)
    nodes = {n["path"]: n for n in previous.exploration.get("nodes", []) if not inside(n["path"])}
    children = expansion.exploration.get("nodes", [])
    if prior_parent:
        # Retain navigation anchor, not its stale size/disposition. New child
        # inventory is not normalized to an older parent allocation.
        nodes[parent] = {
            **prior_parent,
            "allocated_bytes": None,
            "decision": None,
            "complete": bool(expansion.exploration.get("complete", False)),
        }
    nodes.update({n["path"]: n for n in children})
    candidates = [c for c in previous.scan.candidates if not inside(c.path)] + expansion.scan.candidates
    return replace(
        previous,
        scan=replace(previous.scan, candidates=candidates),
        exploration={
            **previous.exploration,
            "nodes": list(nodes.values()),
            "drilldowns": [
                *previous.exploration.get("drilldowns", []),
                {
                    "path": parent,
                    "created_at": expansion.created_at,
                    "coverage": expansion.coverage,
                    "prior_parent": prior_parent,
                },
            ],
        },
    )


def memory_record() -> dict[str, int]:
    """Observation only: written into reports for diagnosis, never a reason to stop or kill."""
    return {"footprint_bytes": native.process_footprint(), "mlx_peak_bytes": mlx_peak_memory()}


def audit(
    home: Path,
    mode: str,
    *,
    deep: bool = False,
    demo: bool = False,
    progress: Callable[[str], None] = lambda _: None,
    cancelled: Callable[[], bool] = lambda: False,
    roots: list[Path] | None = None,
) -> AuditReport:
    if mode not in ("clean", "status"):
        raise ValueError("Unknown mode: choose clean or status")
    progress("Loading model…")
    progress("Inspecting System Data…" if mode == "clean" else "Reading disk usage…")
    advisor = LayaAdvisor()
    advisor.load()  # Must succeed before native scans or synthetic demonstration.
    memory = {"after_load": memory_record()}
    if demo:
        return demo_report(home, mode, advisor, progress)
    report = AuditReport(1, datetime.now(timezone.utc).isoformat(), str(home), mode, ScanReport())
    home = Path(os.path.abspath(home))
    for root in roots or []:
        if not root.is_absolute() or ".." in root.parts:
            raise ValueError("Explicit read scope must be an absolute filesystem path")
    handles = native.open_files(deep=True) if deep else native.open_files()
    report.diagnostics = native.status_snapshot(home)
    report.diagnostics["memory"] = memory
    report.diagnostics["coverage"] = (
        "deep native diagnostics requested" if deep else "unprivileged; permission gaps reported"
    )
    # Native totals provide grounding, not exploration decisions.
    if __import__("platform").system() == "Darwin":
        for name in ["categories", "snapshots"]:
            progress(f"Grounding: {name}")
            if deep:
                evidence = native.deep_probe(name)
            else:
                code, out, err = native.run(native.DEEP_COMMANDS[name], 15)
                evidence = {"stdout": out, "stderr": err, "complete": code == 0, "returncode": code}
            if name == "categories":
                report.categories = (
                    native.parse_categories(evidence["stdout"]) if evidence["complete"] else None
                )
                report.diagnostics["category_probe"] = {k: v for k, v in evidence.items() if k != "stdout"}
            else:
                report.diagnostics[name] = evidence
    result = investigate_resources(
        home,
        advisor,
        mode,
        roots=roots,
        deep=deep,
        open_paths=handles,
        progress=progress,
        cancelled=cancelled,
    )
    report.created_at = datetime.now(
        timezone.utc
    ).isoformat()  # review expiry starts after a potentially long scan
    memory["after_scan"] = memory_record()
    report.coverage = result.stats.get("coverage", {})
    report.exploration = {
        "nodes": [asdict(n) for n in result.nodes],
        "steps": [asdict(s) for s in result.steps],
        "warnings": result.warnings,
        "complete": result.complete,
        "stats": result.stats,
    }
    report.measurements = [
        Measurement(
            n.path,
            n.allocated_bytes,
            n.complete,
            "Disjoint resource paths; allocated bytes, not exclusive APFS reclaim",
        )
        for n in result.nodes
        if n.is_dir
    ]
    report.scan = ScanReport(result.candidates, True, result.warnings, 0)
    report.model_status = (
        f"Mandatory local Laya-MLX · {result.stats.get('model_assessed_resources', 0):,} resources assessed · "
        f"{result.stats.get('fresh_model_inferences', 0):,} fresh / {result.stats.get('reused_model_decisions', 0):,} exact-input reused"
    )
    if mode == "clean" and handles is None:
        report.scan.warnings.append("Open-file status unavailable: model received unknown activity")
    if cancelled():
        report.scan.complete = False
        report.scan.candidates = [
            apply_policy(replace(c, scan_complete=False), c.decision) for c in report.scan.candidates
        ]
        report.scan.warnings.append("Cancelled; run a new operation before cleanup")
    return report


def prepare_selection(
    items: list[Candidate], *, home: Path | None = None, cancelled: Callable[[], bool] = lambda: False
) -> list[Candidate]:
    """Seal selected resource membership BEFORE the human sees final confirmation."""
    return _refresh_selection(items, home=home, require_manifest=False, cancelled=cancelled)


def reassess_selection(items: list[Candidate], *, home: Path | None = None) -> list[Candidate]:
    return _refresh_selection(items, home=home, require_manifest=True)


def check_disjoint(paths: list[Path]) -> None:
    """Sorted by components, any ancestor sits directly before one of its descendants."""
    ordered = sorted(paths, key=lambda p: p.parts)
    for before, after in zip(ordered, ordered[1:], strict=False):
        if after.is_relative_to(before):
            raise ValueError("Duplicate or overlapping selection; review disjoint resources")


def _refresh_selection(
    items: list[Candidate],
    *,
    home: Path | None,
    require_manifest: bool,
    cancelled: Callable[[], bool] = lambda: False,
) -> list[Candidate]:
    """Revalidate every item on its own: a vanished or changed item becomes unselectable, never fatal to the rest."""
    check_disjoint([Path(i.path) for i in items])
    advisor = LayaAdvisor()
    advisor.load()
    home = home or Path.home()
    evidence = EvidenceCollector(home)
    handles = native.open_files()
    owners = owner_tools.observe_owners(home=home)
    owner_stores = owner_tools.protected_stores(owners, home=home)

    def refresh(item: Candidate) -> Candidate:
        path = Path(item.path)
        if not path.is_absolute() or ".." in path.parts or not no_symlink_ancestors(path):
            raise ValueError("Target path changed or is not canonical; rescan and review")
        fresh = candidate_from_stat(path, path.lstat(), home, handles, evidence)
        if fresh.fingerprint != item.fingerprint:
            raise ValueError("Target identity changed since review")
        if item.operation == "owner_prune":
            observation = next(
                (r for r in owners if r["owner"] == item.owner_tool and r["path"] == item.path),
                None,
            )
            if observation is None:
                raise ValueError("Owner operation contract changed or missing")
            fresh = replace(
                fresh,
                id=item.id,
                unit="directory",
                operation="owner_prune",
                owner_tool=item.owner_tool,
                action_evidence=observation["state"],
                allocated_bytes=item.allocated_bytes,
                execution_issue="" if fresh.fingerprint.uid == operator_uid() else fresh.execution_issue,
            )
        elif item.operation != "trash":
            raise ValueError("Unknown cleanup operation")
        elif item.unit == "directory":
            if require_manifest:
                if not item.manifest_digest:
                    raise ValueError("Directory needs a pre-confirmation manifest; review/export it first")
                # Staging re-walks the tree immediately before each move and refuses any change;
                # a second walk here would add time, not safety.
                digest, size, count = item.manifest_digest, item.allocated_bytes, item.member_count
            else:
                digest, size, count = tree_manifest(path, cancelled=cancelled)
                if item.manifest_digest and digest != item.manifest_digest:
                    raise ValueError("Resource contents changed since review")
            facts = {
                **directory_evidence(path, fresh.evidence, evidence),
                "membership": f"exact metadata manifest of {count} descendants; contents not read",
            }
            fresh = replace(
                fresh,
                id=item.id,
                unit="directory",
                manifest_digest=digest,
                member_count=count,
                allocated_bytes=size,
                execution_issue="" if fresh.fingerprint.uid == operator_uid() else fresh.execution_issue,
                evidence=facts,
                open_file=None
                if handles is None
                else any(p == str(path) or p.startswith(str(path) + "/") for p in handles),
            )
        return fresh

    assessed = []
    for item in items:
        if cancelled():
            raise Cancelled("Selection preparation cancelled")
        try:
            fresh = refresh(item)
        except (ValueError, OSError) as error:
            gone = not os.path.lexists(item.path)
            issue = ALREADY_GONE if gone else f"Changed after the scan; rescan before cleanup ({error})"
            assessed.append(apply_policy(replace(item, execution_issue=issue), item.decision))
            continue
        # Invalid model output is never tolerated: it raises and stops the operation.
        # A valid new answer other than remove leaves only that item unselectable.
        assessed.append(apply_policy(fresh, advisor.predict(fresh), owner_stores))
    return assessed


def execute_selection(items: list[Candidate], *, home: Path | None = None) -> CleanupResult:
    """Caller must already have obtained explicit human confirmation."""
    from jev_clean.infrastructure.trash import TrashStore

    result = CleanupResult()
    home = home or Path.home()
    try:
        assessed = reassess_selection(items, home=home)
    except (ValueError, OSError) as error:
        result.failed.append(str(error))
        return result
    ready = [i for i in assessed if i.selectable]
    result.failed.extend(f"{i.path}: {i.execution_issue or i.reason}" for i in assessed if not i.selectable)
    staged = [i for i in ready if i.operation == "trash"]
    if staged:
        moved = TrashStore(home).move(staged, open_paths=native.open_files())
        result.moved = moved.moved
        result.staged_bytes = moved.staged_bytes
        result.batch_id = moved.batch_id
        result.failed.extend(moved.failed)
    for item in ready:
        if item.operation != "owner_prune":
            continue
        try:
            record = prune_selected(item, home=home)
            result.operations.append(record)
            if record["complete"]:
                result.pruned += 1
            else:
                result.failed.append(f"{item.owner_tool}: owner cleanup failed")
        except (ValueError, OSError, TimeoutError, subprocess.TimeoutExpired) as error:
            result.failed.append(f"{item.owner_tool}: {error}")
    result.completed = result.moved + result.pruned
    return result


def save_plan(path: Path, report: AuditReport, *, cancelled: Callable[[], bool] = lambda: False) -> None:
    # An exported actionable directory plan must bind exact membership before
    # a later CLI --confirm TRASH; never silently seal after that confirmation.
    resources = [c for c in report.scan.candidates if c.unit == "directory" and c.selectable]
    if resources and not report.demo:
        # Live caches keep changing during a scan; one changed resource must not discard the report.
        refreshed = _refresh_selection(
            resources,
            home=Path(report.home),
            require_manifest=False,
            cancelled=cancelled,
        )
        sealed = {c.id: c for c in refreshed}
        report = replace(
            report,
            scan=replace(report.scan, candidates=[sealed.get(c.id, c) for c in report.scan.candidates]),
        )
    memory = {**report.diagnostics.get("memory", {}), "after_export": memory_record()}
    report = replace(report, diagnostics={**report.diagnostics, "memory": memory})
    save_private(path, report.to_dict())


def load_plan(path: Path, home: Path) -> list[Candidate]:
    data = read_private(path)
    if data.get("demo"):
        raise ValueError("Demo plans cannot change files")
    if data.get("schema_version") != 1:
        raise ValueError("Unsupported schema")
    if data.get("home") != str(home):
        raise ValueError("Home mismatch; plan belongs to another root")
    age = time.time() - datetime.fromisoformat(data["created_at"]).timestamp()
    if not 0 <= age <= 3600:
        raise ValueError("Expired/future plan; rescan (plans last one hour)")
    if not data["scan"]["complete"]:
        raise ValueError("Partial file metadata cannot authorize cleanup")
    return [Candidate.from_dict(c) for c in data["scan"]["candidates"]]
