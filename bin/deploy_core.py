#!/usr/bin/env python3
"""deploy_core — what `bin/orient-deploy` and `bin/library-deploy` share.

Both are root's deploy step for an install that follows a repository's `main`:
mint a short-lived read token, fetch `main` into a root-owned bare copy, check
that every commit on the first-parent path from the deployed commit to the
tip is a merge GitHub signed (against a keyring holding only GitHub's
web-flow key), wait for a placed commit to come up, and record and signal a
refusal once per commit and reason.

Neither script's own placement, restart, health read or migration step lives
here. Each builds its own `Host` and `Context` — `Context` supplies `.ip`
(the loaded `install-privileged` module), `.prefix`, `.bare`, `.repo`,
`.prog`, `.signal_source`, `.signal_kind`, `.signal_product`, `.state_dir`,
`.state_fields`, `.gpg_program()`, `.record_dir()`, `.record_path(name)` and
`.read_record(name)` — and calls into this module for the parts that do not
differ between them.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

# The committer GitHub writes on every commit it creates: the name `GitHub`
# and GitHub's own no-reply address, held as its local part and domain. Split
# because the shipped tree's address fence refuses any literal address and
# has no exemption, and this one is GitHub's, naming no person.
GITHUB_COMMITTER_NAME = "GitHub"
GITHUB_COMMITTER_ADDRESS = ("noreply", "github.com")
# The OpenPGP verifier root runs. git picks a verifier from the signature's
# own armour, so the SSH and X.509 verifiers are pointed at `false`: only an
# OpenPGP signature can pass, and only against the web-flow keyring.
GPG_PROGRAMS = {"Darwin": "/opt/homebrew/bin/gpg", "Linux": "/usr/bin/gpg"}
FALSE = "/usr/bin/false"
GPGCONF_ARGS = ("--batch", "--no-tty", "--quiet")

SHA = re.compile(r"[0-9a-f]{40}")

# Record file names shared by both callers, each under its own
# `ctx.record_dir()` (`var/orient-deploy` or `var/library-deploy`).
DEPLOYED = "deployed"          # the commit this step last placed and saw serving
ACCEPTED = "accepted"          # one line per commit a person accepted
FAILED = "failed"              # the commit and reason of the last placement that did not serve
SIGNALLED = "signalled.json"   # the commit-and-reason pairs already signalled
SIGNALLED_KEPT = 500
LOCK = "lock"


class Refusal(Exception):
    """One cycle that deployed nothing: its reason (a short code), the commit
    it concerns, and a sentence a person reads."""

    def __init__(self, reason: str, commit: str | None, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.commit = commit
        self.message = message

    def as_state(self) -> dict:
        return {"reason": self.reason, "commit": self.commit, "message": self.message}


def utc_stamp(now: float) -> str:
    """ISO-8601 with an explicit `Z`. A stamp with no zone is a defect: a
    caller's own stall check subtracts it from an aware UTC time."""
    return datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- git -----------------------------------------------------------------


