#!/usr/bin/env python3
"""individuator_admission — admit a service account to the root Individuator's
own `admitted_accounts` list, and undo that on rollback.

Shared by `bin/migrate-library-account` (for `_library`) and
`bin/migrate-bosun-files` (for `_bosun`), so the checks and writes that admit
an account to the Individuator exist once rather than twice — each caller
passes its own `account` name and its own `report` prefix; nothing here
assumes which account it is admitting.
"""

from __future__ import annotations

import errno
import json
import os
import stat
import subprocess
from pathlib import Path

FILE_OPEN = os.O_RDONLY | os.O_NOFOLLOW

# Where the root Individuator daemon reads its own admission list from, at
# startup only. A constant, not a CLI flag: a test overrides it by passing
# `path` to `admit_account_to_individuator`/`write_individuator_config`
# directly.
INDIVIDUATOR_CONFIG_PATH = Path("/etc/individuator/config.json")
# `launchctl kickstart -k`'s own target for the root Individuator daemon.
INDIVIDUATOR_LAUNCHD_TARGET = "system/com.convivy.individuator"


class Refused(Exception):
    """Something the operator has to decide about. Never a stack trace."""


def _load_individuator_config(path: Path) -> tuple[dict, bytes]:
    """`path`'s own parsed JSON object and its raw bytes, after refusing a
    symlink, anything that is not a regular file, or anything not owned
    by root — the root Individuator daemon's own loader trusts this
    file's ownership, so this holds it to the same bar before touching it.

    Opened once with `O_NOFOLLOW` and checked by `fstat` on that same fd,
    never by a path-based `lstat` followed by a separate path read: the
    two would otherwise leave a gap between the check and the open for
    `path` to be swapped in between.

    Refuses, naming agent-platform's own install-individuator, when the
    file is absent, or carries only the older `operator_uid` field with
    no `admitted_accounts` list — never creating or converting either
    shape.
    """
    try:
        fd = os.open(str(path), FILE_OPEN)
    except FileNotFoundError as exc:
        raise Refused(
            f"refusing — {path} does not exist. Install the Individuator first "
            f"(agent-platform's install-individuator). Nothing was changed.") from exc
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Refused(f"refusing — {path} is a symlink, not a regular file. Nothing was changed.") from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(f"refusing — {path} is not a regular file. Nothing was changed.")
        if info.st_uid != 0:
            raise Refused(f"refusing — {path} is not owned by root. Nothing was changed.")
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read()
    finally:
        os.close(fd)
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("admitted_accounts"), list):
        raise Refused(
            f"refusing — {path} has no admitted_accounts list (it carries only the older "
            f"operator_uid field, or something else). Install the Individuator first "
            f"(agent-platform's install-individuator). Nothing was changed.")
    return data, raw


def individuator_already_admitted(entries: list, uid: int, account: str) -> bool:
    """Whether `entries` (an `admitted_accounts` list) already has an
    entry naming both `uid` and `account` — an idempotent rerun."""
    return any(isinstance(e, dict) and e.get("uid") == uid and e.get("account") == account
               for e in entries)


def individuator_admission_conflict(entries: list, uid: int, account: str) -> str | None:
    """Why admitting (`uid`, `account`) conflicts with an entry already in
    `entries`, or `None` when it does not. The Individuator's own loader
    refuses a repeated uid or a repeated account name across entries, and
    the daemon then will not start, so this is checked before anything is
    written."""
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        same_uid = entry.get("uid") == uid
        same_account = entry.get("account") == account
        if same_uid and not same_account:
            return f"uid {uid} is already admitted as {entry.get('account')!r}, not {account!r}"
        if same_account and not same_uid:
            return f"{account!r} is already admitted with uid {entry.get('uid')}, not {uid}"
    return None


def _atomic_write_root_bytes(path: Path, payload: bytes, uid: int, gid: int) -> None:
    """Write `payload` to `path` atomically: a temp file in the same
    directory, mode 0600, owned by `(uid, gid)` — root in ordinary use —
    then rename over the original. The loader requires root ownership."""
    tmp = path.parent / f".{path.name}.tmp-{os.getpid()}"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, payload)
        os.fchown(fd, uid, gid)
        os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    os.rename(tmp, path)


