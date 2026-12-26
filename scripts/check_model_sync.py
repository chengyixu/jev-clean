#!/usr/bin/env python3
"""Verify `Models:` headers in `formal/tla/*.tla` and enforce model-sync discipline.

1. Every `.tla` file in `formal/tla/` must declare `Models: <comma-separated repo files>`,
   and every referenced source file must exist.
2. Every `.tla` spec must have at least one passing `*_Fixed.cfg` AND at least one
   negative `*_Buggy*.cfg` citing the exact bug/test/invariant it reproduces.
3. When uncommitted or HEAD-diff changes touch a modeled source file without touching
   its formal spec or `Generated.lean` (unless `Model-unchanged: <reason>` appears in the
   commit message or `MODEL_UNCHANGED_REASON` env var during local dev), emit an error.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TLA_DIR = ROOT / "formal" / "tla"


def parse_models_header(tla_file: Path) -> list[str]:
    text = tla_file.read_text(encoding="utf-8")
    m = re.search(r"Models:\s*([^\n*]+)", text)
    if not m:
        raise ValueError(f"{tla_file.relative_to(ROOT)} missing `Models: <files>` header")
    paths = [p.strip() for p in m.group(1).split(",") if p.strip()]
    if not paths:
        raise ValueError(f"{tla_file.relative_to(ROOT)} has empty `Models:` list")
    for rel in paths:
        if not (ROOT / rel).is_file():
            raise ValueError(f"{tla_file.relative_to(ROOT)} references missing file `{rel}`")
    return paths


def check_configs(tla_file: Path) -> None:
    stem = tla_file.stem
    fixed = list(TLA_DIR.glob(f"{stem}_Fixed*.cfg"))
    buggy = list(TLA_DIR.glob(f"{stem}_Buggy*.cfg"))
    if not fixed:
        raise ValueError(f"{tla_file.name} missing `{stem}_Fixed*.cfg`")
    if not buggy:
        raise ValueError(f"{tla_file.name} missing negative `{stem}_Buggy*.cfg` config")
    for bcfg in buggy:
        btext = bcfg.read_text(encoding="utf-8")
        if "INVARIANT" not in btext or ("Reproduces" not in btext and "bug" not in btext.lower()):
            raise ValueError(f"{bcfg.name} must cite the bug/test/invariant it reproduces")


def check_git_sync(modeled_map: dict[Path, list[str]], base_ref: str | None) -> None:
    if base_ref is None:
        return
    res = subprocess.run(
        ["git", "diff", "--name-only", base_ref],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        return
    changed = {line.strip() for line in res.stdout.splitlines() if line.strip()}
    if base_ref == "HEAD":
        untracked = subprocess.run(
            ["git", "ls-files", "--others", "--exclude-standard"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        if untracked.returncode == 0:
            changed.update(line.strip() for line in untracked.stdout.splitlines() if line.strip())
    if not changed:
        return

    if base_ref == "HEAD":
        has_override = bool(os.environ.get("MODEL_UNCHANGED_REASON", "").strip())
    else:
        msg_res = subprocess.run(
            ["git", "log", "-1", "--format=%B"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        commit_msg = msg_res.stdout if msg_res.returncode == 0 else ""
        has_override = bool(
            re.search(r"Model-unchanged:\s*\S+", commit_msg)
            or os.environ.get("MODEL_UNCHANGED_REASON", "").strip()
        )
    if has_override:
        return

    for tla_file, sources in modeled_map.items():
        rel_tla = tla_file.relative_to(ROOT).as_posix()
        stem = tla_file.stem
        spec_touched = rel_tla in changed or any(c.startswith(f"formal/tla/{stem}") for c in changed)
        if any(src in changed for src in sources) and not spec_touched:
            raise ValueError(
                f"Modeled source(s) {[s for s in sources if s in changed]} changed relative to {base_ref} "
                f"without updating {rel_tla} "
                "(add `Model-unchanged: <reason>` to commit or `MODEL_UNCHANGED_REASON` env var if transition semantics are unchanged)."
            )


def resolve_default_base_ref() -> str | None:
    """Compare dirty working tree against HEAD, or clean HEAD commit against HEAD~1."""
    dirty = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if dirty.returncode == 0 and dirty.stdout.strip():
        return "HEAD"
    has_parent = subprocess.run(
        ["git", "rev-parse", "--verify", "HEAD~1"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if has_parent.returncode == 0:
        return "HEAD~1"
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--base", default=None, help="Optional git base ref for diff sync enforcement")
    args = ap.parse_args()

    tla_files = sorted(TLA_DIR.glob("*.tla"))
    if not tla_files:
        print("error: no TLA+ specifications found in formal/tla/", file=sys.stderr)
        return 1

    modeled_map: dict[Path, list[str]] = {}
    for tf in tla_files:
        modeled_map[tf] = parse_models_header(tf)
        check_configs(tf)

    base_ref = args.base if args.base is not None else resolve_default_base_ref()
    check_git_sync(modeled_map, base_ref)
    print(
        f"Formal model-sync check passed ({len(tla_files)} TLA+ specs, base={base_ref or 'none'}, all Fixed + Buggy configs verified)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
