#!/usr/bin/env python3
"""claude_subs — the layout and rendering `sudo builder-claude-sub` and
`bin/install-privileged` share, so neither renders the copies under
`etc/claude-subs` differently from the other.

**The layout, under `<prefix>/etc/claude-subs`:**
  - `<sub>.token`: root, 0600, one per subscription, holding its token.
  - `assignments.json`: root, 0644, no token in it, read by another program
    besides this one — `entities` (every entity's name to its
    subscription's, defaulting to the entity's own name), `crews` (a moved
    crew's slug to its subscription's name) and `updated_at`, which changes
    only when `entities` or `crews` does.
  - `state.json`: root, 0600 — this tool's own record of what `assignments.json`
    has no key for: a moved crew's entity, and when each entity's or crew's
    rendered copy last actually changed.
  - `<role>/<entity>/default.token` and `<role>/<entity>/crews/<crew>.token`,
    for role `agents` and (on the three-account shape) `reviewers`: the
    rendered copies an account reads, root-owned, group that role's own
    account for `entity`, mode 0640, in a directory of the same group at
    0750. `claude-subs/` itself and each `<role>/` directory are root 0711,
    so an account can pass through to its own copy without listing another
    entity's.

`render_all` is the one function that writes any of the rendered copies,
the steward's own (below) included: it re-derives every one from
`assignments.json`, `state.json` and the `<sub>.token` slots, and is safe
to call on every install, update and `builder-claude-sub` run alike. Both
callers pass it the steward's `(share_from, gid)` or `None` alike, so
neither can render one half without the other.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import secrets
import stat

# Set by the caller the way `github-gate`'s own ROOT_UID/ROOT_GID are: real
# root on a real run, the calling test's own ids otherwise.
ROOT_UID = 0
ROOT_GID = 0

SUB_NAME = re.compile(r"[a-z][a-z0-9-]*")
CREW_SLUG = re.compile(r"[a-z][a-z0-9-]*")

SUBS_DIR = "etc/claude-subs"
ASSIGNMENTS_NAME = "assignments.json"
STATE_NAME = "state.json"
ASSIGNMENTS_KEYS = ("entities", "crews", "updated_at")


class Refused(Exception):
    """Something the operator has to decide about. Never a stack trace."""


def subs_dir(prefix: str) -> str:
    return os.path.join(prefix, SUBS_DIR)


def sub_token_path(prefix: str, sub: str) -> str:
    return os.path.join(subs_dir(prefix), f"{sub}.token")


def assignments_path(prefix: str) -> str:
    return os.path.join(subs_dir(prefix), ASSIGNMENTS_NAME)


def state_path(prefix: str) -> str:
    return os.path.join(subs_dir(prefix), STATE_NAME)


def role_dir(prefix: str, role: str) -> str:
    return os.path.join(subs_dir(prefix), role)


# --- the steward's own slot (platform decision 0121) -----------------------
#
# ONE TOKEN FILE, NEVER ONE PER ENTITY: there is exactly one steward account,
# which belongs to no entity, so its slot sits at `steward/default.token`
# rather than under `<role>/<entity>/` the way an agents or reviewers
# account's own copy does.

STEWARD_DIR = "steward"


def steward_dir(prefix: str) -> str:
    return os.path.join(subs_dir(prefix), STEWARD_DIR)


def steward_token_path(prefix: str) -> str:
    return os.path.join(steward_dir(prefix), "default.token")


def render_steward(prefix: str, share_from: str, gid: int) -> bool:
    """The steward's own Claude-subscription slot: assigned to `share_from`'s
    own subscription, read fresh from `assignments.json`'s `entities` map on
    every call — never written there, since the steward names no entity of
    its own — so moving `share_from`'s subscription moves the steward's copy
    too. `gid` is the group this slot is readable through: the steward
    account's own primary gid, except on the two-account shape, where the
    steward is that shape's own operator and has no dedicated group, so the
    caller passes the single entity's `agents` account's own gid instead.
    Returns whether this call changed what is on disk."""
    make_dir_mode(subs_dir(prefix), 0o711)
    assignments = read_assignments(prefix)
    sub = assignments["entities"].get(share_from, share_from)
    token = read_file(sub_token_path(prefix, sub), require_mode=0o600)
    if token:
        make_dir_mode(steward_dir(prefix), 0o750, gid)
    return _write_or_remove(steward_token_path(prefix), token, 0o640, gid)


def entity_dir(prefix: str, role: str, entity: str) -> str:
    return os.path.join(role_dir(prefix, role), entity)


def default_token_path(prefix: str, role: str, entity: str) -> str:
    return os.path.join(entity_dir(prefix, role, entity), "default.token")


def crew_dir(prefix: str, role: str, entity: str) -> str:
    return os.path.join(entity_dir(prefix, role, entity), "crews")


def crew_token_path(prefix: str, role: str, entity: str, crew: str) -> str:
    return os.path.join(crew_dir(prefix, role, entity), f"{crew}.token")


# The original reviewers Claude-token slot's own path, relative to the
# prefix, from before this module existed: `install-privileged`'s own
# `CLAUDE_SLOT`/`claude_slot_rel`,
# duplicated here only so `render_all` can keep it mirrored without
# importing its sibling, the same way `LIBRARY_ACCOUNT_NAMES` is duplicated
# between `install-privileged` and `provision-accounts`. A single source of
# truth is not available here; the two are checked to agree in
# `tools/test_install_privileged.py`.
OLD_REVIEWERS_SLOT = "etc/reviewers-claude-token"

# `github-gate`'s own marker suffix, duplicated for the same reason
# `OLD_REVIEWERS_SLOT` is: `ensure_slots` (`install-privileged`) places an
# empty slot with a marker beside it, exactly like a credential slot
# `github-gate` places, and `render_all` removes that marker the same way
# `place_key` does, the first time it fills the slot with a real token.
NEEDED_SUFFIX = ".needed"


def old_reviewers_slot_rel(entity: str, entities: list[str]) -> str:
    return OLD_REVIEWERS_SLOT if len(entities) == 1 else f"etc/{entity}-reviewers-claude-token"


def valid_sub(name: str) -> bool:
    return bool(SUB_NAME.fullmatch(name))


def valid_crew(name: str) -> bool:
    return bool(CREW_SLUG.fullmatch(name))


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --- reading and writing the root-owned files under claude-subs/ -----------

def _token() -> str:
    return secrets.token_hex(8)


def write_atomic(path: str, data: bytes, mode: int, gid: int | None = None) -> None:
    """Write `data` to `path` owned by root, group `gid` (ROOT_GID when not
    given), by write-then-rename. Duplicated from `install-privileged`'s own
    `write_atomic`, so this module needs nothing from its sibling."""
    tmp = f"{path}.tmp-{_token()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            os.fchown(f.fileno(), ROOT_UID, ROOT_GID if gid is None else gid)
            os.fchmod(f.fileno(), mode)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        if os.path.lexists(tmp):
            os.unlink(tmp)
        raise


def read_file(path: str, *, require_mode: int | None = None) -> bytes | None:
    """`path`'s bytes, or None when it does not exist. Refused when it is not
    a regular file root alone owns, or (when `require_mode` is given) does
    not read exactly that mode — the same fail-closed reading
    `github-gate.read_slot` already gives a credential slot."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(st.st_mode):
        raise Refused(f"{path} is not a regular file. Nothing was changed.")
    if st.st_uid != ROOT_UID:
        raise Refused(f"{path} is not owned by root (owner uid {st.st_uid}). Nothing was changed.")
    if require_mode is not None and stat.S_IMODE(st.st_mode) != require_mode:
        raise Refused(f"{path} must be mode {require_mode:04o} (it is "
                      f"{stat.S_IMODE(st.st_mode):04o}). Nothing was changed.")
    with open(path, "rb") as f:
        return f.read()


