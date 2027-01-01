"""signed_merge — the signed-merge check payload code shares when it follows a
repository's `main`.

The rules are `bin/deploy_core.py`'s own, reimplemented here because code under
`payload/` ships to adopters and cannot import from `bin/`. Every commit on the
first-parent path from the deployed commit to the tip must be a merge GitHub
made and signed with its web-flow key, checked against a throwaway GnuPG home
holding that one key and nothing else.

`git_run(args, extra_env)` and `gpg_run(argv, extra_env)` are the caller's own
subprocess runners; this module runs no process itself. That lets the caller
keep its clean environment and its test suite's injected runner. `gpg` is
always run by its fixed per-platform path (`GPG_PROGRAMS`), never one found on
`PATH`.
"""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import stat
import tempfile
from pathlib import Path

# The committer GitHub writes on every commit it creates: the name `GitHub`
# and GitHub's own no-reply address, held as its local part and domain. Split
# the same way `bin/deploy_core.py` holds it, so no shipped file carries a
# literal address.
GITHUB_COMMITTER_NAME = "GitHub"
GITHUB_COMMITTER_ADDRESS = ("noreply", "github.com")
# The fixed gpg paths, as `bin/deploy_core.py`'s GPG_PROGRAMS. git picks a
# verifier from the signature's own armour, so the SSH and X.509 verifiers are
# pointed at `false`: only an OpenPGP signature can pass, and only against the
# web-flow keyring.
GPG_PROGRAMS = {"Darwin": "/opt/homebrew/bin/gpg", "Linux": "/usr/bin/gpg"}
FALSE = "/usr/bin/false"
GPGCONF_ARGS = ("--batch", "--no-tty", "--quiet")

SHA = re.compile(r"[0-9a-f]{40}")

# Overridable by a test, which never runs as root and still has to exercise
# the root-owned keyring check, the same way the sibling deploys' test suites
# override `install-privileged`'s ROOT_UID.
ROOT_UID = 0

# The inspection `select_keyring` makes on every path it checks. Overridable
# by a test, which cannot own a fixture outside a temporary directory, so it
# substitutes root-owned metadata through this seam rather than changing a real
# file's owner.
LSTAT = os.lstat

# Where a root-extracted shipwright tree holds the web-flow keyring, relative
# to the tree.
KEYRING_IN_TREE = Path("payload") / "etc" / "github-web-flow.asc"

# A throwaway GnuPG home has to stay short: gpg names its agent socket under
# it, and macOS refuses a Unix socket path past about 104 bytes. `$TMPDIR` can
# already be most of that budget, so the home is made under `/tmp` directly.
SHORT_TMP = "/tmp"


class Refusal(Exception):
    """One check that changed nothing: its reason (a short code), the commit it
    concerns, and a sentence a person reads."""

    def __init__(self, reason: str, commit: str | None, message: str) -> None:
        super().__init__(message)
        self.reason = reason
        self.commit = commit
        self.message = message


