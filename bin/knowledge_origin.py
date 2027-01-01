#!/usr/bin/env python3
"""knowledge_origin — the one shared answer to "local or GitHub", for every
installer tool that has to decide which account the knowledge jobs, the
document service and Orient's save-availability setting run under
(platform decision 0113 item 7 and company decision 0013, both amended).

**THERE ARE EXACTLY TWO OUTCOMES.** A knowledge checkout's `origin` either
names a path on this machine's filesystem — "local" — or it names a
repository somewhere else, over `https://`, `ssh://`, or the `user@host:path`
shorthand — "GitHub" in every ruling this module serves, whatever host the
URL actually names. `is_local_url` ports `bin/install-payload`'s own
`kb_origin_local` shell rule into Python, so every tool reads the one
answer that rule already gives rather than a second guess that could
disagree with it. **This is a different, broader question than
`bin/install-backend`'s own `is_local_remote`**, which asks a narrower one —
"is this origin the exact bare repository `bin/install-payload` makes at
`<root>/.remotes/knowledge.git`", for naming the projects registry's
`library` row — and is untouched by this module.

**READ THE ORIGIN ONLY AS THE ACCOUNT THAT OWNS THE CHECKOUT, NEVER AS
ROOT.** Running `git` as root inside an account's checkout can execute
whatever that account placed there — a hook, a `core.fsmonitor` command —
even for a read-only-looking `remote get-url`. `read_origin` takes a `run`
callable so a caller already running as the right account can pass
`subprocess.run` directly, and a caller running as root drops to the
account first, through whichever drop helper it already has, and calls
`read_origin` inside that dropped child — never here, which forks nothing
and drops nothing itself. `is_local_url` and `is_local` touch no checkout at
all: both are pure, offline comparisons of a URL already in hand.

**NEVER PRINT THE ORIGIN URL.** It can carry a token
(`https://<token>@host/...`), and nothing in this module writes one to
stdout, stderr, or an exception message — only the two-word answer, "local"
or "github".

**`install.json`'s `knowledge_repo` key is this module's read and write
side.** An entity's agents account runs its first `agentctl kb sync` before
it has a knowledge checkout of its own, and the primary entity's checkout is
outside its reach, while `install.json` is a file every account already
reads. `write_knowledge_repo` sets or removes that key from a primary
knowledge checkout's own origin, read the same way as everything else here —
by the caller, as the account that owns the checkout, never as root — and
passed in already read, never a path this module would read itself.
`read_knowledge_repo` reads the key back for a tool deciding local or GitHub
before any checkout exists at the account it could otherwise read.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit


def is_local_url(url: str) -> bool:
    """Whether `url`, an `origin` remote already read, names a path on this
    machine's filesystem rather than a repository on a host somewhere else.

    Ports `bin/install-payload`'s own `kb_origin_local` shell rule: a URL
    with a scheme (`https://`, `ssh://`, ...) is remote. The SSH shorthand
    `user@host:owner/repo` is remote too, told apart from a local path that
    happens to contain a colon by git's own rule for the shorthand: a slash
    before the first colon means a path, not a host.
    """
    if "://" in url:
        return False
    head, sep, _ = url.partition(":")
    if sep:
        return "/" in head
    return True


class OriginUnreadable(Exception):
    """Raised by `read_origin` when `checkout` holds a `.git` already, but
    its `origin` could not be read: the command failed (no `origin`
    remote set, or git itself failed) or printed nothing. Never raised
    for a checkout that does not exist yet — see `read_origin`'s own
    `None` for that, the one case that legitimately means "local"."""


def read_origin(checkout, run=subprocess.run) -> str | None:
    """`git -C checkout remote get-url origin`'s stripped stdout, or `None`
    when `checkout` holds no `.git` yet.

    Raises `OriginUnreadable` when `checkout` DOES hold a `.git` but its
    origin could not be read, so a caller never mistakes "could not tell"
    for "no checkout yet" — `is_local(None)` answers True, which is right
    only for the latter.

    `run` defaults to a plain `subprocess.run`; call this only already as
    the account that owns `checkout` — see the module docstring. A test
    passes a stub.
    """
    checkout = Path(checkout)
    if not (checkout / ".git").exists():
        return None
    result = run(
        ["git", "-C", str(checkout), "remote", "get-url", "origin"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode != 0:
        raise OriginUnreadable(f"git remote get-url origin exited {result.returncode}")
    url = result.stdout.strip()
    if not url:
        raise OriginUnreadable("git remote get-url origin printed nothing")
    return url


def is_local(url: str | None) -> bool:
    """Whether the knowledge checkout's origin is local, given the URL
    `read_origin` already read (or `None` for no checkout yet, or a
    checkout with no `origin` set).

    **NO CHECKOUT YET ANSWERS TRUE.** A one-entity install with no checkout
    gets a local origin from `bin/install-payload`, which has not run yet
    the one time a caller can reach this with nothing there — so a caller
    asking before that step treats it the same as asking after.
    """
    return url is None or is_local_url(url)


def github_repo_name(url: str) -> str | None:
    """`<owner>/<name>` from `url`, a GitHub (non-local) remote already
    read by `read_origin` — `https://`, `ssh://`, or the `user@host:path`
    shorthand `is_local_url` already tells apart from a local path.
    `None` when the path segment after the host is not exactly two
    names, such as a self-hosted remote with a deeper path.

    Never touches `url`'s own host, user or any embedded token: only the
    path segment after the first `/` that follows the host (`https://`)
    or after the first `:` (the shorthand) is read, so a caller may log
    the result without re-exposing what `read_origin`'s own docstring
    says never to print.
    """
    if "://" in url:
        _, _, after_scheme = url.partition("://")
        _, _, path = after_scheme.partition("/")
    else:
        _, sep, path = url.partition(":")
        if not sep:
            return None
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[: -len(".git")]
    parts = [p for p in path.split("/") if p]
    if len(parts) != 2:
        return None
    return "/".join(parts)


def require_github_repo_name(url: str) -> str:
    """`github_repo_name(url)`, refusing rather than returning `None`.

    For `install.json`'s `knowledge_repo` key, a URL that does not parse as
    exactly `<owner>/<repo>` is a problem to stop over, never a value to
    leave out quietly. Raises `ValueError`, which never names `url` itself:
    the message is safe to show or log even when `url` carries a token.
    """
    name = github_repo_name(url)
    if name is None:
        raise ValueError(
            "a knowledge checkout's origin does not parse as exactly <owner>/<repo>"
        )
    return name


def classify_existing_knowledge_origin(origin: str, want: str) -> str:
    """Classifies `origin`, an existing knowledge checkout's `origin`
    already read, against `want` (`<owner>/<name>`, as `--knowledge-repo`
    takes it) — `bin/builder-install`'s own "leave an existing checkout
    alone" decision.

    Trusted as naming `want` only when `origin` is a plain
    `https://github.com/<owner>/<name>` address, with or without a
    trailing `.git` and with neither a port nor a username or password
    embedded in it. The account that owns a checkout on the two- and
    three-account shapes holds no GitHub credential of its own and is not
    trusted to vouch for any other form naming the same path, including
    `github.com` reached over `ssh`: a look-alike host, a different
    scheme, or embedded credentials would otherwise let that account's own
    checkout stand in for the repository `--knowledge-repo` named.

    Returns one of:
    - `"match"` — the same repository as `want`, compared the way GitHub
      itself treats an owner or repository name, case-insensitively.
    - `"local"` — a path on this machine's filesystem.
    - `"ssh"` — the `user@host:path` shorthand or an `ssh://` address,
      whatever host it names.
    - `"credentials"` — an `https://` address with a username or password
      embedded in it.
    - `"host:<host>"` — a plain `https://` address, with neither a port
      nor embedded credentials, naming a host other than `github.com`
      (shown with its port, when one is given). The host is never a
      credential, so it is safe to show.
    - `"name:<owner>/<name>"` — a `github.com` address in the accepted
      form, naming a different repository than `want`. Read off the
      URL's path, never its credential, so it is safe to show.
    - `"unparseable"` — a `github.com` address in the accepted form whose
      path is not exactly `<owner>/<name>`.

    Never returns or logs anything else `origin` carries: no scheme, no
    port, no credential.
    """
    if is_local_url(origin):
        return "local"
    parts = urlsplit(origin)
    if parts.scheme != "https":
        return "ssh"
    if parts.username or parts.password:
        return "credentials"
    host = parts.hostname or ""
    if host.lower() != "github.com" or parts.port is not None:
        shown = host + (f":{parts.port}" if parts.port is not None else "")
        return "host:" + (shown or "an address with no host")
    name = github_repo_name(origin)
    if name is None:
        return "unparseable"
    return "match" if name.lower() == want.lower() else f"name:{name}"


KNOWLEDGE_REPO_KEY = "knowledge_repo"


def knowledge_repo_value(url: str | None) -> str | None:
    """`install.json`'s `knowledge_repo` value for a primary knowledge
    checkout's origin `url`, already read by the caller: `None` for no
    checkout (`url` is `None`) or a local origin, otherwise the
    `<owner>/<repo>` `require_github_repo_name` parses (raising `ValueError`
    for a remote origin that does not parse that way)."""
    if url is None or is_local_url(url):
        return None
    return require_github_repo_name(url)


def apply_knowledge_repo(stored: dict, url: str | None) -> dict:
    """`stored` — `install.json`'s own content, already read — with
    `KNOWLEDGE_REPO_KEY` set from `url`'s owner/repo, or removed when `url`
    names no checkout or a local one. Every other key is kept exactly as
    `stored` already has it."""
    updated = dict(stored)
    repo = knowledge_repo_value(url)
    if repo is None:
        updated.pop(KNOWLEDGE_REPO_KEY, None)
    else:
        updated[KNOWLEDGE_REPO_KEY] = repo
    return updated


def read_knowledge_repo(install_json: str) -> str | None:
    """`install_json`'s `KNOWLEDGE_REPO_KEY` value — the `<owner>/<repo>`
    `write_knowledge_repo` recorded — or `None` when the file or the key is
    absent, or the key is not a non-empty string.

    A missing file reads as `{}`, the same "nothing recorded yet" default
    `write_knowledge_repo` applies. A file that exists but cannot be read or
    parsed as a JSON object raises `OSError`/`ValueError`, so a broken
    record is never silently mistaken for a local origin."""
    try:
        with open(install_json, encoding="utf-8") as f:
            stored = json.load(f)
    except FileNotFoundError:
        return None
    if not isinstance(stored, dict):
        raise ValueError(f"{install_json} does not hold a JSON object")
    value = stored.get(KNOWLEDGE_REPO_KEY)
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def write_knowledge_repo(install_json: str, url: str | None) -> None:
    """Rewrite `install_json` with `KNOWLEDGE_REPO_KEY` set or removed from
    `url`, keeping every other key, written atomically (a temporary file
    renamed over the live one) at mode 0644. A missing `install_json` is
    read as `{}`, the same "nothing recorded yet" default every other
    reader of the file already applies.

    **NEVER RAISES FOR "NO CHECKOUT" OR "LOCAL".** Only a remote origin that
    does not parse as `<owner>/<repo>` raises, from `apply_knowledge_repo`,
    before anything is written — so a bad origin never half-writes the
    file.

    **ROOT-OWNED COMES FROM RUNNING AS ROOT, NOT FROM AN EXPLICIT CHOWN.**
    This writes exactly as the account running it already owns a file it
    creates; a real run is root's, the same as every other write to
    `install.json`.
    """
    try:
        with open(install_json, encoding="utf-8") as f:
            stored = json.load(f)
    except FileNotFoundError:
        stored = {}
    updated = apply_knowledge_repo(stored, url)
    data = (json.dumps(updated, indent=2, sort_keys=True) + "\n").encode("utf-8")
    tmp = f"{install_json}.tmp-{os.getpid()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchmod(f.fileno(), 0o644)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, install_json)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def refuses_multi_entity(entities, local: bool) -> bool:
    """Whether platform decision 0113 item 7's ruling 3 refuses this
    install: more than one entity, and the knowledge checkout's origin is
    local. More than one entity needs the knowledge repository on GitHub,
    on a fresh install and when a second entity is added to one already
    running."""
    return len(entities) > 1 and local


def multi_entity_local_refusal(entity_count: int) -> str:
    """The sentence naming ruling 3's refusal, for a caller to prefix or
    suffix with its own "nothing was changed" wording."""
    return (
        f"this install names {entity_count} entities, and the knowledge "
        "repository's origin is local. More than one entity needs the "
        "knowledge repository on GitHub: point its origin at a GitHub "
        "repository and run this again"
    )


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="knowledge_origin",
        description='Print "local" or "github" for a knowledge checkout\'s origin, '
                    "reading it as the account running this — never run as root "
                    "against an account's own checkout.",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--checkout", help="the knowledge checkout, e.g. <root>/knowledge")
    mode.add_argument(
        "--classify-stdin", action="store_true",
        help='classify a URL already read elsewhere (empty for "no checkout"), given on '
            "standard input rather than --checkout or any other argument, so it never "
            "appears in a process listing",
    )
    args = parser.parse_args(argv)
    if args.classify_stdin:
        url = sys.stdin.readline().strip() or None
        print("local" if is_local(url) else "github")
        return 0
    try:
        url = read_origin(args.checkout)
    except OriginUnreadable as exc:
        print(f"knowledge_origin: refusing — could not read {args.checkout}'s origin: {exc}",
             file=sys.stderr)
        return 2
    print("local" if is_local(url) else "github")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