def write_individuator_config(data: dict, path: Path | None = None,
                              uid: int = 0, gid: int = 0) -> None:
    """Write `path` (`INDIVIDUATOR_CONFIG_PATH` when not given, resolved
    lazily — see `kickstart_individuator`) atomically as `data`'s own
    JSON, owned by `(uid, gid)` — root in ordinary use. `uid`/`gid` default
    to root and are overridden only so a test can write and own the file
    as itself, the same seam `write_operator_marker` already uses."""
    path = path or INDIVIDUATOR_CONFIG_PATH
    _atomic_write_root_bytes(path, json.dumps(data).encode("utf-8"), uid, gid)


def kickstart_individuator(run=None) -> None:
    """Restart the root Individuator daemon so it reloads config.json.
    Empties its own in-memory card table — callers only run this where
    the migration already has the account stopped and no carded run is
    expected.

    `run` is resolved against `subprocess.run` lazily, at call time,
    rather than bound as a default when this module loads: a caller that
    monkeypatches `subprocess.run` on this module (or on a sibling that
    imported the same `subprocess` module) after import still reaches it,
    the same seam `bin/migrate-bosun-files`'s own tests already rely on
    for every other shelled-out call in that file.
    """
    run = run or subprocess.run
    run(["launchctl", "kickstart", "-k", INDIVIDUATOR_LAUNCHD_TARGET],
        capture_output=True, check=False)


def admit_account_to_individuator(account_uid: int, platform: str, *, account: str,
                                  path: Path | None = None,
                                  owner_uid: int = 0, owner_gid: int = 0,
                                  run=None, report=print) -> bytes | None:
    """Admit `account` (uid `account_uid`) to the root Individuator's own
    config at `path`, so it can mint its per-repository GitHub read token
    through the Individuator, then restart the daemon so it reloads the
    new config.

    Returns the file's own original bytes, for a caller's own rollback via
    `restore_individuator_config`, or `None` when nothing was written: the
    Individuator is macOS-only today, so this is a no-op on any other
    platform, and admitting an account already admitted is idempotent —
    it neither writes nor restarts.

    Refuses, changing nothing, on a conflicting uid or account name
    already admitted under a different one, or on whatever
    `_load_individuator_config` itself refuses (`path` missing, a
    symlink, not a regular file, not owned by root, or carrying only the
    older `operator_uid` field).

    The write lands before the kickstart that reloads it — the last thing
    this does before returning. If that kickstart itself raises (a spawn
    failure, never a non-zero exit, which `run`'s own `check=False`
    already swallows), the write has already happened but this never
    reaches its own `return original`; the caller still needs the
    original bytes to roll the write back, so they are carried on the
    exception itself, as `individuator_original`, rather than lost with
    this call's own unfinished return.
    """
    if platform != "macos":
        report(f"individuator_admission: the Individuator is macOS-only today — not admitting "
               f"{account} to it on {platform}")
        return None

    path = path or INDIVIDUATOR_CONFIG_PATH
    data, original = _load_individuator_config(path)
    entries = data["admitted_accounts"]

    if individuator_already_admitted(entries, account_uid, account):
        report(f"individuator_admission: {account} (uid {account_uid}) is already admitted to "
               f"the Individuator at {path}; not restarting it")
        return None

    conflict = individuator_admission_conflict(entries, account_uid, account)
    if conflict:
        raise Refused(f"refusing — {conflict} in {path}. Nothing was changed.")

    entries.append({"uid": account_uid, "account": account})
    write_individuator_config(data, path, owner_uid, owner_gid)
    try:
        kickstart_individuator(run=run)
    except Exception as exc:
        exc.individuator_original = original
        raise
    report(f"individuator_admission: admitted {account} (uid {account_uid}) to the "
           f"Individuator's root config at {path} and restarted it — its in-memory card table "
           f"is now empty; run this only where the migration already has the account stopped "
           f"and no carded run is expected")
    return original


