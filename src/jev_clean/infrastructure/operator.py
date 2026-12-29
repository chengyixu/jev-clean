"""The account being cleaned. sudo supplies it; a bare root shell does not."""

from __future__ import annotations

import os
import pwd
from pathlib import Path


def operator_ids() -> tuple[int, int]:
    """Uid and gid of the files being cleaned. Under sudo this is not 0."""
    if os.geteuid() != 0:
        return os.getuid(), os.getgid()
    raw_uid = os.environ.get("SUDO_UID")
    raw_gid = os.environ.get("SUDO_GID")
    if not raw_uid or not raw_gid or raw_uid == "0":
        raise ValueError("Run sudo jev-clean from your user account. A root shell has no home to clean.")
    return int(raw_uid), int(raw_gid)


def operator_uid() -> int:
    return operator_ids()[0]


def operator_home() -> Path:
    """Home of the invoking user. Under sudo this is not /var/root."""
    if os.geteuid() != 0:
        return Path.home()
    name = os.environ.get("SUDO_USER") or ""
    if not name or name == "root":
        raise ValueError("Run sudo jev-clean from your user account. A root shell has no home to clean.")
    try:
        record = pwd.getpwnam(name)
    except KeyError as error:
        raise ValueError("SUDO_USER is not a local account") from error
    uid, _gid = operator_ids()
    if record.pw_uid != uid:
        raise ValueError("SUDO_USER does not match SUDO_UID")
    os.environ["HOME"] = record.pw_dir
    os.environ["USER"] = name
    os.environ["LOGNAME"] = name
    return Path(record.pw_dir)


def as_operator(argv: list[str]) -> list[str]:
    """Run an owner tool as the invoking user. Root would target /var/root or fail Homebrew root checks."""
    if os.geteuid() != 0:
        return argv
    user = os.environ.get("SUDO_USER") or ""
    if not user or user == "root":
        raise ValueError("Run sudo jev-clean from your user account. A root shell has no home to clean.")
    return ["/usr/bin/sudo", "-u", user, "-H", "--", *argv]


def hand_back(path: Path) -> None:
    """A file created while root belongs to the invoking user, so a later user run can open it."""
    if os.geteuid() != 0:
        return
    uid, gid = operator_ids()
    info = path.lstat()
    if info.st_uid == uid and info.st_gid == gid:
        return
    try:
        os.chown(path, uid, gid, follow_symlinks=False)
    except PermissionError:
        if path.lstat().st_uid != uid:
            raise
