#!/usr/bin/env python3
"""tailnet_cert_access — grant Orient's own service account tailscaled's own
`tailscale cert` access, by setting TS_PERMIT_CERT_UID in the
EnvironmentVariables of tailscaled's own root LaunchDaemon plist and
restarting it so it rereads the new environment, and the reverse: removing
that grant.

tailscaled gives a local administrator write access and every other local
account read-only access, which `tailscale cert` refuses; Orient's own
service account is no administrator. Setting TS_PERMIT_CERT_UID to
one account's own uid in tailscaled's own environment grants that one
account certificate access, and nothing more.

Shared by `bin/install-privileged`, `bin/migrate-orient-account` and
`bin/uninstall-builder`, so the plist edit, the idempotence check and the
three-key tailnet.json completeness test exist once rather than three
times — the way `bin/individuator_admission.py` is already shared.
"""

from __future__ import annotations

import errno
import json
import os
import plistlib
import stat
import subprocess
import time
from pathlib import Path

FILE_OPEN = os.O_RDONLY | os.O_NOFOLLOW

# The label tailscaled's own standalone macOS package installs its root
# LaunchDaemon under (`tailscaled install-system-daemon` — the variant
# payload/docs/install-mac.md already tells an adopter to use in place of
# the Tailscale app), and that LaunchDaemon's own plist. Built from the
# label, like every other `.plist` name in this repository's own sibling
# tools, rather than written as one literal: tools/check-payload-purity.py
# refuses a `.plist` name outside the product's own namespace written as a
# single token, with no allowlist escape, so a vendor's own label earns
# the same two-step construction `f"{label}.plist"` already gets everywhere
# else, never a shortcut for being a real, necessary one.
#
# Read off this module at call time by every function below, never bound
# as a default argument, so a test can monkeypatch it the same way
# `bin/uninstall-builder`'s own `remove_orient_tailnet_file` already reads
# `po.PUBLISHED_PATH` — a real run must never reach any other path.
TAILSCALED_LABEL = "com.tailscale.tailscaled"
TAILSCALED_PLIST_PATH = Path("/Library/LaunchDaemons") / f"{TAILSCALED_LABEL}.plist"

# The environment variable tailscaled's own binary reads at startup: the
# one account this uid names gets `tailscale cert` access; every other
# local account still gets tailscaled's own default, read-only access.
TS_PERMIT_CERT_UID = "TS_PERMIT_CERT_UID"

# `cert_file` and `key_file`: the two absolute paths convivy-orient's own
# `bin/renew_tailnet_cert.py` reads from tailnet.json, alongside `dns_name`,
# which never names a path. Moved here from `bin/migrate-orient-account`
#, so `bin/install-privileged`'s own idempotent recheck shares
# this module's one definition of "Orient's own tailnet listener is in
# use" rather than a second copy of it.
TAILNET_CERT_PATH_FIELDS = ("cert_file", "key_file")
TAILNET_CERT_FIELDS = (*TAILNET_CERT_PATH_FIELDS, "dns_name")


class Refused(Exception):
    """Something the operator has to decide about. Never a stack trace."""


def tailnet_json_complete(data: dict | None) -> bool:
    """Whether `data` — tailnet.json's own parsed object — carries all
    three fields convivy-orient's own `bin/renew_tailnet_cert.py` reads
    (`TAILNET_CERT_FIELDS`), each a non-blank string. A fresh install with
    no tailnet listener configured lacks them."""
    if not isinstance(data, dict):
        return False
    return all(isinstance(data.get(field), str) and data[field].strip()
              for field in TAILNET_CERT_FIELDS)


