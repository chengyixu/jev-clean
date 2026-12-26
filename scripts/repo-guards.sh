#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
python3 - <<'PY'
import ast, json, pathlib, platform, subprocess

root = pathlib.Path(".")
DOMAIN_ANY_BASELINE = 8  # Ratchet: cannot increase above v0.4.4 models.py baseline.
domain_any_count = 0

JOURNAL_OWNER = "src/jev_clean/domain/journal_state.py"
TUI_OWNER = "src/jev_clean/domain/tui_state.py"


def iter_target_nodes(target: ast.AST):
    """Yield every assignment lvalue leaf, recursing into tuple/list unpacking."""
    if isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            yield from iter_target_nodes(elt)
    elif isinstance(target, ast.Starred):
        yield from iter_target_nodes(target.value)
    else:
        yield target


def check_state_lvalue(t: ast.AST, rel: str, lineno: int) -> None:
    if (
        isinstance(t, ast.Subscript)
        and isinstance(t.slice, ast.Constant)
        and t.slice.value == "state"
        and rel != JOURNAL_OWNER
    ):
        raise SystemExit(
            f"Non-owner journal state mutation outside {JOURNAL_OWNER}: {rel}:{lineno}"
        )
    if isinstance(t, ast.Attribute) and t.attr == "stage" and rel != TUI_OWNER:
        raise SystemExit(
            f"Non-owner TUI `.stage` mutation outside {TUI_OWNER}: {rel}:{lineno}"
        )


for p in sorted((root / "src").rglob("*.py")):
    rel = p.as_posix()
    tree = ast.parse(p.read_text(encoding="utf-8"))

    # 1. Domain top-level constants must remain pure and environment-independent.
    if "domain" in p.parts:
        for top in tree.body:
            if isinstance(top, (ast.Assign, ast.AnnAssign)):
                for sub in ast.walk(top):
                    if isinstance(sub, ast.Attribute) and sub.attr in {"environ", "getenv"}:
                        raise SystemExit(
                            f"Impure env-dependent module constant in domain: {rel}:{top.lineno}"
                        )

    for n in ast.walk(tree):
        # 2. Forbidden shell / recursive delete / non-owner mutation calls.
        if isinstance(n, ast.Call):
            if any(
                k.arg == "shell" and isinstance(k.value, ast.Constant) and k.value.value is True
                for k in n.keywords
            ):
                raise SystemExit(f"Forbidden shell=True: {rel}:{n.lineno}")

            func_name = n.func.id if isinstance(n.func, ast.Name) else ""
            attr_name = n.func.attr if isinstance(n.func, ast.Attribute) else ""
            owner = (
                n.func.value.id
                if isinstance(n.func, ast.Attribute) and isinstance(n.func.value, ast.Name)
                else ""
            )

            if attr_name == "rmtree" or (owner == "os" and attr_name in {"system", "popen"}):
                raise SystemExit(f"Forbidden destructive/shell API: {rel}:{n.lineno}")

            if "ui" in p.parts and (
                (owner == "os" and attr_name in {"unlink", "remove", "rmdir"})
                or attr_name in {"unlink", "rmdir"}
            ):
                raise SystemExit(f"Forbidden direct filesystem deletion in UI layer: {rel}:{n.lineno}")

            # Guard dict `.update` / `.setdefault` / `.__setitem__` against non-owner `"state"` writes.
            if rel != JOURNAL_OWNER and attr_name in {"update", "setdefault", "__setitem__"}:
                if n.args and isinstance(n.args[0], ast.Constant) and n.args[0].value == "state":
                    raise SystemExit(
                        f"Non-owner journal state dict.{attr_name} outside {JOURNAL_OWNER}: {rel}:{n.lineno}"
                    )
                if any(k.arg == "state" for k in n.keywords):
                    raise SystemExit(
                        f"Non-owner journal state dict.{attr_name}(state=...) outside {JOURNAL_OWNER}: {rel}:{n.lineno}"
                    )
                for arg in n.args:
                    if isinstance(arg, ast.Dict):
                        for dk in arg.keys:
                            if isinstance(dk, ast.Constant) and dk.value == "state":
                                raise SystemExit(
                                    f"Non-owner journal state dict.{attr_name}({{'state': ...}}) outside {JOURNAL_OWNER}: {rel}:{n.lineno}"
                                )

            # Guard `setattr(..., "stage", ...)` and `replace(..., stage=...)` outside tui_state.py.
            if rel != TUI_OWNER:
                if func_name == "setattr" and len(n.args) >= 2:
                    if isinstance(n.args[1], ast.Constant) and n.args[1].value == "stage":
                        raise SystemExit(
                            f"Non-owner setattr(..., 'stage', ...) outside {TUI_OWNER}: {rel}:{n.lineno}"
                        )
                if (func_name == "replace" or attr_name == "replace") and any(
                    k.arg in {"stage", "request_gen", "mode", "expanding"} for k in n.keywords
                ):
                    raise SystemExit(
                        f"Non-owner dataclasses.replace on TuiSessionState fields outside {TUI_OWNER}: {rel}:{n.lineno}"
                    )

        # Guard raw dict literal `{"state": ...}` inside infrastructure/trash.py (must use new_pending_entry).
        if isinstance(n, ast.Dict) and rel == "src/jev_clean/infrastructure/trash.py":
            for dk in n.keys:
                if isinstance(dk, ast.Constant) and dk.value == "state":
                    raise SystemExit(
                        f"Non-owner raw journal entry dict literal {{'state': ...}} in {rel}:{n.lineno}"
                    )

        # 3. Single-owner state-write ratchets across Assign, AnnAssign, AugAssign, Delete.
        if isinstance(n, ast.Assign):
            for root_target in n.targets:
                for t in iter_target_nodes(root_target):
                    check_state_lvalue(t, rel, n.lineno)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign)):
            for t in iter_target_nodes(n.target):
                check_state_lvalue(t, rel, n.lineno)
        elif isinstance(n, ast.Delete):
            for root_target in n.targets:
                for t in iter_target_nodes(root_target):
                    check_state_lvalue(t, rel, n.lineno)

        # 4. Cross-layer import boundaries (resolving absolute, `from pkg import mod`, AND relative imports).
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            if isinstance(n, ast.Import):
                names = [a.name for a in n.names]
            else:
                if n.level and n.level > 0:
                    pkg_parts = list(p.relative_to(root / "src").parent.parts)
                    up = max(0, len(pkg_parts) - (n.level - 1))
                    anchor = ".".join(pkg_parts[:up])
                    if n.module:
                        base_mod = f"{anchor}.{n.module}" if anchor else n.module
                    else:
                        base_mod = anchor
                else:
                    base_mod = n.module or ""
                names = [base_mod] + [
                    f"{base_mod}.{a.name}" if base_mod else a.name for a in n.names
                ]
            if "domain" in p.parts and any(
                x.startswith(
                    (
                        "subprocess",
                        "textual",
                        "psutil",
                        "mlx",
                        "laya",
                        "jev_clean.infrastructure",
                        "jev_clean.application",
                        "jev_clean.ui",
                    )
                )
                for x in names
            ):
                raise SystemExit(f"Domain dependency violation: {rel}:{n.lineno}")
            if "ui" in p.parts and any(
                x.startswith(
                    (
                        "jev_clean.infrastructure.owner_execution",
                        "jev_clean.infrastructure.system_traces",
                        "jev_clean.infrastructure.disposal",
                    )
                )
                for x in names
            ):
                raise SystemExit(f"UI layer bypassing application service boundary: {rel}:{n.lineno}")

        # 5. Domain `Any` strict typing ratchet.
        if "domain" in p.parts and isinstance(n, ast.Name) and n.id == "Any":
            domain_any_count += 1