def _text(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value or ""


def _tail(text, limit: int = 500) -> str:
    text = _text(text).strip()
    return text[-limit:] if len(text) > limit else text


def gpg_program(system: str | None = None) -> str:
    """The verifier's fixed path for this platform, falling back to Linux's, as
    `bin/deploy_core.py`'s Context.gpg_program does."""
    return GPG_PROGRAMS.get(system or platform.system(), GPG_PROGRAMS["Linux"])


# --- git facts ---------------------------------------------------------------


def commit_facts(git_run, sha: str) -> tuple[list[str], str, str]:
    """`sha`'s parents, committer name and committer email, read from the raw
    commit object."""
    done = git_run(["cat-file", "commit", sha])
    if done.returncode:
        raise Refusal("verify", sha,
                      f"git could not read commit {sha}: {_tail(done.stderr)}. "
                      f"Nothing was deployed.")
    header = _text(done.stdout).split("\n\n", 1)[0]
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


def first_parent_path(git_run, deployed: str, tip: str) -> list[str]:
    """Every commit on the first-parent path from `deployed` (excluded) to
    `tip` (included), tip first. Refused unless the walk lands exactly on
    `deployed`: a tip that descends from it only through a second parent did
    not reach `main` by a merge onto it."""
    done = git_run(["rev-list", "--first-parent", tip, f"^{deployed}"])
    if done.returncode:
        raise Refusal("verify", tip,
                      f"git could not walk {deployed}..{tip}: {_tail(done.stderr)}. "
                      f"Nothing was deployed.")
    path = _text(done.stdout).split()
    if not path or path[0] != tip:
        raise Refusal("off-first-parent", tip,
                      f"{tip} is not reached from {deployed} along main's first parents.")
    for here, below in zip(path, path[1:] + [deployed]):
        parents, _, _ = commit_facts(git_run, here)
        if not parents or parents[0] != below:
            raise Refusal(
                "off-first-parent", here,
                f"{here} is on main between {deployed} and {tip}, and its first parent is not "
                f"{below}, so the deployed commit is not on main's first-parent path.")
    return path


# --- the keyring -------------------------------------------------------------


def _job_account_can(st, owner: int, group: int, other: int) -> bool:
    """Whether this process's account holds the permission whose owner, group
    and other bits are given, applying the kernel's precedence."""
    if st.st_uid == os.geteuid():
        return bool(st.st_mode & owner)
    if st.st_gid == os.getegid() or st.st_gid in os.getgroups():
        return bool(st.st_mode & group)
    return bool(st.st_mode & other)


def _has_root_prefix(prefix: Path, lstat) -> bool:
    """Whether `prefix` is a root prefix: the two- and three-account shapes
    place `install.json` there, and the single-account shape has none."""
    try:
        lstat(prefix / "install.json")
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return True


def _root_tree_key_problem(path: Path, root_uid: int, lstat, *,
                           directory: bool = False) -> str | None:
    """Why `path` is not a trustworthy root-owned file (or, with `directory`,
    plain directory) with every directory above it up to `/` also root-owned
    and not group- or world-writable, or None when it is. Every component is
    inspected with `lstat`, so a symlink anywhere on the way is refused rather
    than followed."""
    path = Path(os.path.abspath(str(path)))
    try:
        st = lstat(path)
    except FileNotFoundError:
        return f"{path} is missing"
    except OSError as exc:
        return f"{path} could not be inspected: {exc}"
    if directory:
        if not stat.S_ISDIR(st.st_mode):
            return f"{path} is not a plain directory (a symbolic link or a file is there)"
        if st.st_uid != root_uid:
            return f"{path} is owned by uid {st.st_uid}, not root"
        if st.st_mode & 0o022:
            return f"{path} is writable by an account other than root"
        if not _job_account_can(st, stat.S_IXUSR, stat.S_IXGRP, stat.S_IXOTH):
            return f"{path} is not searchable by this account"
        parent = path.parent
    else:
        if not stat.S_ISREG(st.st_mode):
            return f"{path} is not a regular file"
        if st.st_uid != root_uid:
            return f"{path} is owned by uid {st.st_uid}, not root"
        if st.st_mode & 0o022:
            return f"{path} is writable by an account other than root"
        if not _job_account_can(st, stat.S_IRUSR, stat.S_IRGRP, stat.S_IROTH):
            return f"{path} is not readable by this account"
        parent = path.parent
    while True:
        try:
            st = lstat(parent)
        except FileNotFoundError:
            return f"{parent} is missing"
        except OSError as exc:
            return f"{parent} could not be inspected: {exc}"
        if not stat.S_ISDIR(st.st_mode):
            return f"{parent} is not a plain directory (a symbolic link or a file is there)"
        if st.st_uid != root_uid:
            return f"{parent} is owned by uid {st.st_uid}, not root"
        if st.st_mode & 0o022:
            return f"{parent} is writable by an account other than root"
        if not _job_account_can(st, stat.S_IXUSR, stat.S_IXGRP, stat.S_IXOTH):
            return f"{parent} is not searchable by this account"
        if parent == parent.parent:
            return None
        parent = parent.parent


def root_owned_file_problem(path, *, root_uid: int | None = None,
                            lstat=None) -> str | None:
    """Why `path` is not a trustworthy root-owned regular file with every
    directory above it up to `/` root-owned and not group- or world-writable,
    or None when it is. This is the keyring rule, reused for the root-prefix
    accept record."""
    if root_uid is None:
        root_uid = ROOT_UID
    if lstat is None:
        lstat = LSTAT
    return _root_tree_key_problem(Path(path), root_uid, lstat)


def root_owned_dir_problem(path, *, root_uid: int | None = None,
                           lstat=None) -> str | None:
    """Why `path` is not a trustworthy root-owned plain directory with every
    directory above it up to `/` root-owned and not group- or world-writable,
    or None when it is."""
    if root_uid is None:
        root_uid = ROOT_UID
    if lstat is None:
        lstat = LSTAT
    return _root_tree_key_problem(Path(path), root_uid, lstat, directory=True)


def has_root_prefix(install_prefix, *, lstat=None) -> bool:
    """Whether `install_prefix` is a root prefix (`install.json` exists there),
    the test `select_keyring` uses to tell the multi-account shapes from the
    single-account one."""
    if lstat is None:
        lstat = LSTAT
    return _has_root_prefix(Path(os.path.abspath(str(install_prefix))), lstat)


def shipwright_tree(install_prefix) -> Path | None:
    """The root-extracted shipwright tree `<prefix>/src/installed` records, or
    None when the record names none. The same lookup `select_keyring` uses."""
    return _shipwright_tree(Path(os.path.abspath(str(install_prefix))))


def _shipwright_tree(prefix: Path) -> Path | None:
    """The root-extracted shipwright tree `<prefix>/src/installed` records,
    named by the repository name `install.json` carries, or None when the
    record names none."""
    repo_name = "shipwright"
    try:
        config = json.loads((prefix / "install.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        config = {}
    if isinstance(config, dict):
        named = config.get("shipwright_repo")
        if isinstance(named, str) and named not in ("", ".", "..") and re.fullmatch(
                r"[A-Za-z0-9._-]+", named):
            repo_name = named
    try:
        text = (prefix / "src" / "installed").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        fields = line.split()
        if len(fields) == 2 and fields[0] == repo_name and SHA.fullmatch(fields[1]):
            return prefix / "src" / f"{repo_name}@{fields[1]}"
    return None


def _select_payload_keyring(payload_path: Path, lstat) -> Path:
    try:
        st = lstat(payload_path)
    except FileNotFoundError:
        raise Refusal(
            "keyring", None,
            f"there is no web-flow keyring at {payload_path}. Re-run the install, which "
            f"places it. Nothing was deployed.")
    except PermissionError:
        raise Refusal(
            "keyring", None,
            f"there is no readable web-flow keyring at {payload_path}. Re-run the install, "
            f"which places it. Nothing was deployed.")
    except OSError as exc:
        raise Refusal("keyring", None,
                      f"could not inspect the web-flow keyring at {payload_path}: {exc}. "
                      f"Nothing was deployed.")
    if not stat.S_ISREG(st.st_mode):
        raise Refusal("keyring", None,
                      f"{payload_path} is not a regular file. Nothing was deployed.")
    return payload_path


def select_keyring(install_prefix, deploy, *, root_uid: int | None = None,
                   lstat=None) -> Path:
    """The web-flow keyring to verify with.

    On an install with a root prefix — `<install_prefix>/install.json` exists,
    which is the two- and three-account shapes — the key is read only from
    `payload/etc/github-web-flow.asc` in the root-extracted shipwright tree
    `<install_prefix>/src/<shipwright_repo>@<commit>` that
    `<install_prefix>/src/installed` records. That file must be a regular file
    owned by root, not group- or world-writable, and readable by the job's
    account, and every directory from it up to `/` must be a real directory
    owned by root with no group or other write bit; a symlink on the way is
    refused. There is no fallback to a copy the job's account can write: the
    job runs as the agents account, which owns the deployed payload and its
    home, so a key copied there could be replaced by the very account this
    check constrains. A key that is missing or fails any of those checks is
    refused.

    On a single-account install, which has no root prefix, the copy in the
    deployed payload (`<deploy>/etc/github-web-flow.asc`, placed by the last
    successful install) is used. That is safe there because the operator runs
    the job and owns everything it installs — its home, the deploy area and the
    key itself — so no second account is being constrained: the check guards
    against a wrong or rotated key, not against the account running it.
    """
    if root_uid is None:
        root_uid = ROOT_UID
    if lstat is None:
        lstat = LSTAT
    prefix = Path(os.path.abspath(str(install_prefix)))
    payload_path = Path(deploy) / "etc" / "github-web-flow.asc"
    if not _has_root_prefix(prefix, lstat):
        return _select_payload_keyring(payload_path, lstat)
    tree = _shipwright_tree(prefix)
    if tree is None:
        raise Refusal(
            "keyring", None,
            f"there is no root-owned web-flow keyring: {prefix / 'src' / 'installed'} names "
            f"no shipwright tree to read one from. Re-run install-privileged. Nothing was "
            f"deployed.")
    keyring = tree / KEYRING_IN_TREE
    problem = _root_tree_key_problem(keyring, root_uid, lstat)
    if problem:
        raise Refusal(
            "keyring", None,
            f"there is no usable root-owned web-flow keyring at {keyring}: {problem}. "
            f"Re-run install-privileged. Nothing was deployed.")
    return keyring


class Keyring:
    """A throwaway GnuPG home holding the web-flow key and nothing else.

    Built afresh for each check and removed afterwards, so nothing another
    account writes can add a key to it."""

    def __init__(self, path, git_run, gpg_run, *, gpg: str | None = None) -> None:
        self.path = Path(path)
        self.git_run = git_run
        self.gpg_run = gpg_run
        self.gpg = gpg if gpg is not None else gpg_program()
        self.home: str | None = None

    def __enter__(self) -> "Keyring":
        if not os.access(self.gpg, os.X_OK):
            raise Refusal("keyring", None,
                          f"there is no gpg at {self.gpg} to verify signatures with. "
                          f"Nothing was deployed.")
        short = SHORT_TMP if os.path.isdir(SHORT_TMP) else None
        self.home = tempfile.mkdtemp(prefix="gnupg-", dir=short)
        try:
            os.chmod(self.home, 0o700)
            # NO AGENT. Import and verify need none, and gpg otherwise starts
            # one per home: every check would leave a gpg-agent running over a
            # directory this then deletes. In gpg.conf rather than on the
            # command line, so the gpg git runs for `verify-commit` reads it.
            with open(os.path.join(self.home, "gpg.conf"), "w", encoding="utf-8") as conf:
                conf.write("no-autostart\n")
            env = {"GNUPGHOME": self.home}
            done = self.gpg_run(
                [self.gpg, "--homedir", self.home, *GPGCONF_ARGS, "--import", str(self.path)],
                env)
            if done.returncode:
                raise Refusal("keyring", None,
                              f"gpg could not import {self.path}: {_tail(done.stderr)}. "
                              f"Nothing was deployed.")
            listed = self.gpg_run(
                [self.gpg, "--homedir", self.home, *GPGCONF_ARGS, "--with-colons",
                 "--list-keys"], env)
            keys = [line for line in _text(listed.stdout).splitlines()
                    if line.startswith("pub:")]
            if listed.returncode or len(keys) != 1:
                raise Refusal("keyring", None,
                              f"{self.path} holds {len(keys)} public keys, and the web-flow "
                              f"keyring must hold exactly one. Nothing was deployed.")
        except BaseException:
            shutil.rmtree(self.home, ignore_errors=True)
            self.home = None
            raise
        return self

    def __exit__(self, *exc) -> None:
        if self.home is not None:
            shutil.rmtree(self.home, ignore_errors=True)
            self.home = None

    def accepts(self, sha: str) -> bool:
        done = self.git_run(
            ["-c", f"gpg.program={self.gpg}",
             "-c", f"gpg.ssh.program={FALSE}",
             "-c", f"gpg.x509.program={FALSE}",
             "verify-commit", sha],
            {"GNUPGHOME": self.home})
        return done.returncode == 0


def commit_problem(git_run, keyring: Keyring, sha: str) -> str | None:
    """Why `sha` is not a signed merge GitHub made, or None when it is."""
    parents, name, email = commit_facts(git_run, sha)
    problems = []
    if len(parents) < 2:
        problems.append(f"it has {len(parents)} parent(s), so it is not a merge")
    local, at, domain = email.rpartition("@")
    if name != GITHUB_COMMITTER_NAME or not at or (local, domain) != GITHUB_COMMITTER_ADDRESS:
        problems.append(f"its committer is {name!r}, not GitHub")
    if not keyring.accepts(sha):
        problems.append("git verify-commit does not accept its signature against the web-flow key")
    return "; ".join(problems) or None


def check_path(git_run, gpg_run, deployed: str, tip: str, *, keyring_path,
               prog: str, spare: frozenset[str] = frozenset(),
               gpg: str | None = None) -> None:
    """Refuse unless every commit on the first-parent path from `deployed` to
    `tip` is a signed merge GitHub made. `spare`, the commits a person is
    accepting, are left unchecked."""
    path = first_parent_path(git_run, deployed, tip)
    with Keyring(keyring_path, git_run, gpg_run, gpg=gpg) as keyring:
        for sha in reversed(path):
            if sha in spare:
                continue
            problem = commit_problem(git_run, keyring, sha)
            if problem:
                raise Refusal(
                    "not-a-signed-merge", sha,
                    f"main holds {sha}, which no merge on GitHub made: {problem}. Installs stay "
                    f"halted while it is between the checked-out commit and main's tip, until a "
                    f"person removes it from main or accepts it with `{prog} --accept {sha}`.")