def make_dir_mode(path: str, mode: int, gid: int | None = None) -> None:
    """A directory at `path`, root-owned, group `gid` (ROOT_GID when not
    given), at exactly `mode`. Created if absent; refused, never corrected,
    on any other mismatch — the same idempotent-or-refuse rule
    `install-privileged`'s own `ensure_run_register_socket_dir` already
    applies to a per-entity directory it owns.

    A new directory gets its group and mode under a temporary name and is
    then renamed into place. A session stops on a directory it cannot read,
    so one must never be visible before its group and mode are set."""
    gid = ROOT_GID if gid is None else gid
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        tmp = f"{path}.new-{_token()}"
        os.mkdir(tmp, 0o700)
        try:
            os.chown(tmp, ROOT_UID, gid)
            os.chmod(tmp, mode)
            os.rename(tmp, path)
        except BaseException:
            os.rmdir(tmp)
            raise
        return
    if stat.S_ISLNK(st.st_mode):
        raise Refused(f"refusing {path}: it is a symlink. Nothing was changed.")
    if not stat.S_ISDIR(st.st_mode):
        raise Refused(f"refusing {path}: it exists and is not a directory. Nothing was changed.")
    actual = (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode))
    wanted = (ROOT_UID, gid, mode)
    if actual != wanted:
        raise Refused(
            f"refusing {path}: it already exists with owner={st.st_uid} group={st.st_gid} "
            f"mode={oct(stat.S_IMODE(st.st_mode))}, not owner={ROOT_UID} group={gid} "
            f"mode={oct(mode)}. Resolve by hand. Nothing was changed.")