if domain_any_count > DOMAIN_ANY_BASELINE:
    raise SystemExit(
        f"Domain `Any` ratchet exceeded: {domain_any_count} > baseline {DOMAIN_ANY_BASELINE}"
    )

profile = json.loads((root / ".sectormap.json").read_text(encoding="utf-8"))
for sector in profile["sectors"]:
    assert (root / profile["src_base"] / sector["root"]).is_dir(), sector

for required in [
    "README.md",
    "SECURITY.md",
    "LICENSE",
    "skills/jev-clean/SKILL.md",
    "skills/jev-clean-verify/SKILL.md",
    "docs/RESEARCH.md",
    "rattle_core/src/main.rt",
    "rattle_core/proofs/Lib.antt",
    "formal/lean/Proofs.lean",
    "formal/tla/TrashJournalRecovery.tla",
    "formal/tla/TuiWorkerLifecycle.tla",
    "decisions-and-risks.md",
]:
    assert (root / required).is_file(), f"Missing required artifact: {required}"

if platform.system() == "Darwin" and platform.machine() == "arm64":
    dylib = root / "src/jev_clean/domain/_bin/libjev_clean_rattle.dylib"
    assert dylib.is_file(), f"Missing Rattle arm64-macos dylib: {dylib}"
    subprocess.run(["codesign", "-v", "-v", str(dylib)], check=True, capture_output=True)

print(
    f"Architecture/safety/state-owner guards passed "
    f"(domain Any={domain_any_count}/{DOMAIN_ANY_BASELINE}; local profile & dylib signature verified)"
)
PY
