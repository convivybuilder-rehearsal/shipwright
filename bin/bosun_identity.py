#!/usr/bin/env python3
"""The agents' GitHub App bot identity, written to `bosun-app.json`.

Shared by `bin/write-bosun-app-identity` (the operator's own account) and
`bin/deliver-library-credentials` (each entity's own agents account and the
steward's account), so both agree on how the identity is looked up on GitHub
and what the file holds: `{"bot_login": "<slug>[bot]", "bot_user_id": <id>}`,
read by `pwd.getpwuid(os.getuid()).pw_dir`-relative code that needs to know
which GitHub account a dispatched run or `kb propose` commits under, without
hardcoding it.

Looked up from the write App's own slug (`create-github-app`'s `app-slug`
file), never the read-only App's: the read-only App is a second, unrelated
App, for repositories agents only read.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import stat
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
FILE_NAME = "bosun-app.json"

# A GitHub App slug: lowercase letters, digits and hyphens, neither leading
# nor trailing one — what GitHub derives from the App's name and accepts in
# `https://github.com/apps/<slug>`.
SLUG_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?")


class Refused(Exception):
    """The identity could not be resolved. Never a stack trace."""


def fetch_bot_identity(slug: str, opener=urllib.request.urlopen) -> dict:
    """The agents' App's own `{"bot_login": ..., "bot_user_id": ...}`, looked
    up on GitHub's public API with no credential, from `slug` — the write
    App's own slug, read from `create-github-app`'s `app-slug` file.

    Raises `Refused`, naming what failed, when: `slug` is not shaped like a
    GitHub App slug; GitHub cannot be reached, or answers with anything but
    200; or the account it describes is not exactly the bot this expects —
    `login` must read `<slug>[bot]` exactly, `type` must read `"Bot"`, and
    `id` must be an integer.
    """
    if not isinstance(slug, str) or not slug or not SLUG_RE.fullmatch(slug):
        # The content is never echoed: the file may be a link to something
        # its reader can see and the person reading this message cannot.
        raise Refused("the App's slug file does not hold a GitHub App slug")
    login = f"{slug}[bot]"
    url = f"{API}/users/{urllib.parse.quote(login)}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                                "X-GitHub-Api-Version": "2022-11-28",
                                                "User-Agent": "bosun-identity"})
    try:
        with opener(req, timeout=30) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    except urllib.error.URLError as exc:
        raise Refused(f"GitHub could not be reached ({exc.reason})")
    try:
        data = json.loads(raw or b"{}")
    except ValueError:
        data = {}
    if status != 200 or not isinstance(data, dict):
        said = data.get("message") if isinstance(data, dict) else None
        raise Refused(f"GitHub would not say who {login} is ({status}): {said or 'no message'}")
    if data.get("login") != login:
        raise Refused(f"GitHub's account for {login!r} answers a different login: "
                      f"{data.get('login')!r}")
    if data.get("type") != "Bot":
        raise Refused(f"GitHub's account for {login!r} is not a Bot (type {data.get('type')!r})")
    bot_id = data.get("id")
    if not isinstance(bot_id, int) or isinstance(bot_id, bool):
        raise Refused(f"GitHub's account for {login!r} has no integer id ({bot_id!r})")
    return {"bot_login": login, "bot_user_id": bot_id}


def identity_bytes(identity: dict) -> bytes:
    """The exact bytes `bosun-app.json` holds for `identity`."""
    return (json.dumps({"bot_login": identity["bot_login"],
                        "bot_user_id": identity["bot_user_id"]}) + "\n").encode()


def config_root() -> pathlib.Path:
    # Overridable so the tests run against a temporary directory, the same
    # convention `create-github-app`'s own `config_dir()` and
    # `bin/builder-install` already follow.
    override = os.environ.get("BUILDER_CONFIG_DIR")
    return pathlib.Path(override) if override else pathlib.Path.home() / ".config" / "convivy"


def write_identity_file(cfg_dir: pathlib.Path, data: bytes) -> bool:
    """Write `data` to `cfg_dir`/`FILE_NAME`, mode 0600, atomically: leave an
    identical existing file alone, and replace a different one only by
    writing a new file and renaming it into place. `cfg_dir` is created,
    mode 0700, if missing. Raises `Refused` when `cfg_dir` is a symlink, or
    anything else that is not a plain directory.

    Returns whether anything was written. Runs with only the rights its
    caller already has — this never elevates privileges and never crosses an
    account boundary, the same discipline
    `bin/deliver-library-credentials`'s own `_deliver_batch` uses for a
    destination under some other account's home.
    """
    if cfg_dir.is_symlink() or (cfg_dir.exists() and not cfg_dir.is_dir()):
        raise Refused(f"refusing to use {cfg_dir}: it is not a plain directory. Nothing was written.")
    if not cfg_dir.is_dir():
        cfg_dir.mkdir(mode=0o700, parents=True)
    dest = cfg_dir / FILE_NAME
    try:
        fd = os.open(str(dest), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        fd = None
    existing = None
    if fd is not None:
        try:
            if stat.S_ISREG(os.fstat(fd).st_mode):
                with os.fdopen(fd, "rb") as handle:
                    existing = handle.read()
            else:
                os.close(fd)
        except OSError:
            try:
                os.close(fd)
            except OSError:
                pass
    if existing == data:
        return False
    tmp = cfg_dir / (FILE_NAME + ".writing")
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    wfd = os.open(str(tmp), os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    with os.fdopen(wfd, "wb") as out:
        out.write(data)
    os.replace(tmp, dest)
    return True
