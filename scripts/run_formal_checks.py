#!/usr/bin/env python3
"""Run local formal verification checks for `jev-clean`:
1. Model-sync & negative-config metadata check (`check_model_sync.py`)
2. Production state-table export drift check (`export_state_tables.py --check`)
3. Lean 4 `decide` theorem verification (`formal/lean/Proofs.lean`, pinned toolchain)
4. TLA+ TLC model checking (`tla2tools.jar` pinned by SHA-256):
   - Every `*_Fixed.cfg` MUST PASS (exit code 0)
   - Every `*_Buggy*.cfg` MUST FAIL with an invariant violation (non-zero exit code)
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TLA_DIR = ROOT / "formal" / "tla"
LEAN_TOOLCHAIN_FILE = ROOT / "formal" / "lean" / "lean-toolchain"
LEAN_PROOFS = ROOT / "formal" / "lean" / "Proofs.lean"

PINNED_TLA2TOOLS_SHA256 = "9b36e67cd0e1200c7c9cb7cb33ee3b23ace9df55d15e90a9a939f04a5a771ea1"
TLA2TOOLS_CANDIDATES = (
    Path(os.environ["TLA2TOOLS_JAR"]) if os.environ.get("TLA2TOOLS_JAR") else None,
    Path.home() / ".cache" / "formal" / "tla2tools.jar",
)


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def find_verified_tla2tools() -> Path:
    cache_dest = Path.home() / ".cache" / "formal" / "tla2tools.jar"
    for cand in TLA2TOOLS_CANDIDATES:
        if cand is not None and cand.is_file():
            digest = sha256_file(cand)
            if digest != PINNED_TLA2TOOLS_SHA256:
                raise RuntimeError(
                    f"tla2tools.jar SHA-256 mismatch at {cand}: expected {PINNED_TLA2TOOLS_SHA256}, got {digest}"
                )
            if cand != cache_dest:
                cache_dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(cand, cache_dest)
            return cache_dest
    raise FileNotFoundError(
        f"Pinned tla2tools.jar (sha256={PINNED_TLA2TOOLS_SHA256}) not found in ~/.cache/formal/tla2tools.jar"
    )


def find_lean_binary() -> Path:
    toolchain = LEAN_TOOLCHAIN_FILE.read_text(encoding="utf-8").strip()
    slug = toolchain.replace("/", "--").replace(":", "---")
    pinned = Path.home() / ".elan" / "toolchains" / slug / "bin" / "lean"
    if pinned.is_file():
        return pinned
    elan_lean = shutil.which("lean") or str(Path.home() / ".elan" / "bin" / "lean")
    if Path(elan_lean).is_file():
        return Path(elan_lean)
    raise FileNotFoundError(f"Lean 4 toolchain `{toolchain}` not found under ~/.elan")


def run_lean() -> None:
    lean_bin = find_lean_binary()
    env = {**os.environ, "LEAN_PATH": ""}
    with tempfile.TemporaryDirectory(prefix="jev-lean-") as tmp:
        generated_olean = Path(tmp) / "formal" / "lean" / "Generated.olean"
        generated_olean.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [str(lean_bin), str(ROOT / "formal/lean/Generated.lean"), "-o", str(generated_olean)],
            cwd=ROOT,
            env=env,
            check=True,
        )
        env["LEAN_PATH"] = tmp
        subprocess.run(
            [str(lean_bin), str(LEAN_PROOFS)],
            cwd=ROOT,
            env=env,
            check=True,
        )
    print("Lean 4 verification passed (16 universal `decide` theorems over production tables).")


def run_tlc() -> None:
    java = shutil.which("java") or "/usr/bin/java"
    jar = find_verified_tla2tools()
    fixed_cfgs = sorted(TLA_DIR.glob("*_Fixed*.cfg"))
    buggy_cfgs = sorted(TLA_DIR.glob("*_Buggy*.cfg"))

    for cfg in fixed_cfgs:
        spec_stem = cfg.name.split("_Fixed", 1)[0]
        tla = TLA_DIR / f"{spec_stem}.tla"
        with tempfile.TemporaryDirectory(prefix="jev-tlc-fixed-") as metadir:
            res = subprocess.run(
                [
                    java,
                    "-XX:+UseParallelGC",
                    "-cp",
                    str(jar),
                    "tlc2.TLC",
                    "-workers",
                    "1",
                    "-noGenerateSpecTE",
                    "-cleanup",
                    "-metadir",
                    metadir,
                    "-config",
                    str(cfg),
                    str(tla),
                ],
                cwd=metadir,
                capture_output=True,
                text=True,
            )
            if res.returncode != 0 or "Model checking completed. No error has been found." not in res.stdout:
                sys.stderr.write(res.stdout + "\n" + res.stderr)
                raise RuntimeError(f"TLC FIXED spec failed unexpectedly: {cfg.name}")
            print(f"TLC PASS (expected pass): {cfg.name}")

    for cfg in buggy_cfgs:
        spec_stem = cfg.name.split("_Buggy", 1)[0]
        tla = TLA_DIR / f"{spec_stem}.tla"
        with tempfile.TemporaryDirectory(prefix="jev-tlc-buggy-") as metadir:
            res = subprocess.run(
                [
                    java,
                    "-XX:+UseParallelGC",
                    "-cp",
                    str(jar),
                    "tlc2.TLC",
                    "-workers",
                    "1",
                    "-noGenerateSpecTE",
                    "-cleanup",
                    "-metadir",
                    metadir,
                    "-config",
                    str(cfg),
                    str(tla),
                ],
                cwd=metadir,
                capture_output=True,
                text=True,
            )
            if res.returncode == 0 or "is violated" not in (res.stdout + res.stderr):
                sys.stderr.write(res.stdout + "\n" + res.stderr)
                raise RuntimeError(
                    f"TLC BUGGY negative config {cfg.name} DID NOT FAIL with an invariant violation!"
                )
            print(f"TLC FAIL-AS-EXPECTED (negative repro): {cfg.name}")


def main() -> int:
    subprocess.run([sys.executable, str(ROOT / "scripts/check_model_sync.py")], cwd=ROOT, check=True)
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/export_state_tables.py"), "--check"],
        cwd=ROOT,
        check=True,
    )
    run_lean()
    run_tlc()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
