"""Owner-native cleanup observations: no deletion or model answer here.

Detect exact installed tools/cache paths and published command semantics. These
are model INPUTS, not permission gates; unsupported detection is absence of facts.
No automatic package installation, force flags, corepack network or cleanup calls.
"""

import os
import re
import shutil
import subprocess
from pathlib import Path, PurePath
from typing import Any

from jev_clean.infrastructure.operator import as_operator, operator_home
from jev_clean.infrastructure.scanner import no_symlink_ancestors

# Typed owner interfaces, not folder classification/approval rules. Detection,
# documented semantics and argv share one definition used at scan/apply/staging.
OWNER_INTERFACES: dict[str, dict[str, Any]] = {
    "uv": {
        "binary": "uv",
        "path": ["cache", "dir"],
        "help": ["cache", "prune", "--help"],
        "phrase": (
            "Prune all unreachable objects from the cache",
            "Prune dangling cache entries and cached environments",
        ),
        # Installed tools and managed Pythons live in uv's own stores too.
        "managed": [["tool", "dir"], ["python", "dir"]],
        "action": ["cache", "prune"],
        "source": "https://docs.astral.sh/uv/concepts/cache/",
        "effect": "removes only unused generated objects with owner-managed cache locking; required projects are not the target",
    },
    "pnpm": {
        "binary": "pnpm",
        "path": ["store", "path"],
        "help": ["store", "--help"],
        "phrase": "Removes unreferenced",
        "action": ["store", "prune"],
        "source": "https://pnpm.io/cli/store",
        "effect": "removes unreferenced package objects; no force mode or alien directory removal; project source is not targeted",
    },
    "npm": {
        "binary": "npm",
        "path": ["config", "get", "cache"],
        "help": ["cache", "--help"],
        "phrase": "npm cache verify",
        "action": ["cache", "verify"],
        "source": "https://docs.npmjs.com/cli/commands/npm-cache/",
        "effect": "verifies cache integrity and garbage-collects unneeded cache data; does not force-clean the entire cache or alter source projects",
    },
    "pip": {
        "binary": "pip3",
        "path": ["cache", "dir"],
        "help": ["cache", "--help"],
        "phrase": "- purge: Remove all items from the cache.",
        "action": ["cache", "purge"],
        "source": "https://pip.pypa.io/en/stable/cli/pip_cache/",
        "effect": "clears generated wheel/download cache items, not installed environments or source projects; cached packages will need fetching or rebuilding later",
    },
    "go": {
        "binary": "go",
        "path": ["env", "GOCACHE"],
        "help": ["help", "clean"],
        "phrase": "-cache flag causes clean to remove the entire go build cache",
        "action": ["clean", "-cache"],
        "source": "https://pkg.go.dev/cmd/go#hdr-Remove_object_files_and_cached_files",
        "effect": "clears only generated Go build-cache artifacts, not module download cache or source projects; future builds recompile necessary objects",
    },
    "brew": {
        "binary": "brew",
        "path": ["--cache"],
        "help": ["cleanup", "--help"],
        "phrase": "Remove stale lock files and outdated downloads for all formulae and casks",
        "action": ["cleanup"],
        "active_processes": ("brew", "brew.rb"),
        "source": "https://docs.brew.sh/Manpage#cleanup-options-formulacask-",
        "effect": "removes stale lock files, outdated downloads and old versions of installed formulae and casks without removing active installations or source projects",
    },
    "simctl": {
        "binary": "xcrun",
        "home_path": "Library/Developer/CoreSimulator/Devices",
        "help": ["simctl", "help", "delete"],
        "phrase": "Specifying unavailable will delete devices that are not supported by the current Xcode SDK.",
        "action": ["simctl", "delete", "unavailable"],
        "active_processes": ("Simulator", "launchd_sim", "xcodebuild", "simctl"),
        "source": "https://developer.apple.com/documentation/xcode/running-your-app-in-simulator-or-on-a-device",
        "effect": "deletes only simulator devices whose OS runtime is no longer supported by the current Xcode SDK; available simulator devices and their app data are untouched",
    },
}

# Toolchain homes with no safe global non-force CLI prune subcommand, protected from Trash.
PROTECTED_TOOLCHAIN_HOMES: dict[str, dict[str, str]] = {
    "cargo": {"binary": "cargo", "env": "CARGO_HOME", "default_rel": ".cargo"},
    "gradle": {"binary": "gradle", "env": "GRADLE_USER_HOME", "default_rel": ".gradle"},
}


