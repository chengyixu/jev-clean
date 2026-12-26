"""Human CLI and noninteractive agent API; cleanup is never implicit."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import subprocess
import sys
from contextlib import nullcontext
from dataclasses import asdict
from pathlib import Path

from jev_clean.application.service import audit, execute_selection, load_plan, save_plan
from jev_clean.domain import engine
from jev_clean.infrastructure import native
from jev_clean.infrastructure.model import verify_model_ready
from jev_clean.infrastructure.operator import operator_home
from jev_clean.infrastructure.run_lock import single_run
from jev_clean.infrastructure.trash import TrashStore
from jev_clean.infrastructure.update import check_update, installed_version


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="jev-clean · Nexora — evidence-first macOS System Data review")
    p.add_argument("--version", action="version", version=installed_version())
    p.add_argument(
        "--engine",
        choices=["rattle", "legacy"],
        default=None,
        help="Pure domain engine: 'rattle' (default AnTT-proved arm64-macos MH_DYLIB) or 'legacy' (pure Python)",
    )
    sub = p.add_subparsers(dest="command")
    for name in ["clean", "status", "tui"]:
        cmd = sub.add_parser(name, help=f"{name.title()} (read-only unless explicitly confirmed)")
        cmd.add_argument(
            "--demo",
            action="store_true",
            help="Synthetic file metadata with REAL mandatory model inference; no removal",
        )
        cmd.add_argument("--json", action="store_true", help="Private JSON, no interactive sudo prompts")
        cmd.add_argument(
            "--deep",
            action="store_true",
            help="Native sudo diagnostics; authenticate in terminal first for JSON",
        )
        cmd.add_argument(
            "--root",
            action="append",
            type=Path,
            help="Narrow model exploration to this read-only root (repeatable, JSON only)",
        )
        cmd.add_argument("--output", type=Path, help="Save a private JSON plan (valid for one hour)")
    cmd = sub.add_parser("apply", help="Stage explicitly selected plan files in Trash, revalidating each")
    cmd.add_argument("plan", type=Path)
    cmd.add_argument(
        "--ids", required=True, help="Comma-separated IDs from the reviewed JSON plan; no wildcard/all"
    )
    cmd.add_argument(
        "--confirm",
        help="After human authorization: TRASH for staged files, CLEAN for any irreversible owner prune",
    )
    sub.add_parser("history", help="JSON transaction history")
    cmd = sub.add_parser("restore", help="Restore a batch without overwriting source files")
    cmd.add_argument("batch")
    cmd.add_argument("--confirm", help="For agents after explicit human authorization: literal RESTORE")
    cmd = sub.add_parser("update", help="Check public GitHub releases; explicit confirmation to install")
    cmd.add_argument("--apply", action="store_true")
    cmd = sub.add_parser("completion", help="Print completion script; does not edit shell config")
    cmd.add_argument("shell", choices=["bash", "zsh", "fish"])
    doctor = sub.add_parser("doctor", help="Compatibility and permission diagnostics")
    doctor.add_argument(
        "--verify-model",
        action="store_true",
        help="Automatically provision pinned weights if missing, verify checksums and run real inference",
    )
    traces = sub.add_parser(
        "traces",
        help="Delete diagnostic files older than 7 days. Asks for your password once, then runs as root.",
    )
    traces.add_argument("--confirm", help="After human authorization: literal TRACES")
    return p


def confirm(word: str, supplied: str | None) -> None:
    if supplied == word:
        return
    if supplied is not None or not sys.stdin.isatty():
        raise ValueError(f"Explicit human authorization required: --confirm {word}")
    if input(f"Type {word} to confirm: ").strip() != word:
        raise ValueError("Cancelled")


def emit(value) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def dispatch(args: argparse.Namespace, home: Path) -> int:
    if args.command in (None, "tui", "clean", "status"):
        demo = getattr(args, "demo", False)
        json_mode = getattr(args, "json", False) or not sys.stdout.isatty()
        mode = args.command if args.command not in (None, "tui") else "status"
        if platform.system() != "Darwin" and not demo:
            raise ValueError("macOS required for real scans. Use --demo for a portable preview.")
        if json_mode:
            if getattr(args, "deep", False):
                code, _, _ = native.run(["/usr/bin/sudo", "-n", "-v"], 3)
                if code:
                    raise ValueError(
                        "Deep JSON needs prior terminal authentication: sudo -v. Passwords are never accepted here."
                    )
            report = audit(
                home,
                mode,
                demo=demo,
                roots=getattr(args, "root", None),
                deep=getattr(args, "deep", False),
                progress=lambda text: print(text, file=sys.stderr),
            )
            if getattr(args, "output", None):
                save_plan(args.output.absolute(), report)
            emit(report.to_dict())
        else:
            from jev_clean.ui.app import JevCleanApp

            JevCleanApp(
                home=home,
                demo=demo,
                initial=None if args.command in (None, "tui") else mode,
            ).run()
    elif args.command == "apply":
        items = load_plan(args.plan.absolute(), home)
        ids = set(args.ids.split(","))
        known = {i.id for i in items}
        if not ids or not ids <= known:
            raise ValueError("Unknown or empty selected IDs")
        selected = [i for i in items if i.id in ids]
        if not all(i.selectable for i in selected):
            raise ValueError("Selection lacks model-remove judgment or execution readiness; rescan/review")
        print(
            f"Apply {len(selected)} selected cleanup operations. Owner-native pruning is not reversible; Trash staging does not free space.",
            file=sys.stderr,
        )
        for item in selected:
            print(item.path, file=sys.stderr)
        confirm("CLEAN" if any(i.operation == "owner_prune" for i in selected) else "TRASH", args.confirm)
        result = execute_selection(selected, home=home)
        emit(asdict(result))
        return 1 if result.failed else 0
    elif args.command == "history":
        emit(TrashStore(home).history())
    elif args.command == "restore":
        confirm("RESTORE", args.confirm)
        restored = TrashStore(home).restore(args.batch)
        emit(asdict(restored))
        return 1 if restored.failed else 0
    elif args.command == "doctor":
        model_proof = (
            verify_model_ready()
            if args.verify_model
            else {
                "ready": None,
                "note": "Model is verified during installation and automatically prepared on first operation.",
            }
        )
        emit(
            {
                "version": installed_version(),
                "engine": engine.engine_diagnostics(),
                "model": model_proof,
                "platform": platform.system(),
                "arch": platform.machine(),
                "root": os.geteuid() == 0,
                "sudo_cached": native.run(["/usr/bin/sudo", "-n", "-v"], 3)[0] == 0,
                "lsof_available": native.open_files() is not None,
                "note": "sudo does not bypass Full Disk Access/TCC. No user cleanup performed; model verification may populate its local cache.",
            }
        )
    elif args.command == "update":
        info = check_update()
        emit(info)
        if args.apply:
            if not sys.stdin.isatty():
                raise ValueError("Update installation requires interactive terminal confirmation")
            print(
                f"Install reviewed public release from {info['url']} using uv tool install. The mandatory model runtime is included on arm64."
            )
            confirm("UPDATE", None)
            uv = shutil.which("uv")
            bootstrap_uv = home / ".local/share/jev-clean/installer/bin/uv"
            if not uv and bootstrap_uv.is_file() and os.access(bootstrap_uv, os.X_OK):
                uv = str(bootstrap_uv)
            if not uv:
                raise ValueError("Installer runtime missing; rerun the official jev-clean installer")
            spec = info["install_spec"]
            subprocess.run([uv, "tool", "install", "--force", spec], check=True)
            tool_dir = subprocess.run(
                [uv, "tool", "dir"], check=True, capture_output=True, text=True
            ).stdout.strip()
            verified = subprocess.run(
                [str(Path(tool_dir) / "jev-clean/bin/jev-clean"), "doctor", "--verify-model"],
                check=True,
                stdout=subprocess.PIPE,
                text=True,
            )
            proof = json.loads(verified.stdout)
            if proof.get("version") != info["latest"] or proof.get("model", {}).get("ready") is not True:
                raise RuntimeError("Update installed but model verification failed; not ready")
            emit({"updated": True, "ready": True, "version": info["latest"]})
            return 0
    elif args.command == "traces":
        from jev_clean.infrastructure.system_traces import delete_traces, discover_traces

        if os.geteuid() != 0:
            confirm("TRACES", getattr(args, "confirm", None))
            if not sys.stdin.isatty():
                raise ValueError("Type your password with `sudo jev-clean traces --confirm TRACES`")
            executable = shutil.which("jev-clean") or sys.argv[0]
            sudo_argv = ["/usr/bin/sudo", "--", executable]
            effective_engine = (
                (getattr(args, "engine", None) or os.environ.get("JEV_CLEAN_ENGINE") or "").strip().lower()
            )
            if effective_engine in ("rattle", "legacy"):
                sudo_argv.extend(["--engine", effective_engine])
            sudo_argv.extend(["traces", "--confirm", "TRACES"])
            os.execv("/usr/bin/sudo", sudo_argv)
        confirm("TRACES", getattr(args, "confirm", None))
        found = discover_traces()
        emit({"found": len(found), **delete_traces(found)})
    elif args.command == "completion":
        words = "clean status tui apply restore history update doctor completion traces"
        if args.shell == "bash":
            print(f"complete -W '{words}' jev-clean")
        elif args.shell == "zsh":
            print(f"#compdef jev-clean\n_arguments '1:command:({words})'")
        else:
            print(f"complete -c jev-clean -f -a '{words}'")
    return 0


def terminate_on_sigterm() -> None:
    """SIGTERM unwinds like Ctrl-C: scans stop their native readers and the run lock is released."""
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(128 + signum))


def main(argv: list[str] | None = None) -> int:
    terminate_on_sigterm()
    args = parser().parse_args(argv)
    try:
        chosen_engine = (args.engine or os.environ.get("JEV_CLEAN_ENGINE") or "").strip() or None
        if chosen_engine:
            engine.set_engine(chosen_engine)
        home = operator_home() if os.geteuid() == 0 and args.command != "traces" else Path.home()
        locked = args.command in (None, "tui", "clean", "status", "apply") or (
            args.command == "doctor" and args.verify_model
        )
        with single_run(home) if locked else nullcontext():
            return dispatch(args, home)
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130
    except Exception as error:
        print(f"jev-clean: {error}", file=sys.stderr)
        return 1


def main_legacy(argv: list[str] | None = None) -> int:
    """Preserved pure-Python v0.4.4 entry point (`jev-clean-legacy`)."""
    forwarded = ["--engine", "legacy", *(sys.argv[1:] if argv is None else argv)]
    return main(forwarded)