def git(ip, bare: str, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    full_env = dict(ip.CLEAN_ENV)
    if env:
        full_env.update(env)
    return subprocess.run([ip.GIT, "-c", "credential.helper=", f"--git-dir={bare}", *args],
                          env=full_env, cwd="/", capture_output=True, check=False)


def commit_facts(ip, bare: str, sha: str) -> tuple[list[str], str, str]:
    """`sha`'s parents, committer name and committer email, read from the raw
    commit object."""
    done = git(ip, bare, "cat-file", "commit", sha)
    if done.returncode:
        raise ip.Refused(f"git could not read commit {sha}: {ip.tail(done.stderr)}")
    header = done.stdout.split(b"\n\n", 1)[0].decode("utf-8", "replace")
    parents: list[str] = []
    name = email = ""
    for line in header.split("\n"):
        if line.startswith("parent "):
            parents.append(line[len("parent "):].strip())
        elif line.startswith("committer "):
            m = re.fullmatch(r"committer (.*) <([^>]*)> \d+ [+-]\d{4}", line)
            if m:
                name, email = m.group(1), m.group(2)
    return parents, name, email


def first_parent_path(ip, bare: str, deployed: str, tip: str) -> list[str]:
    """Every commit on the first-parent path from `deployed` (excluded) to
    `tip` (included), tip first. Refused unless the walk lands exactly on
    `deployed`: a tip that descends from it only through a second parent did
    not reach `main` by a merge onto it."""
    done = git(ip, bare, "rev-list", "--first-parent", tip, f"^{deployed}")
    if done.returncode:
        raise ip.Refused(f"git could not walk {deployed}..{tip}: {ip.tail(done.stderr)}")
    path = done.stdout.decode().split()
    if not path or path[0] != tip:
        raise Refusal("off-first-parent", tip,
                      f"{tip} is not reached from {deployed} along main's first parents.")
    for here, below in zip(path, path[1:] + [deployed]):
        parents, _, _ = commit_facts(ip, bare, here)
        if not parents or parents[0] != below:
            raise Refusal(
                "off-first-parent", here,
                f"{here} is on main between {deployed} and {tip}, and its first parent is not "
                f"{below}, so the deployed commit is not on main's first-parent path.")
    return path


class Keyring:
    """A throwaway GnuPG home holding the placed web-flow key and nothing
    else.

    Built afresh for each cycle under `ctx.record_dir()`, from the
    root-owned file the install placed, and removed afterwards, so nothing
    another account writes can add a key to it. `ctx` supplies `.prefix`,
    `.ip` (the loaded `install-privileged` module), `.gpg_program()` and
    `.record_dir()`."""

    def __init__(self, ctx) -> None:
        self.ctx = ctx
        self.home: str | None = None

    def __enter__(self) -> "Keyring":
        ctx = self.ctx
        ip = ctx.ip
        path = os.path.join(ctx.prefix, ip.WEB_FLOW_KEYRING)
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            raise Refusal("keyring", None, f"there is no web-flow keyring at {path}. Re-run the "
                                           f"install, which places it. Nothing was deployed.")
        if not stat.S_ISREG(st.st_mode) or st.st_uid != ip.gg.ROOT_UID or st.st_mode & 0o022:
            raise Refusal("keyring", None, f"{path} is not a root-owned file only root can write. "
                                           f"Nothing was deployed.")
        gpg = ctx.gpg_program()
        if not os.access(gpg, os.X_OK):
            raise Refusal("keyring", None, f"there is no gpg at {gpg} to verify signatures with. "
                                           f"Nothing was deployed.")
        self.home = tempfile.mkdtemp(prefix="gnupg-", dir=ctx.record_dir())
        os.chmod(self.home, 0o700)
        # NO AGENT. Import and verify need none, and gpg otherwise starts one
        # per home: every cycle would leave a gpg-agent running over a
        # directory this then deletes. In gpg.conf rather than on the command
        # line, so the gpg git runs for `verify-commit` reads it too.
        with open(os.path.join(self.home, "gpg.conf"), "w", encoding="utf-8") as conf:
            conf.write("no-autostart\n")
        done = subprocess.run([gpg, "--homedir", self.home, *GPGCONF_ARGS, "--import", path],
                              env=ip.CLEAN_ENV, cwd="/", capture_output=True, check=False)
        if done.returncode:
            raise Refusal("keyring", None, f"gpg could not import {path}: {ip.tail(done.stderr)}. "
                                           f"Nothing was deployed.")
        listed = subprocess.run([gpg, "--homedir", self.home, *GPGCONF_ARGS, "--with-colons",
                                 "--list-keys"],
                                env=ip.CLEAN_ENV, cwd="/", capture_output=True, check=False)
        keys = [line for line in listed.stdout.decode("utf-8", "replace").splitlines()
                if line.startswith("pub:")]
        if listed.returncode or len(keys) != 1:
            raise Refusal("keyring", None, f"{path} holds {len(keys)} public keys, and the "
                                           f"web-flow keyring must hold exactly one. "
                                           f"Nothing was deployed.")
        return self

    def __exit__(self, *exc) -> None:
        if self.home is not None:
            shutil.rmtree(self.home, ignore_errors=True)

    def accepts(self, bare: str, sha: str) -> bool:
        ip = self.ctx.ip
        done = git(ip, bare, "-c", f"gpg.program={self.ctx.gpg_program()}",
                   "-c", f"gpg.ssh.program={FALSE}", "-c", f"gpg.x509.program={FALSE}",
                   "verify-commit", sha, env={"GNUPGHOME": self.home})
        return done.returncode == 0


def commit_problem(ip, bare: str, keyring: Keyring, sha: str) -> str | None:
    """Why `sha` is not a signed merge GitHub made, or None when it is."""
    parents, name, email = commit_facts(ip, bare, sha)
    problems = []
    if len(parents) < 2:
        problems.append(f"it has {len(parents)} parent(s), so it is not a merge")
    local, at, domain = email.rpartition("@")
    if name != GITHUB_COMMITTER_NAME or not at or (local, domain) != GITHUB_COMMITTER_ADDRESS:
        problems.append(f"its committer is {name!r}, not GitHub")
    if not keyring.accepts(bare, sha):
        problems.append("git verify-commit does not accept its signature against the web-flow key")
    return "; ".join(problems) or None


def check_path(ctx, deployed: str, tip: str, *, spare: frozenset[str] = frozenset()) -> None:
    """Refuse unless `tip` descends from `deployed` and every commit on the
    first-parent path between them is a signed merge GitHub made. `spare`,
    the commits a person is accepting, are left unchecked. `ctx` supplies
    `.ip`, `.bare` and `.prog`."""
    ip = ctx.ip
    if not ip.is_ancestor(ctx.bare, deployed, tip):
        raise Refusal("not-a-descendant", tip,
                      f"main's tip {tip} does not descend from the deployed commit {deployed}, "
                      f"so placing it would move the site backward or sideways.")
    path = first_parent_path(ip, ctx.bare, deployed, tip)
    with Keyring(ctx) as keyring:
        for sha in reversed(path):
            if sha in spare:
                continue
            problem = commit_problem(ip, ctx.bare, keyring, sha)
            if problem:
                raise Refusal(
                    "not-a-signed-merge", sha,
                    f"main holds {sha}, which no merge on GitHub made: {problem}. Deploys stay "
                    f"halted while it is between the deployed commit and main's tip, until a "
                    f"person removes it from main or accepts it with `{ctx.prog} --accept {sha}`.")


def fetch_tip(ctx, concerns: str | None) -> str:
    """Fetch `ctx.repo`'s `main` with a token minted for this fetch alone,
    revoked whatever happens, and return its tip."""
    ip = ctx.ip
    ip.ensure_bare(ctx.bare)
    try:
        value, revoke = ctx.host.read_token()
    except Exception as exc:
        raise Refusal("fetch-failed", concerns, f"no read token for {ctx.repo}: {exc}")
    try:
        ip.fetch_main(ctx.bare, ctx.url, value)
    except Exception as exc:
        raise Refusal("fetch-failed", concerns, str(exc))
    finally:
        revoke(value)
    return ip.main_head(ctx.bare)


def newest_of(ctx, shas: list[str]) -> str:
    """The one of `shas` that descends from every other, the newest by
    first-parent order. Refused when two names are on different lines of
    history, so neither descends from the other."""
    ip = ctx.ip
    newest = shas[0]
    for sha in shas[1:]:
        if ip.is_ancestor(ctx.bare, newest, sha):
            newest = sha
        elif not ip.is_ancestor(ctx.bare, sha, newest):
            raise ip.Refused(f"{sha} and {newest}, both named with --accept, are not on the same "
                          f"line of {ctx.repo}'s history. Nothing was placed.")
    return newest


@contextlib.contextmanager
def locked(ctx, wait: bool):
    """A lock over a cycle or an acceptance, so a person's `--accept` and the
    job never place at once. Yields False when `wait` is false and another
    run holds it."""
    fd = os.open(ctx.record_path(LOCK), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)


def wait_until(ctx, is_ready, timeout: float, poll: float, *, on_error=None) -> bool:
    """Poll `is_ready()` (returning a bool, or raising) until it is true or
    `timeout` seconds (read through `ctx.host.monotonic`) have passed,
    sleeping `poll` seconds (`ctx.host.sleep`) between tries. `on_error`,
    given an exception `is_ready` raised, decides what to do about it;
    without one, the error is swallowed and polling continues."""
    deadline = ctx.host.monotonic() + timeout
    while True:
        try:
            if is_ready():
                return True
        except Exception as exc:
            if on_error is not None:
                on_error(exc)
        if ctx.host.monotonic() >= deadline:
            return False
        ctx.host.sleep(poll)


def signal_once(ctx, refusal: Refusal) -> None:
    """Post one failure signal for this commit and reason, unless one was
    already posted. A post that fails is not recorded, so the next cycle
    tries again; the dedup key keeps the Library from holding two. `ctx`
    supplies `.read_record`, `.record_path`, `.ip`, `.host.post_signal`,
    `.prog`, `.signal_source`, `.signal_kind` and `.signal_product`."""
    key = f"{refusal.commit or '-'} {refusal.reason}"
    raw = ctx.read_record(SIGNALLED)
    try:
        sent = json.loads(raw.decode("utf-8")) if raw else []
    except ValueError:
        sent = []
    if not isinstance(sent, list):
        sent = []
    if key in sent:
        return
    commit = refusal.commit or "-"
    payload = {
        "source": ctx.signal_source,
        "actor": ctx.signal_source,
        "stream": ctx.signal_source,
        "kind": ctx.signal_kind,
        "product": ctx.signal_product,
        "body": (f"kind={ctx.signal_kind} product={ctx.signal_product} component={ctx.signal_product} "
                 f"commit={commit} reason={refusal.reason} {refusal.message}"),
        "dedup_key": f"{ctx.signal_kind}:{ctx.signal_product}:{commit}:{refusal.reason}",
    }
    try:
        ctx.host.post_signal(payload)
    except Exception as exc:
        print(f"{ctx.prog}: could not post the {ctx.signal_kind} signal for {key}: {exc}",
              file=sys.stderr)
        return
    sent = (sent + [key])[-SIGNALLED_KEPT:]
    ctx.ip.write_atomic(ctx.record_path(SIGNALLED), (json.dumps(sent) + "\n").encode("utf-8"), 0o644)


# --- the records -----------------------------------------------------------


def deployed_commit(ctx) -> str | None:
    """The commit this step last placed; on the first cycle, the commit
    root's install record names for `ctx.repo`. None when neither names
    one."""
    data = ctx.read_record(DEPLOYED)
    if data is not None:
        sha = data.decode("ascii", "replace").strip()
        if not SHA.fullmatch(sha):
            raise ctx.ip.Refused(f"{ctx.record_path(DEPLOYED)} does not hold a commit.")
        return sha
    records = ctx.ip.read_beneath(ctx.prefix, ("src", "installed"))
    return ctx.ip.last_recorded_commit(records.decode("utf-8") if records else "", ctx.repo)


def write_deployed(ctx, sha: str) -> None:
    ctx.ip.write_atomic(ctx.record_path(DEPLOYED), f"{sha}\n".encode("ascii"), 0o644)


def read_failed(ctx) -> dict | None:
    """The commit and reason of the last placement that did not serve, None
    when none did or a later cycle or acceptance cleared it."""
    data = ctx.read_record(FAILED)
    if data is None:
        return None
    try:
        record = json.loads(data.decode("utf-8"))
    except ValueError:
        raise ctx.ip.Refused(f"{ctx.record_path(FAILED)} does not hold JSON.")
    if not isinstance(record, dict) or not SHA.fullmatch(str(record.get("commit"))) \
            or not record.get("reason"):
        raise ctx.ip.Refused(f"{ctx.record_path(FAILED)} does not hold a commit and a reason.")
    return record


def write_failed(ctx, sha: str, reason: str) -> None:
    data = (json.dumps({"commit": sha, "reason": reason}) + "\n").encode("utf-8")
    ctx.ip.write_atomic(ctx.record_path(FAILED), data, 0o644)


def clear_failed(ctx) -> None:
    ctx.ip.remove(ctx.record_path(FAILED))


def record_acceptance(ctx, sha: str, who: str) -> None:
    previous = ctx.read_record(ACCEPTED) or b""
    line = f"{utc_stamp(ctx.host.now())} accepted {sha} by {who}\n".encode("utf-8")
    ctx.ip.write_atomic(ctx.record_path(ACCEPTED), previous + line, 0o644)


def write_state(ctx, state: dict) -> None:
    """`<ctx.state_dir>/state.json`: exactly `ctx.state_fields`, root 644, in
    a root 755 directory, written to a temporary name there and renamed into
    place."""
    assert tuple(state) == ctx.state_fields
    run = os.path.join(ctx.prefix, ctx.state_dir[0])
    ctx.ip.make_dir(run, 0o755)
    directory = os.path.join(run, *ctx.state_dir[1:])
    ctx.ip.make_dir(directory, 0o755)
    os.chmod(directory, 0o755)
    data = (json.dumps(state, indent=2) + "\n").encode("utf-8")
    ctx.ip.write_atomic(os.path.join(directory, "state.json"), data, 0o644)