def action_label(owner):
    interface = OWNER_INTERFACES.get(owner)
    if not interface:
        return f"{owner} owner cleanup"
    prefix = interface["binary"] if interface["action"][:1] == [owner] else owner
    return f"{prefix} {' '.join(interface['action'])}"


def readonly_run(argv):
    env = {**os.environ, "COREPACK_ENABLE_NETWORK": "0", "COREPACK_ENABLE_DOWNLOAD_PROMPT": "0"}
    cmd = list(argv)
    try:
        if cmd and cmd[0] != "/bin/ps" and os.geteuid() == 0:
            cmd = as_operator(cmd)
        result = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=5, env=env)
        return result.returncode, result.stdout, result.stderr
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return 1, "", "owner tool unavailable"


def process_conflict(name, text, *, current_pid):
    records = {}
    for line in text.splitlines():
        parts = line.strip().split(None, 3)
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            records[int(parts[0])] = (int(parts[1]), parts[2], parts[3])
    ignored = set()
    pid = current_pid
    while pid in records and pid not in ignored:
        ignored.add(pid)
        pid = records[pid][0]
    interface = OWNER_INTERFACES.get(name, {})
    names = tuple(interface.get("active_processes", (name,)))
    return any(
        pid not in ignored
        and any(
            Path(comm).name == proc or re.search(rf"/{re.escape(proc)}(?:\.cjs)?(?:\s|$)", args)
            for proc in names
        )
        for pid, (_, comm, args) in records.items()
    )


def active_owner(name):
    """Report unknown if process visibility fails; no in-use facts fabricated."""
    result = readonly_run(["/bin/ps", "-axo", "pid,ppid,comm,args"])
    if result[0]:
        return None
    return process_conflict(name, result[1], current_pid=os.getpid())


def installed_owners(executables=None):
    executables = (
        {name: shutil.which(spec["binary"]) for name, spec in OWNER_INTERFACES.items()}
        if executables is None
        else executables
    )
    return {name: exe for name, exe in executables.items() if exe and name in OWNER_INTERFACES}


def installed_toolchains(executables=None):
    executables = (
        {name: shutil.which(spec["binary"]) for name, spec in PROTECTED_TOOLCHAIN_HOMES.items()}
        if executables is None
        else executables
    )
    return {name: exe for name, exe in executables.items() if exe and name in PROTECTED_TOOLCHAIN_HOMES}


def _valid_store_dir(path: Path) -> Path | None:
    if (
        not path.is_absolute()
        or ".." in path.parts
        or not path.is_dir()
        or path.is_symlink()
        or not no_symlink_ancestors(path)
    ):
        return None
    return path


def _resolve_toolchain_home(raw_env: str, base_home: Path, default_rel: str) -> Path | None:
    """Resolve a toolchain home safely; never block `/` or `HOME`, and fall back on unusable env values."""
    disallowed = {Path("/"), base_home}
    try:
        disallowed.add(base_home.resolve())
    except OSError:
        pass
    if raw_env:
        expanded = (
            base_home / raw_env[2:]
            if raw_env.startswith("~/")
            else base_home
            if raw_env == "~"
            else Path(raw_env)
        )
        if expanded.is_absolute() and ".." not in expanded.parts:
            candidate = _valid_store_dir(expanded)
            if candidate is None and expanded.is_dir() and not expanded.is_symlink():
                try:
                    resolved = expanded.resolve(strict=True)
                except OSError:
                    resolved = None
                if resolved is not None:
                    candidate = _valid_store_dir(resolved)
            if candidate is not None and candidate not in disallowed:
                return candidate
    fallback = _valid_store_dir(base_home / default_rel)
    return fallback if fallback is not None and fallback not in disallowed else None


def store_path(run, argv):
    """The owner's own answer to "where is your store?", or None when it gives no usable answer."""
    code, text, error = run(argv)
    path = Path(text.strip())
    if code or error.strip():
        return None
    return _valid_store_dir(path)


def _primary_store_path(interface: dict[str, Any], executable: str, run, base_home: Path) -> Path | None:
    if "path" in interface:
        return store_path(run, [executable, *interface["path"]])
    home_rel = interface.get("home_path")
    if isinstance(home_rel, str):
        return _valid_store_dir(base_home / home_rel)
    return None


def _phrase_matches(phrase: str | tuple[str, ...], helptext: str) -> bool:
    normalized_help = " ".join(helptext.lower().split())
    phrases = (phrase,) if isinstance(phrase, str) else phrase
    return any(" ".join(p.lower().split()) in normalized_help for p in phrases)