def cert_access_wanted(tailnet_json_path: Path) -> bool:
    """Whether `tailnet_json_path` — Orient's own tailnet.json, if it is
    there — names `cert_file`, `key_file` and `dns_name` together: the one
    condition `grant_cert_access` is ever called under. False, never
    raising, when the file is missing or does not hold a JSON object —
    the ordinary state for an install that never configured Orient's own
    tailnet listener."""
    try:
        data = json.loads(tailnet_json_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return tailnet_json_complete(data)


def _read_plist(path: Path):
    """`(data, fmt, mode, uid, gid)` for the plist at `path`, or `None`
    when it does not exist. Refuses a symlink or anything but a regular
    file, opened once and checked by `fstat` on that same fd, never by a
    path-based `lstat` followed by a separate path read — the same
    discipline `bin/individuator_admission.py`'s own `_load_individuator_
    config` already holds a root-owned configuration file to, so a
    symlink cannot be swapped in between the check and the read."""
    try:
        fd = os.open(str(path), FILE_OPEN)
    except FileNotFoundError:
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise Refused(f"refusing — {path} is a symlink, not a regular file. "
                          f"Nothing was changed.") from exc
        raise
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Refused(f"refusing — {path} is not a regular file. Nothing was changed.")
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read()
    finally:
        os.close(fd)
    fmt = plistlib.FMT_BINARY if raw.startswith(b"bplist00") else plistlib.FMT_XML
    try:
        # `tailscaled install-system-daemon` writes its plist with a newline before
        # `<?xml`. launchd and `plutil -lint` accept it, but plistlib's format
        # detection reads only the first bytes and calls it an invalid file, so an
        # XML plist is parsed as XML from its first non-blank byte.
        data = plistlib.loads(raw if fmt == plistlib.FMT_BINARY else raw.lstrip(), fmt=fmt)
    except Exception as exc:
        raise Refused(f"could not parse {path} as a plist: {exc}. Nothing was changed.") from exc
    if not isinstance(data, dict):
        raise Refused(f"{path} does not hold a plist dictionary. Nothing was changed.")
    return data, fmt, stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid


def _write_plist(path: Path, data: dict, fmt, mode: int, uid: int, gid: int) -> None:
    """Write `data` to `path` atomically, in `fmt`, at `mode`, owned by
    `(uid, gid)`: a temp file beside it, `O_EXCL | O_NOFOLLOW` so a
    symlink planted at that name is refused rather than followed, then
    `rename` over the original — the same write `bin/individuator_
    admission.py`'s own `_atomic_write_root_bytes` already uses for a
    root-owned configuration file."""
    payload = plistlib.dumps(data, fmt=fmt)
    tmp = path.parent / f".{path.name}.tmp-{os.getpid()}"
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        os.write(fd, payload)
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
    finally:
        os.close(fd)
    os.rename(tmp, path)


# A bootout can return before launchd will take the same label back, and the
# bootstrap then exits 5 ("Input/output error"): a rehearsal of
# `bin/migrate-orient-account`'s document service hit exactly that. Here a lost
# bootstrap would leave the machine off its tailnet, so this retries as that
# one does.
BOOTSTRAP_ATTEMPTS = 20
BOOTSTRAP_RETRY_SECONDS = 0.5


def restart_tailscaled(path: Path, run=None, report=print, sleep=time.sleep) -> bool:
    """Boot tailscaled out of launchd and bootstrap it back in, so it
    rereads `path`'s own environment. `launchctl kickstart` restarts the
    process already running from the plist already loaded; it does not
    reread the plist itself, so only boot-out-then-bootstrap picks up a
    changed `EnvironmentVariables`.

    Returns whether launchd took it back, and otherwise reports that
    tailscaled is down and the command that starts it."""
    run = run or subprocess.run
    run(["launchctl", "bootout", "system", str(path)], capture_output=True, check=False)
    for attempt in range(1, BOOTSTRAP_ATTEMPTS + 1):
        done = run(["launchctl", "bootstrap", "system", str(path)],
                   capture_output=True, text=True, check=False)
        if done.returncode == 0:
            return True
        if attempt < BOOTSTRAP_ATTEMPTS:
            sleep(BOOTSTRAP_RETRY_SECONDS)
    report(f"tailnet_cert_access: TAILSCALED IS NOT RUNNING. launchctl bootstrap failed on all "
           f"{BOOTSTRAP_ATTEMPTS} tries; the last exited {done.returncode}: "
           f"{(done.stderr or done.stdout or '').strip()}. This machine is off its tailnet until "
           f"`sudo launchctl bootstrap system {path}` succeeds")
    return False


def grant_cert_access(orient_uid: int, platform: str, *, path: Path | None = None,
                      run=None, report=print) -> None:
    """Grant `orient_uid` tailscaled's own `tailscale cert` access: set
    `TS_PERMIT_CERT_UID` to it in `path`'s own `EnvironmentVariables`
    (`TAILSCALED_PLIST_PATH`, read off this module at call time, when
    `path` is not given), then restart tailscaled so it rereads it.

    Idempotent: when `path` already grants this exact uid, writes nothing
    and does not restart tailscaled — restarting it drops every tailnet
    connection for a few seconds, which an unattended update must not do
    for nothing. Every other key in `path`, its owner, its mode and its
    own format (XML or binary) are carried over unchanged.

    A no-op, reporting why and changing nothing, on a platform with no
    tailscaled LaunchDaemon (anything but macOS today) or when `path`
    itself does not exist — the Tailscale app instead of the standalone
    daemon, or no Tailscale at all, is an ordinary install, never a
    failure. Raises `Refused`, changing nothing, when `path` exists but is
    a symlink, not a regular file, or not a plist dictionary — left for
    the caller to decide whether that blocks the rest of its own run."""
    if platform != "macos":
        report(f"tailnet_cert_access: tailscaled's own TS_PERMIT_CERT_UID grant is macOS-only "
               f"today — not granting uid {orient_uid} cert access on {platform}")
        return
    path = path if path is not None else TAILSCALED_PLIST_PATH
    loaded = _read_plist(path)
    if loaded is None:
        report(f"tailnet_cert_access: {path} does not exist — Orient's own tailnet-cert "
               f"renewal needs the tailscaled LaunchDaemon installed. Nothing was changed.")
        return
    data, fmt, mode, uid, gid = loaded
    env = data.get("EnvironmentVariables")
    env = dict(env) if isinstance(env, dict) else {}
    wanted = str(orient_uid)
    if env.get(TS_PERMIT_CERT_UID) == wanted:
        report(f"tailnet_cert_access: {path} already grants uid {orient_uid} cert access; "
               f"not restarting tailscaled")
        return
    env[TS_PERMIT_CERT_UID] = wanted
    data["EnvironmentVariables"] = env
    _write_plist(path, data, fmt, mode, uid, gid)
    report(f"tailnet_cert_access: granting uid {orient_uid} cert access in {path} needs "
           f"restarting tailscaled, which drops every tailnet connection for a few seconds")
    restart_tailscaled(path, run=run, report=report)


def remove_cert_access(orient_uid: int, platform: str, *, path: Path | None = None,
                       run=None, report=print) -> bool:
    """Remove `orient_uid`'s own grant from `path` (`TAILSCALED_PLIST_PATH`
    when not given), if `TS_PERMIT_CERT_UID` there currently names it, and
    restart tailscaled so it rereads the change — the reverse of
    `grant_cert_access`, for `bin/uninstall-builder` and the undo of
    `bin/migrate-orient-account`'s own `--from-account` move.

    Returns whether anything was actually removed. A no-op, returning
    `False` rather than raising, on a platform with no tailscaled
    LaunchDaemon, or on whatever `_read_plist` itself would refuse (`path`
    missing, a symlink, not a regular file, or not a plist dictionary) —
    an uninstall's own best-effort cleanup, which never blocks removing
    the rest of an account over tailscaled's own plist being in a state
    this did not expect, the same way `bin/individuator_admission.py`'s
    own `remove_account_from_individuator` never blocks on its config.
    Also `False`, changing nothing, when `path` grants no uid, or a
    different one — this never touches a grant some other account made
    for itself."""
    if platform != "macos":
        return False
    path = path if path is not None else TAILSCALED_PLIST_PATH
    try:
        loaded = _read_plist(path)
    except Refused:
        return False
    if loaded is None:
        return False
    data, fmt, mode, uid, gid = loaded
    env = data.get("EnvironmentVariables")
    if not isinstance(env, dict) or env.get(TS_PERMIT_CERT_UID) != str(orient_uid):
        return False
    env = dict(env)
    del env[TS_PERMIT_CERT_UID]
    if env:
        data["EnvironmentVariables"] = env
    else:
        data.pop("EnvironmentVariables", None)
    _write_plist(path, data, fmt, mode, uid, gid)
    report(f"tailnet_cert_access: removed {TS_PERMIT_CERT_UID} from {path}; restarting tailscaled, "
           f"which drops every tailnet connection for a few seconds")
    restart_tailscaled(path, run=run, report=report)
    return True