def ensure_etc_passthrough(prefix: str) -> None:
    """Widen `<prefix>/etc`'s mode so an account can pass through to its own
    copy under `etc/claude-subs`, adding no read or write bit.

    Every creator of `etc` — `github-gate`'s own `place_key`, and
    `install-privileged`'s `install_two` and `install_three` — makes it mode
    0700, root-only, which blocks every other account's path into
    `etc/claude-subs` regardless of what mode this module gives the tree
    beneath it. Only the execute bits are added, group and other; a mode
    that already carries them is left unchanged, and no read or write bit is
    ever added, so no file directly in `etc` (each already 0600 or 0644 on
    its own) becomes newly listable or writable. `etc` itself is created at
    0711 on the rare caller that reaches this before `etc` exists at all
    (`--ensure-service-sockets` against a minimal install record)."""
    path = os.path.join(prefix, "etc")
    if not os.path.lexists(path):
        make_dir_mode(path, 0o711)
    st = os.lstat(path)
    current = stat.S_IMODE(st.st_mode)
    wanted = current | 0o011
    if current != wanted:
        os.chmod(path, wanted)


def read_assignments(prefix: str) -> dict:
    path = assignments_path(prefix)
    raw = read_file(path, require_mode=0o644)
    if raw is None:
        return {"entities": {}, "crews": {}, "updated_at": None}
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise Refused(f"{path} is not JSON ({exc}). Nothing was changed.")
    if not isinstance(data, dict) or set(data) - set(ASSIGNMENTS_KEYS):
        raise Refused(f"{path} may name only {', '.join(ASSIGNMENTS_KEYS)}. Nothing was changed.")
    entities = data.get("entities", {})
    crews = data.get("crews", {})
    if (not isinstance(entities, dict) or not all(isinstance(v, str) for v in entities.values())
            or not isinstance(crews, dict) or not all(isinstance(v, str) for v in crews.values())):
        raise Refused(f"{path}'s entities and crews must map names to subscription names. "
                      f"Nothing was changed.")
    return {"entities": dict(entities), "crews": dict(crews), "updated_at": data.get("updated_at")}


def write_assignments(prefix: str, entities: dict, crews: dict) -> dict:
    """Write `assignments.json`, keeping `updated_at` exactly as it was when
    `entities` and `crews` are byte-for-byte what is already recorded there,
    and setting it to now otherwise — so a reader watching `updated_at`
    sees it change only when the content a reader actually cares about
    does."""
    existing = read_assignments(prefix)
    updated_at = existing["updated_at"] if (existing["entities"] == entities
                                            and existing["crews"] == crews) else now_iso()
    payload = {"entities": entities, "crews": crews, "updated_at": updated_at}
    out = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_atomic(assignments_path(prefix), out, 0o644)
    return payload