def managed_stores(
    executables=None, *, run=readonly_run, skip_primary: set[str] | None = None, home: Path | None = None
):
    """Every store an installed owner reports. Protection never depends on its help wording."""
    base_home = operator_home() if home is None else home
    found: list[Path] = []
    skipped = skip_primary or set()
    for name, executable in installed_owners(executables).items():
        interface = OWNER_INTERFACES[name]
        if name not in skipped:
            primary = _primary_store_path(interface, executable, run, base_home)
            if primary is not None:
                found.append(primary)
        for query in interface.get("managed", []):
            path = store_path(run, [executable, *query])
            if path is not None:
                found.append(path)
    for name in installed_toolchains(executables):
        spec = PROTECTED_TOOLCHAIN_HOMES[name]
        raw_env = os.environ.get(spec["env"], "").strip()
        valid = _resolve_toolchain_home(raw_env, base_home, spec["default_rel"])
        if valid is not None:
            found.append(valid)
    return found


_DEFAULT_MANAGED_STORES = managed_stores


def protected_stores(observations, *, home: Path | None = None):
    """Stores no Trash move may enter, contain or sit inside."""
    observed_owners = {o["owner"] for o in observations if "owner" in o and "path" in o}
    extra = (
        managed_stores(skip_primary=observed_owners, home=home)
        if managed_stores is _DEFAULT_MANAGED_STORES
        else managed_stores()
    )
    return sorted({PurePath(o["path"]) for o in observations} | {PurePath(p) for p in extra})


def owner_observations(executables=None, *, run=readonly_run, active=active_owner, home: Path | None = None):
    """Owner-native operations offered to the model; the help phrase gates only this offer."""
    base_home = operator_home() if home is None else home
    out = []
    owners = installed_owners(executables)
    ps_snapshot: tuple[int, str, str] | None = None
    if owners and active is active_owner:
        ps_snapshot = readonly_run(["/bin/ps", "-axo", "pid,ppid,comm,args"])

    def resolve_active(name: str) -> bool | None:
        if ps_snapshot is not None:
            if ps_snapshot[0]:
                return None
            return process_conflict(name, ps_snapshot[1], current_pid=os.getpid())
        return active(name)

    for name, executable in owners.items():
        interface = OWNER_INTERFACES[name]
        help_cmd = [executable, *interface["help"]]
        path = _primary_store_path(interface, executable, run, base_home)
        if path is None:
            continue
        code, helptext, help_err = run(help_cmd)
        if code or not _phrase_matches(interface["phrase"], f"{helptext}\n{help_err}"):
            continue
        use = resolve_active(name)
        activity = (
            "An active owner-tool process is observed; current cleanup conflict/needed objects require investigation."
            if use is True
            else "No active owner-tool process is observed. This is a point-in-time observation."
            if use is False
            else "Active owner-tool process use is unknown."
        )
        executable = str(Path(executable).resolve())
        argv = [executable, *interface["action"]]
        if name in ("uv", "pnpm"):
            state = (
                f"Observed operation: {name} owner-native cache/store prune without force. This is the installed storage owner's supported command, NOT whole-directory deletion. "
                "The tool's own path-discovery command identifies the exact current storage. The command selects only unused or unreferenced regenerable objects and coordinates with its owner storage locks; required projects and unique user work are not targeted. "
                f"{activity} This proposed operation targets no-longer-needed generated entries, not the entire resource. Exact removed bytes are unknown in advance; allocation is only an upper bound."
            )
        else:
            state = (
                f"Observed operation: {name} documented owner-native cache cleanup without force. This is the installed storage owner's supported command, NOT arbitrary whole-directory deletion. "
                f"The tool's own path-discovery command identifies the exact current storage. Published operation: {interface['effect']}. "
                f"{activity} This proposed operation targets owner-managed generated cache data, not unique user work. Exact removed bytes are unknown in advance; allocation is only an upper bound."
            )
        out.append(
            {
                "owner": name,
                "path": str(path),
                "argv": argv,
                "operation": "owner_prune",
                "state": state,
                "active": use,
                "contract_source": interface["source"],
                "display_action": " ".join(interface["action"]),
            }
        )
    return out


_DEFAULT_OWNER_OBSERVATIONS = owner_observations


def observe_owners(*, home: Path | None = None):
    """Single helper that forwards `home` unless tests monkeypatched `owner_observations` with a 0-arg double."""
    return (
        owner_observations(home=home)
        if owner_observations is _DEFAULT_OWNER_OBSERVATIONS
        else owner_observations()
    )