def admission_pending(account_uid: int, account: str, platform: str,
                      path: Path | None = None) -> bool:
    """Whether admitting `account` (uid `account_uid`) to the Individuator
    at `path` (`INDIVIDUATOR_CONFIG_PATH` when not given) is still to do —
    for a `--check`/`--dry-run`/`--status` report that writes nothing.

    False on a platform where the Individuator does not exist yet. True
    when the config cannot be read at all (`install-individuator` has not
    run yet) — a real run names that refusal itself, by `admit_account_
    to_individuator`'s own `_load_individuator_config`.
    """
    if platform != "macos":
        return False
    path = path or INDIVIDUATOR_CONFIG_PATH
    try:
        data, _raw = _load_individuator_config(path)
    except Refused:
        return True
    return not individuator_already_admitted(data["admitted_accounts"], account_uid, account)


def individuator_installed(platform: str, path: Path | None = None) -> bool:
    """Whether the root Individuator is installed on this machine: its own
    config at `path` (`INDIVIDUATOR_CONFIG_PATH` when not given) exists
    and reads as its own root-owned JSON object, the same test
    `admit_account_to_individuator`'s own `_load_individuator_config`
    makes before admitting an account.

    False on a platform where the Individuator does not exist yet, when
    its config has not been installed (`install-individuator` has not
    run), or when this process cannot read a root-only config — a caller
    without root (a dry run or a `--status` report) gets False rather
    than a `PermissionError`, the same "cannot tell, so render as
    declared" a caller like `install-jobs` already falls back to for a
    knowledge checkout it cannot read as the right account either.
    """
    if platform != "macos":
        return False
    path = path or INDIVIDUATOR_CONFIG_PATH
    try:
        _load_individuator_config(path)
    except (Refused, OSError):
        return False
    return True


def remove_account_from_individuator(account_uid: int, platform: str, *, account: str,
                                     path: Path | None = None,
                                     owner_uid: int = 0, owner_gid: int = 0,
                                     run=None, report=print) -> bool:
    """Remove `account` (uid `account_uid`) from the root Individuator's
    own config at `path`, if it is there, and restart the daemon so it
    reloads the change — the reverse of `admit_account_to_individuator`,
    for an uninstaller.

    Returns whether an entry was actually removed. A no-op, returning
    `False` rather than raising, on a platform where the Individuator
    does not exist, or on whatever `_load_individuator_config` itself
    would refuse (`path` missing, a symlink, not a regular file, not
    owned by root, or carrying only the older `operator_uid` field): an
    uninstall's own best-effort cleanup, which never blocks removing the
    rest of an account over the Individuator's own config being in a
    state this did not expect.
    """
    if platform != "macos":
        return False
    path = path or INDIVIDUATOR_CONFIG_PATH
    try:
        data, _original = _load_individuator_config(path)
    except Refused:
        return False
    entries = data["admitted_accounts"]
    kept = [e for e in entries
           if not (isinstance(e, dict) and e.get("uid") == account_uid and e.get("account") == account)]
    if len(kept) == len(entries):
        return False
    data["admitted_accounts"] = kept
    write_individuator_config(data, path, owner_uid, owner_gid)
    kickstart_individuator(run=run)
    report(f"individuator_admission: removed {account} (uid {account_uid}) from the "
           f"Individuator's root config at {path} and restarted it")
    return True


def restore_individuator_config(original: bytes, path: Path | None = None,
                                uid: int = 0, gid: int = 0, run=None) -> None:
    """Undo `admit_account_to_individuator`: write `original` — the
    file's own bytes from just before that call — back to `path`
    (`INDIVIDUATOR_CONFIG_PATH` when not given) atomically, and restart
    the daemon again so it reloads them. Called by a migration's own
    rollback when it fails after admission already ran."""
    path = path or INDIVIDUATOR_CONFIG_PATH
    _atomic_write_root_bytes(path, original, uid, gid)
    kickstart_individuator(run=run)