def read_state(prefix: str) -> dict:
    path = state_path(prefix)
    raw = read_file(path, require_mode=0o600)
    default = {"crews": {}, "changed": {"entities": {}, "crews": {}}}
    if raw is None:
        return default
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise Refused(f"{path} is not JSON ({exc}). Nothing was changed.")
    if not isinstance(data, dict) or set(data) - {"crews", "changed"}:
        raise Refused(f"{path} may name only crews and changed. Nothing was changed.")
    crews = data.get("crews", {})
    changed = data.get("changed", {})
    if not isinstance(crews, dict) or not isinstance(changed, dict):
        raise Refused(f"{path} is shaped unlike this tool's own record. Nothing was changed.")
    entities_changed = changed.get("entities", {})
    crews_changed = changed.get("crews", {})
    if not isinstance(entities_changed, dict) or not isinstance(crews_changed, dict):
        raise Refused(f"{path} is shaped unlike this tool's own record. Nothing was changed.")
    return {"crews": dict(crews),
            "changed": {"entities": dict(entities_changed), "crews": dict(crews_changed)}}


def write_state(prefix: str, state: dict) -> None:
    out = (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8")
    write_atomic(state_path(prefix), out, 0o600)


def sub_state(prefix: str, sub: str) -> str:
    """`"missing"` (no slot), `"empty"` (a slot with no token placed) or
    `"filled"`."""
    token = read_file(sub_token_path(prefix, sub), require_mode=0o600)
    if token is None:
        return "missing"
    if not token:
        return "empty"
    return "filled"


# --- rendering ---------------------------------------------------------

def _would_change(path: str, token: bytes | None, mode: int) -> bool:
    """Whether rendering `token` to `path` would change what is on disk,
    without writing anything: the read-only half of `_write_or_remove`,
    called first so the change time is recorded before the write that
    would make it true, never after."""
    if not token:
        return os.path.lexists(path)
    old = read_file(path, require_mode=mode) if os.path.lexists(path) else None
    return old != token


def _write_or_remove(path: str, token: bytes | None, mode: int, gid: int) -> bool:
    """Render one token file from `token` (None or empty removes it instead).
    Returns whether this call actually changed what is on disk."""
    if not token:
        existed = os.path.lexists(path)
        if existed:
            os.unlink(path)
        return existed
    old = read_file(path, require_mode=mode) if os.path.lexists(path) else None
    if old == token:
        return False
    write_atomic(path, token, mode, gid=gid)
    return True


def render_all(prefix: str, entities: list[str], roles: tuple[str, ...], account_gid,
               steward: tuple[str, int] | None = None) -> tuple[list[str], list[str]]:
    """Re-derive every rendered copy under `claude-subs/` from
    `assignments.json`, `state.json` and the `<sub>.token` slots — the
    steward's own copy (`render_steward`) included, so a caller that renders
    one always renders the other.

    `roles` is the roles actually present on this shape (`("agents",)` on
    the two-account shape, `("agents", "reviewers")` on the three-account
    one). `account_gid(role, entity)` resolves that role's own account's
    primary gid for `entity`.

    `steward` is `(share_from, gid)` when the install names a steward
    account, `gid` being that account's own primary gid; `None` when it
    does not, which renders no steward copy at all and leaves one already
    on disk untouched.

    Returns the entities and crews whose rendered copy this call actually
    changed, and records `now_iso()` against each of them in `state.json`'s
    own `changed` record — the record `builder-claude-sub status` reads to
    find a live session that started before its assignment last changed.
    Safe to call with nothing assigned yet: it then creates the directories
    and changes nothing else.

    **Whenever a reviewers `default.token` is rendered with a token
    present, the same bytes go to that entity's original slot too**
    (`old_reviewers_slot_rel`), written only when its own bytes would
    change, exactly like every other rendered copy. **That slot is
    permanent: the review launcher reads it for every crew that has no token
    of its own**, so an entity's assignment moves its reviews. When this
    write takes it from empty or missing to holding a real token for the
    first time, the `.needed` marker beside it (placed the same way
    `github-gate.place_key` leaves one beside a key slot) is removed, the
    same way `place_key` removes its own.

    **`assignments.json`'s own `entities` map is extended first, before
    anything is rendered, to name every entity in `entities` that it does
    not already name, defaulting each to its own name** — its contract
    with the other program that reads it is that every entity is named,
    never only the ones moved off their own name. This also catches up a
    newly-added entity on the first call that sees it.

    **The change time is recorded in `state.json` before any rendered
    copy's bytes are touched, never after**: every copy this call is
    about to write is checked, read-only, against what is already on
    disk first (`_would_change`), `state.json` is written with `now_iso()`
    against whatever that found, and only then are the copies
    themselves written. An interruption between the two would otherwise
    lose the change time for good — the next call would find the bytes
    already match what it meant to write and record nothing.
    """
    make_dir_mode(subs_dir(prefix), 0o711)
    for role in roles:
        make_dir_mode(role_dir(prefix, role), 0o711)

    assignments = read_assignments(prefix)
    full_entities = dict(assignments["entities"])
    for entity in entities:
        full_entities.setdefault(entity, entity)
    if full_entities != assignments["entities"]:
        assignments = write_assignments(prefix, full_entities, assignments["crews"])
    state = read_state(prefix)

    # One (identity, role, path, token, gid) tuple per copy this call would
    # render, decided now so the same token and gid are used both to detect
    # a change below and to write it afterward.
    entity_plan = []
    for entity in entities:
        sub = assignments["entities"].get(entity, entity)
        token = read_file(sub_token_path(prefix, sub), require_mode=0o600)
        for role in roles:
            gid = account_gid(role, entity)
            path = default_token_path(prefix, role, entity)
            entity_plan.append((entity, role, path, token, gid))

    tracked: dict[str, set[str]] = {}
    crew_plan = []
    for crew, sub in assignments["crews"].items():
        entity = state["crews"].get(crew)
        if entity is None or entity not in entities:
            continue
        tracked.setdefault(entity, set()).add(crew)
        token = read_file(sub_token_path(prefix, sub), require_mode=0o600)
        for role in roles:
            gid = account_gid(role, entity)
            path = crew_token_path(prefix, role, entity, crew)
            crew_plan.append((crew, entity, role, path, token, gid))

    changed_entities: list[str] = []
    for entity, _role, path, token, _gid in entity_plan:
        if _would_change(path, token, 0o640) and entity not in changed_entities:
            changed_entities.append(entity)
    changed_crews: list[str] = []
    for crew, _entity, _role, path, token, _gid in crew_plan:
        if _would_change(path, token, 0o640) and crew not in changed_crews:
            changed_crews.append(crew)

    if changed_entities or changed_crews:
        now = now_iso()
        for entity in changed_entities:
            state["changed"]["entities"][entity] = now
        for crew in changed_crews:
            state["changed"]["crews"][crew] = now
        write_state(prefix, state)

    for entity, role, path, token, gid in entity_plan:
        if token:
            make_dir_mode(entity_dir(prefix, role, entity), 0o750, gid)
        _write_or_remove(path, token, 0o640, gid)
        if role == "reviewers" and token:
            old_path = os.path.join(prefix, old_reviewers_slot_rel(entity, entities))
            old_bytes = read_file(old_path, require_mode=0o600) if os.path.lexists(old_path) else None
            if old_bytes != token:
                write_atomic(old_path, token, 0o600)
                if not old_bytes:
                    marker = old_path + NEEDED_SUFFIX
                    if os.path.lexists(marker):
                        os.unlink(marker)

    for crew, entity, role, path, token, gid in crew_plan:
        if token:
            make_dir_mode(entity_dir(prefix, role, entity), 0o750, gid)
            make_dir_mode(crew_dir(prefix, role, entity), 0o750, gid)
        _write_or_remove(path, token, 0o640, gid)

    # Prune a crew's rendered copy once it is no longer in `assignments["crews"]`
    # (an `unassign-crew`, or a stale copy a prior run of this left behind), so
    # a reinstall never leaves a crew's old subscription readable by its account.
    for entity in entities:
        for role in roles:
            cdir = crew_dir(prefix, role, entity)
            if not os.path.isdir(cdir):
                continue
            wanted = {f"{crew}.token" for crew in tracked.get(entity, ())}
            for name in os.listdir(cdir):
                if name.endswith(".token") and name not in wanted:
                    os.unlink(os.path.join(cdir, name))

    if steward is not None:
        share_from, gid = steward
        render_steward(prefix, share_from, gid)

    return changed_entities, changed_crews
