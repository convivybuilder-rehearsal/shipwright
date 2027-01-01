"""Settings, the operator's public key and bucket credentials for builder-backup's
off-site commands: `key`, `credential` and `set`, plus the bucket-setup report.

**WHERE THINGS LIVE.** On a single-account install there is no administrator, so
everything lives under the operator's own state directory, operator-owned: the
settings file and the public key at mode 0600 in `{state}/builder-offsite/`, and
each bucket's credential at mode 0600 in `{state}/builder-offsite/buckets/`.

On an install with an administrator (two and three accounts), the settings and
the public key are root-owned, so an agents account cannot edit them: mode 0644
in a mode-0755 `{prefix}/backup/`, world-readable so each set's own account can
still read what it backs up to. A bucket credential, by contrast, lives in the
home of the one account that owns every set naming that bucket — never root's
own directory — at `{home}/.local/state/builder-offsite/buckets/`, mode 0600 in
a mode-0700 directory, written by a child this process drops to that account's
uid and gid before it touches anything there. No account may hold a credential
for another account's bucket, so `assign_bucket` refuses a `set` whose account
disagrees with another set already using the same bucket, and this module never
writes a credential it has not first worked out a single owning account for.

**NOTHING HERE RUNS A BACKUP.** `set` only records what a later run will read:
whether a set is on, which bucket it writes to, and retention values that
`builder-backup retention` (a later slice) applies to the bucket's lifecycle
rules. `bucket_setup_report` only prints what the operator does by hand on the
provider's own console; this module holds no credential able to do any of it.

**THE OPERATOR'S OWN CREDENTIAL AND THE PRIVATE KEY ARE NEVER STORED.** `key_new`
and `key_use` keep only the public half; the private key and `key_new`'s
passphrase are returned for the caller to print once, never written to disk.
"""

from __future__ import annotations

import json
import os
import pwd
import re
import sys
from pathlib import Path

from . import crypt, s3

PROG = "builder-backup"


class SettingsError(Exception):
    """An off-site settings, key or credential operation that did not succeed, in words."""


class EntitiesInvalid(SettingsError):
    """The root install's record has no readable, valid entities list."""


# install.json's key naming the operator account whose own off-site backup job
# is on, duplicated from `bin/account_entities.py` for the reason above: this
# module ships to adopters under payload/ and cannot import bin/.
OPERATOR_OFFSITE_BACKUP_KEY = "operator_offsite_backup"


def read_operator_offsite_account(install_json: Path) -> str | None:
    """The operator account `install_json` records for the operator off-site
    backup job, or `None` when absent or unusable — the job format's own
    `account = "operator"` resolves to this name, and is off while this is
    `None`. Never raises."""
    try:
        doc = json.loads(install_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    value = doc.get(OPERATOR_OFFSITE_BACKUP_KEY)
    if not isinstance(value, str) or not value:
        return None
    if value in (".", "..") or any(
            c in "/\\" or ord(c) < 0x20 or ord(c) == 0x7f for c in value):
        return None
    return value


# -- entities and accounts ---------------------------------------------------

# Duplicated from bin/account_entities.py's own ENTITY_NAME and account_pairs,
# the same way payload/bin/builder-update's own copy is (see that file's own
# comment beside its copy): this module ships to adopters under payload/,
# which cannot import bin/.
ENTITY_NAME = re.compile(r"[a-z][a-z0-9-]*")


def read_entities(install_json: Path) -> list[str]:
    """`account_entities.read_entities`'s own rule, duplicated for the reason
    above: a missing file, or one whose object has no `entities` key, means a
    single entity named `default`; anything else that is not a non-empty list
    of distinct lower-case names raises `EntitiesInvalid`, naming `install_json`."""
    try:
        doc = json.loads(install_json.read_text(encoding="utf-8"))
    except FileNotFoundError:
        doc = {}
    except (OSError, ValueError) as exc:
        raise EntitiesInvalid(f"{install_json} cannot be read: {exc}") from exc
    if not isinstance(doc, dict):
        raise EntitiesInvalid(f"{install_json} does not hold a JSON object")
    entities = doc.get("entities", ["default"])
    if not (isinstance(entities, list) and entities
            and all(isinstance(e, str) and ENTITY_NAME.fullmatch(e) for e in entities)
            and len(set(entities)) == len(entities)):
        raise EntitiesInvalid(
            f"{install_json} lists entities as {entities!r}, not as distinct lower-case names")
    return entities


def account_pairs(entities: list[str]) -> list[tuple[str, str]]:
    """`account_entities.account_pairs`'s own rule, duplicated for the same reason:
    the bare `agents`/`reviewers` with one entity, `<entity>-agents`/
    `<entity>-reviewers` otherwise."""
    if len(entities) == 1:
        return [("agents", "reviewers")]
    return [(f"{entity}-agents", f"{entity}-reviewers") for entity in entities]


# Duplicated from bin/install-privileged's own LIBRARY_ACCOUNT_NAMES,
# ORIENT_ACCOUNT_NAMES and BOSUN_ACCOUNT_NAMES, for the same reason: this
# module cannot import bin/. GATEWAY_ACCOUNT_NAMES is the Bosun's own shared-
# service account, the one `jobs/llm-gateway.toml` runs the model gateway
# as — never an entity's own, since no entity controls the one gateway
# every entity calls through.
LIBRARY_ACCOUNT_NAMES = {"Darwin": "_library", "Linux": "library"}
ORIENT_ACCOUNT_NAMES = {"Darwin": "_orient", "Linux": "orient"}
GATEWAY_ACCOUNT_NAMES = {"Darwin": "_bosun", "Linux": "bosun"}


def all_set_ids(entities: list[str]) -> list[str]:
    """Every set id a root-administered install with `entities` has, library,
    archives, orient and gateway-spend first, then each entity's knowledge
    and agent-runs sets in `entities`' own order."""
    ids = ["library", "archives", "orient", "gateway-spend"]
    for entity in entities:
        ids += [f"knowledge:{entity}", f"agent-runs:{entity}"]
    return ids


def owning_account(set_id: str, entities: list[str], *, system: str) -> str:
    """The account that owns `set_id`'s data on a root-administered install.
    Refused, naming `set_id`, when it is not one of `entities`' own sets.

    Never called for a `project-db` set, which is not derived from `entities` at all: its
    owning account is whichever account the project's own cluster records
    (`project_db_owning_account`), read from settings rather than guessed from the id."""
    if set_id not in all_set_ids(entities):
        raise SettingsError(f"{set_id!r} is not a set this install has")
    if set_id in ("library", "archives"):
        return LIBRARY_ACCOUNT_NAMES[system]
    if set_id == "orient":
        return ORIENT_ACCOUNT_NAMES[system]
    if set_id == "gateway-spend":
        return GATEWAY_ACCOUNT_NAMES[system]
    _kind, _, entity = set_id.partition(":")
    pairs = dict(zip(entities, account_pairs(entities)))
    return pairs[entity][0]


# -- project-db: a registered project's own declared database ----------------

# The set id's own kind, `project-db:<project>:<database>` — distinct from every other kind's
# id, which never embeds a second colon: a project slug matches `^[a-z][a-z0-9-]*$`
# (`account_entities`'s own rule for a project slug, shared with an entity name) and so holds
# no colon of its own, but `database` is validated separately (`DATABASE_NAME`) and is read as
# everything after the project's own first colon, never split further — a database name is
# never itself required to avoid a colon, since nothing here ever splits on a second one.
PROJECT_DB_KIND = "project-db"

# A declared database name: 1 to 63 characters of letters, digits, '_' and '-' — the plan's
# own rule. Never '/' or '..', the same reasoning BUCKET_ID and CLUSTER_KEY apply, since this
# reaches a set id and, through it, a bucket key prefix.
DATABASE_NAME = re.compile(r"[A-Za-z0-9_-]{1,63}")

# A project slug a project-db set may be accepted for: the Library's own rule for a slug a crew
# registers under. The Library's registry file loader checks only that a key is a non-empty
# string, so an operator-loaded file can hold a key with '/' that registration would refuse.
# The slug reaches the set's bucket prefix, `project-db/<project>/<database>`, and through it the
# lifecycle rules `retention` writes, so a '/' in it could make one set's expiry rule match
# another set's copies.
PROJECT_SLUG = re.compile(r"[a-z][a-z0-9-]*")


def project_db_set_id(project: str, database: str) -> str:
    return f"{PROJECT_DB_KIND}:{project}:{database}"


def parse_project_db_set_id(set_id: str) -> tuple[str, str] | None:
    """`(project, database)` when `set_id` is a `project-db` set id, else `None` — the project
    is everything between the kind's own first colon and the next, the database everything
    after that: a project slug holds no colon of its own, so this never misreads one split
    where a database name might (in principle) have held a colon were it not already refused
    by `DATABASE_NAME`."""
    kind, _, rest = set_id.partition(":")
    if kind != PROJECT_DB_KIND or ":" not in rest:
        return None
    project, _, database = rest.partition(":")
    # Only a slug and a database name as `project-db accept` records them: the pair becomes the
    # bucket prefix `project-db/<project>/<database>` and, through `retention`, a lifecycle rule's
    # filter. An id typed by hand into `set bucket` or `set retention`, or edited into settings,
    # with a '/' or '..' in it is therefore never a project-db set, so it gets no prefix and no rule.
    if not PROJECT_SLUG.fullmatch(project) or not DATABASE_NAME.fullmatch(database):
        return None
    return project, database


def project_db_owning_account(data: dict, set_id: str) -> str:
    """The account that owns `set_id`'s data: whichever account `pg-cluster add` recorded for
    the cluster this project-db set was accepted onto (`entry["cluster"]`), never a name
    derived from the set id or `entities` — a project's own entity decides nothing about which
    OS account runs its dump (see `record_project_db_accept`)."""
    entry = data["sets"].get(set_id)
    if entry is None:
        raise SettingsError(f"{set_id!r} is not a set this install has")
    cluster_key = entry.get("cluster")
    cluster = data.get("clusters", {}).get(cluster_key) if cluster_key else None
    if cluster is None:
        raise SettingsError(f"{set_id!r} names no configured cluster")
    return cluster["account"]


def set_owning_account(data: dict, set_id: str, entities: list[str], *, system: str) -> str:
    """The account that owns any set on a root-administered install: a `project-db` set's
    through its cluster (`project_db_owning_account`), every other kind's through `entities`
    (`owning_account`)."""
    if parse_project_db_set_id(set_id) is not None:
        return project_db_owning_account(data, set_id)
    return owning_account(set_id, entities, system=system)


# -- clusters: where a project-db set's own dump connects, and runs as whom --

# A cluster key, the same shape a bucket id takes (BUCKET_ID): lower-case letters, digits and
# '-', starting with a letter or digit, never '/' or '..' — it reaches a settings dict key and,
# through `project_db_set_id`'s own entries, nothing it cannot already hold, but validated here
# anyway since nothing else checks it before it is used to build a path (`--password-file`).
CLUSTER_KEY = re.compile(r"[a-z0-9][a-z0-9-]*")


def cluster_engine(entry: dict) -> str:
    """"postgres" or "sqlite": an entry with no `engine` key is PostgreSQL (the SQLite
    declarations and clusters slice's own rule, predating this field — see `define_cluster`
    and `define_sqlite_source`)."""
    return entry.get("engine") or "postgres"


def _refuse_cluster_key_engine_conflict(data: dict, key: str, this_engine: str) -> None:
    """Refuses `key` for `this_engine` when it already names a cluster or source of the other
    engine: one key names one thing, so `pg-cluster add` and `sqlite-db add` each refuse a key
    the other already uses, rather than silently replacing its entry."""
    existing = data.get("clusters", {}).get(key)
    if existing is not None and cluster_engine(existing) != this_engine:
        raise SettingsError(
            f"{key!r} already names a {cluster_engine(existing)} source; a key may not be "
            f"used by both engines")


def define_cluster(data: dict, key: str, *, account: str, socket_dir: str, port: int,
                   role: str, password_file: str | None, bin_dir: str) -> None:
    """Record one Postgres cluster's own connection, by key — never a credential: the entry
    names an account, a socket directory, a port, a role and a bin directory to run `pg_dump`
    from, and the path of a password file already living in that account's own home (or `None`
    under peer authentication), never a password itself. `pg-cluster add`'s own caller has
    already run the three checks the plan names before calling this; this function only shapes
    and stores what passed them. Refuses a key already naming a SQLite source
    (`_refuse_cluster_key_engine_conflict`); otherwise re-saving the same key corrects its
    entry, as it always has."""
    if not CLUSTER_KEY.fullmatch(key):
        raise SettingsError(
            f"{key!r} is not a valid cluster key: lower-case letters, digits and '-', "
            f"starting with a letter or digit")
    if not isinstance(port, int) or isinstance(port, bool) or port <= 0:
        raise SettingsError("--port must be a positive integer")
    _refuse_cluster_key_engine_conflict(data, key, "postgres")
    data.setdefault("clusters", {})[key] = {
        "account": account, "socket_dir": socket_dir, "port": port, "role": role,
        "password_file": password_file, "bin_dir": bin_dir,
    }


def define_sqlite_source(data: dict, key: str, *, account: str, file: str) -> None:
    """Record one SQLite database's own file, by key — the SQLite databases section's own
    `sqlite-db add`. Refuses a key already naming a PostgreSQL cluster
    (`_refuse_cluster_key_engine_conflict`) and a file already named by another SQLite key: one
    file is named by at most one key, so giving it a new label means removing the old one first
    (`remove_cluster`). Re-saving the same key corrects its entry, as `define_cluster` already
    does for its own engine."""
    if not CLUSTER_KEY.fullmatch(key):
        raise SettingsError(
            f"{key!r} is not a valid cluster key: lower-case letters, digits and '-', "
            f"starting with a letter or digit")
    _refuse_cluster_key_engine_conflict(data, key, "sqlite")
    for other_key, entry in data.get("clusters", {}).items():
        if other_key != key and cluster_engine(entry) == "sqlite" and entry.get("file") == file:
            raise SettingsError(f"{file!r} is already named by {other_key!r}")
    data.setdefault("clusters", {})[key] = {"engine": "sqlite", "account": account, "file": file}


def cluster_entry(data: dict, key: str) -> dict | None:
    return data.get("clusters", {}).get(key)


def remove_cluster(data: dict, key: str) -> bool:
    """Forget cluster `key`; False when there was none. Refused while any project-db set still
    names it: such a set would have no owning account, so no account's run or status would
    report it at all."""
    users = sorted(set_id for set_id, entry in data.get("sets", {}).items()
                   if parse_project_db_set_id(set_id) is not None and entry.get("cluster") == key)
    if users:
        raise SettingsError(f"cluster {key!r} is still used by {', '.join(users)}; "
                            f"run `project-db remove` on each first")
    return data.get("clusters", {}).pop(key, None) is not None


def record_project_db_accept(data: dict, set_id: str, *, project: str, database: str,
                             cluster: str, entity: str) -> None:
    """Record a successful `project-db accept`: the set is turned on, with no bucket yet (so it
    reports `no_bucket` until a person assigns one), and `blocked_reason` is cleared — a fresh
    accept always resolves whatever blocked the previous one, since it always reads and records
    the registry's current entity (see `record_blocked`)."""
    entry = set_entry(data, set_id)
    entry.update({"enabled": True, "project": project, "database": database,
                 "cluster": cluster, "entity": entity, "blocked_reason": None})


# The blocked reason `project_db.reconcile` records when a set's backing has left the registry.
# It is recorded beside turning the set off, so a later `set_enabled` (an agent's included) that
# turns the set back on still builds nothing; `engine.run` reports a set that is off with this
# reason as `off`, the plan's own report for a set whose backing is gone.
PROJECT_DB_GONE_REASON = (
    "the project no longer declares this database in the registry; re-accept it with "
    "builder-backup project-db accept once it does")


def record_blocked(data: dict, set_id: str, reason: str | None) -> None:
    """Record (or clear, with `None`) the reason `engine.run` reports a project-db set `failed`
    without attempting to build it — `apply_requests`'s own reconciliation against the registry,
    never `project-db accept`, which only ever clears it (by recording a fresh one along with
    the rest of a successful accept)."""
    set_entry(data, set_id)["blocked_reason"] = reason


def installed_shape(install_json: Path) -> str | None:
    """The two- or three-account shape recorded at `install_json`'s own
    "shape" key (written only by `bin/install-privileged`), or `None` on a
    single-account install, which writes no such file, or one with no
    "shape" key, or an unreadable one.

    This is a different question from `read_entities`'s: an install can name
    several entities (or default to one) under any shape, but only this
    tells `run` and `--status --json` whether an account's own settings and
    public key live at this account's own off-site directory (single
    account) or at the root-owned, world-readable one under `--prefix`
    (two or three accounts) — the one thing those two commands need to know
    before `offsite_layout`'s own euid check would apply, since both run as
    the owning account itself, never as root."""
    try:
        doc = json.loads(install_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    shape = doc.get("shape")
    return shape if shape in ("two", "three") else None


def account_ids(name: str) -> tuple[int, int, str]:
    """(uid, gid, home) for the system account `name`."""
    try:
        info = pwd.getpwnam(name)
    except KeyError:
        raise SettingsError(
            f"there is no account {name!r} on this machine. Create it with "
            f"bin/provision-accounts first.") from None
    return info.pw_uid, info.pw_gid, info.pw_dir


# -- where things live -------------------------------------------------------

OFFSITE_DIRNAME = "builder-offsite"
BUCKETS_DIRNAME = "buckets"
SETTINGS_FILENAME = "settings.json"
PUBLIC_KEY_FILENAME = "operator-public-key.asc"
PRIVILEGED_SETTINGS_SUBDIR = "backup"

# Overridable the same way payload/bin/builder-update's own PRIVILEGED_PREFIX
# is: a test cannot really own a file at the real /opt/builder.
PRIVILEGED_PREFIX = Path(os.environ.get("BUILDER_BACKUP_PRIVILEGED_PREFIX") or "/opt/builder")

# The operator-owned opt-in record on a single-account install, relative to the
# operator's home: the file `bin/install-jobs --single-account`,
# `bin/uninstall-builder` and `payload/bin/builder-update` all read for
# `follow_shipwright_main`, since a single-account install writes no root-owned
# `install.json` under its prefix.
SINGLE_ACCOUNT_INSTALL_JSON = Path(".config") / "convivy" / "install.json"


def single_account_install_json(home: str | Path) -> Path:
    """The operator's own opt-in record on a single-account install:
    `{home}/.config/convivy/install.json`. Two- and three-account installs read
    root's `<prefix>/install.json` instead."""
    return Path(home) / SINGLE_ACCOUNT_INSTALL_JSON


def privileged_settings_dir(prefix: Path = PRIVILEGED_PREFIX) -> Path:
    """Two- and three-account layout: the root-owned settings directory."""
    return prefix / PRIVILEGED_SETTINGS_SUBDIR


def credential_dir_under(offsite_dir: Path) -> Path:
    """Where one account's own bucket credentials live, given its own
    `builder-offsite` directory — the operator's on a single account, or
    `{home}/.local/state/builder-offsite` on two and three accounts (see
    `account_offsite_dir`)."""
    return offsite_dir / BUCKETS_DIRNAME


def account_offsite_dir(home: Path) -> Path:
    """The owning account's own `builder-offsite` directory, under its home,
    on two and three accounts."""
    return home / ".local" / "state" / OFFSITE_DIRNAME


# -- writing settings, the key and a credential, each at an exact mode ------

def ensure_dir(path: Path, mode: int) -> None:
    """`path` exists at exactly `mode`, regardless of umask or a prior run.

    `Path.mkdir(parents=True)` creates a missing ancestor at the default
    permissions a umask alone decides, never at `mode` (the documented
    behaviour of `parents=True`); on a fresh account whose `~/.local/state`
    does not exist yet, that left it more open than intended. So missing
    components are created one at a time instead, each then `chmod`'d to
    `mode` explicitly, the way `bin/install-jobs`'s `ensure_log_directories`
    builds a missing `~/.local/state` (security review)."""
    missing = []
    probe = path
    while not probe.exists():
        missing.append(probe)
        probe = probe.parent
    for component in reversed(missing):
        try:
            component.mkdir(mode=mode)
        except FileExistsError:
            pass
        os.chmod(component, mode)
    if path not in missing:
        os.chmod(path, mode)


def write_private(path: Path, data: bytes, mode: int) -> None:
    """Write `data` to `path` at exactly `mode`, by write-then-rename, so a
    reader never sees a partial file and a crash leaves no temporary one in
    its place."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if tmp.exists():
            tmp.unlink()
        raise


# -- the settings file -------------------------------------------------------

ADDRESS_STYLES = ("virtual", "path")


def default_set_settings() -> dict:
    return {"enabled": False, "bucket": None,
            "retention": {"daily_days": None, "monthly_months": None}, "price": None}


# The default price, reported for a set whose own entry carries no "price"
# (the common case: nothing sets one yet, since `set_price` is a later
# slice's request action). A run divides a set's stored_bytes by 2**30
# (a gigabyte of S3 storage is billed that way, not by 10**9) and multiplies
# by this, unless the entry's own "price" overrides it.
DEFAULT_PRICE = {"per_gb_month": 0.023, "currency": "USD"}


def set_price(entry: dict) -> dict:
    """The price to report for a set's own `entry`: what it records, or
    `DEFAULT_PRICE` when it records none."""
    return entry.get("price") or DEFAULT_PRICE


# An agent-runs set's own files over this many bytes are left out unless an
# include pattern names them (`sets.py`'s own `_agent_runs_pre_upload`).
DEFAULT_AGENT_RUNS_SIZE_CAP_BYTES = 20 * (1 << 20)


def include_patterns(entry: dict) -> list[str]:
    """The fnmatch patterns recorded on an agent-runs set's own `entry`: each
    adds a file its ordinary rules would otherwise leave out. Empty when none
    are recorded."""
    return list(entry.get("include_patterns") or [])


def size_cap_bytes(entry: dict) -> int:
    """The size, in bytes, over which an agent-runs set's own `entry` leaves a
    file out unless an include pattern names it: what `entry` recorded, or
    `DEFAULT_AGENT_RUNS_SIZE_CAP_BYTES` when it records none."""
    recorded = entry.get("size_cap_bytes")
    return recorded if recorded is not None else DEFAULT_AGENT_RUNS_SIZE_CAP_BYTES


def record_include_patterns(data: dict, set_id: str, patterns: list[str]) -> None:
    """Replace `set_id`'s own include patterns outright. Only ever on an
    agent-runs set, the only kind that reads them."""
    if not set_id.startswith("agent-runs:"):
        raise SettingsError("include patterns can only be recorded on an agent-runs set")
    set_entry(data, set_id)["include_patterns"] = list(patterns)


def record_size_cap(data: dict, set_id: str, size_cap: int) -> None:
    """Record `set_id`'s own size cap. Only ever on an agent-runs set, the
    only kind that reads one."""
    if not set_id.startswith("agent-runs:"):
        raise SettingsError("a size cap can only be recorded on an agent-runs set")
    if size_cap <= 0:
        raise SettingsError("--bytes must be a positive number of bytes")
    set_entry(data, set_id)["size_cap_bytes"] = size_cap


def default_settings() -> dict:
    return {"buckets": {}, "sets": {}, "clusters": {}}


def load_settings(path: Path) -> dict:
    if not path.exists():
        return default_settings()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SettingsError(f"{path} cannot be read: {exc}") from exc
    if (not isinstance(data, dict) or not isinstance(data.get("buckets", {}), dict)
            or not isinstance(data.get("sets", {}), dict)
            or not isinstance(data.get("clusters", {}), dict)):
        raise SettingsError(f"{path} does not hold the settings shape (buckets, sets, clusters)")
    data.setdefault("buckets", {})
    data.setdefault("sets", {})
    data.setdefault("clusters", {})
    return data


def save_settings(path: Path, data: dict, mode: int) -> None:
    write_private(path, (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"), mode)


def set_entry(data: dict, set_id: str) -> dict:
    """`data`'s own entry for `set_id`, created with defaults the first time it is named."""
    return data["sets"].setdefault(set_id, default_set_settings())


def define_bucket(data: dict, bucket_id: str, *, endpoint: str | None, region: str,
                  name: str, address_style: str, limit_bytes: int | None) -> None:
    if address_style not in ADDRESS_STYLES:
        raise SettingsError(f"--address-style must be one of {', '.join(ADDRESS_STYLES)}")
    if limit_bytes is not None and limit_bytes <= 0:
        raise SettingsError("--limit-bytes must be a positive number of bytes")
    if endpoint is not None:
        try:
            s3.check_endpoint(endpoint)
        except ValueError as exc:
            raise SettingsError(f"--endpoint {exc}") from None
    data["buckets"][bucket_id] = {
        "endpoint": endpoint, "region": region, "name": name,
        "address_style": address_style, "limit_bytes": limit_bytes,
    }


def bucket_users(data: dict, bucket_id: str) -> list[str]:
    """Every set id whose own `bucket` is `bucket_id`."""
    return [set_id for set_id, entry in data["sets"].items() if entry.get("bucket") == bucket_id]


def assign_bucket(data: dict, set_id: str, bucket_id: str, entities: list[str],
                  *, system: str | None) -> None:
    """Point `set_id` at `bucket_id`, refused when another set already using
    that bucket belongs to a different account: an account may hold no
    credential for another account's bucket, so two accounts' sets may never
    share one. `system` is `None` in operator (single-account) mode, where
    every set is the same account and this can never conflict."""
    if bucket_id not in data["buckets"]:
        raise SettingsError(f"no bucket {bucket_id!r} is defined; run `set bucket` first")
    if system is not None:
        this_account = set_owning_account(data, set_id, entities, system=system)
        for other in bucket_users(data, bucket_id):
            if other != set_id and set_owning_account(data, other, entities, system=system) != this_account:
                raise SettingsError(
                    f"bucket {bucket_id!r} already holds {other!r}, owned by a different "
                    f"account; an account may hold no credential for another account's bucket")
    set_entry(data, set_id)["bucket"] = bucket_id


def enable_set(data: dict, set_id: str, enabled: bool) -> None:
    set_entry(data, set_id)["enabled"] = enabled


def record_bucket_limit(data: dict, bucket_id: str, limit_bytes: int | None) -> None:
    """Replace `bucket_id`'s own limit alone, leaving its connection settings untouched —
    narrower than `define_bucket`, which `set bucket` uses to declare a bucket's connection and
    would otherwise need every other field re-sent just to change this one."""
    if bucket_id not in data["buckets"]:
        raise SettingsError(f"no bucket {bucket_id!r} is defined; run `set bucket` first")
    if limit_bytes is not None and limit_bytes <= 0:
        raise SettingsError("a bucket's limit must be a positive number of bytes, or null")
    data["buckets"][bucket_id]["limit_bytes"] = limit_bytes


def record_price(data: dict, set_id: str, *, per_gb_month: float, currency: str) -> None:
    """Record what a set's own report prices its storage at; `set_price` (above) is what a run
    reads back. `currency` is always `"USD"`, the only one the off-site status contract names."""
    if currency != "USD":
        raise SettingsError('price currency must be "USD"')
    if isinstance(per_gb_month, bool) or not isinstance(per_gb_month, (int, float)) or per_gb_month < 0:
        raise SettingsError("per_gb_month must be a non-negative number")
    set_entry(data, set_id)["price"] = {"per_gb_month": per_gb_month, "currency": currency}


def record_retention(data: dict, set_id: str, *, daily_days: int, monthly_months: int) -> None:
    """Record retention values `builder-backup retention` applies to the bucket's own
    lifecycle rules. Never on `agent-runs`, which never expires."""
    if set_id.startswith("agent-runs:"):
        raise SettingsError("agent-runs sets never expire; retention cannot be set on one")
    if daily_days <= 0 or monthly_months <= 0:
        raise SettingsError("--daily-days and --monthly-months must both be positive")
    set_entry(data, set_id)["retention"] = {"daily_days": daily_days, "monthly_months": monthly_months}


def record_applied_retention(data: dict, set_id: str, *, daily_days: int, monthly_months: int) -> None:
    """Record the retention values `builder-backup retention` has actually applied to the
    bucket's lifecycle rules for `set_id` — read back by `engine.retention_report` as
    `retention.daily_days`/`monthly_months`, never stored on a fresh set entry (see
    `default_set_settings`), so a set this was never run for still reports them as `None`."""
    set_entry(data, set_id)["retention_applied"] = {
        "daily_days": daily_days, "monthly_months": monthly_months}


# -- the key ------------------------------------------------------------------

def key_new(settings_dir: Path, file_mode: int) -> tuple[str, str, str]:
    """Make a key in a throwaway home; keep only the public half in
    `settings_dir`; return `(public_key, private_key, passphrase)` for the
    caller to print once. Neither the private key nor the passphrase is ever
    written to disk by this function."""
    public, private, passphrase = crypt.new_key()
    write_private(settings_dir / PUBLIC_KEY_FILENAME, public.encode("ascii"), file_mode)
    return public, private, passphrase


def key_use(settings_dir: Path, file: Path, file_mode: int) -> str:
    """Accept a public key made elsewhere, refused by `crypt.check_public_key`
    on the same grounds `key_new`'s own export could never produce. Returns
    its fingerprint."""
    fingerprint = crypt.check_public_key(file)
    write_private(settings_dir / PUBLIC_KEY_FILENAME, file.read_bytes(), file_mode)
    return fingerprint


# -- a bucket's own credential ------------------------------------------------

# A bucket id reaches credential_path unchanged, so it is bounded the same
# way ENTITY_NAME bounds an entity name: lower-case letters, digits and '-',
# starting with a letter or digit, never '/' or '..' (security review).
BUCKET_ID = re.compile(r"[a-z0-9][a-z0-9-]*")


def credential_path(credential_dir: Path, bucket_id: str) -> Path:
    if not BUCKET_ID.fullmatch(bucket_id):
        raise SettingsError(
            f"{bucket_id!r} is not a valid bucket id: lower-case letters, digits and '-', "
            f"starting with a letter or digit")
    return credential_dir / f"{bucket_id}.json"


def write_credential(credential_dir: Path, bucket_id: str, access_key: str, secret_key: str) -> None:
    path = credential_path(credential_dir, bucket_id)
    ensure_dir(credential_dir, 0o700)
    payload = json.dumps({"access_key": access_key, "secret_key": secret_key}, indent=2) + "\n"
    write_private(path, payload.encode("utf-8"), 0o600)


def read_credential(credential_dir: Path, bucket_id: str) -> dict | None:
    """`{"access_key": ..., "secret_key": ...}` for `bucket_id`, or `None`
    when this account holds no credential for it, or the file is not the
    shape `write_credential` writes."""
    path = credential_path(credential_dir, bucket_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not (isinstance(data, dict) and isinstance(data.get("access_key"), str)
            and isinstance(data.get("secret_key"), str)):
        return None
    return data


def list_credentials(credential_dir: Path) -> list[str]:
    if not credential_dir.is_dir():
        return []
    return sorted(p.stem for p in credential_dir.glob("*.json"))


def remove_credential(credential_dir: Path, bucket_id: str) -> bool:
    path = credential_path(credential_dir, bucket_id)
    if not path.exists():
        return False
    path.unlink()
    return True


# -- dropping from root to the owning account, for a credential write -------

def _drop_privileges(uid: int, gid: int) -> None:
    """Become `(uid, gid)` in THIS process, with no supplementary groups
    carried over. Called only in a child that is about to do nothing else but
    read and write into that account's own home.

    A no-op when this process is not root and already is `(uid, gid)`: on a
    single-account install the board account IS the operator, and
    `os.setgroups([])` needs root even to become the account the process
    already is. Not root and some other account's `(uid, gid)` still falls
    through to the real drop below, which fails exactly as it always has."""
    if os.getuid() != 0 and (os.getuid(), os.getgid()) == (uid, gid):
        return
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


def run_as_account(uid: int, gid: int, action, *, drop=None):
    """Run `action()` — a zero-argument callable returning a JSON-able value —
    in a child that has dropped to `(uid, gid)` first, and return what it
    returns, or raise `SettingsError` with what it raised.

    After the drop, and before `action()` runs, the child sets HOME, USER and
    LOGNAME to the home directory and name `pwd.getpwuid(uid)` reports for the
    dropped account, so anything in `action()` that resolves `Path.home()`
    writes under that account's own home rather than root's. A uid `pwd`
    cannot resolve is the child's error, never a fallback to the invoking
    process's environment; the parent's environment is never touched.

    The same privilege-dropping child runner `bin/stand-up-gateway` loads
    from `bin/deliver-library-credentials`, duplicated here for the same
    reason the entity and account-name tables above are: this module ships
    to adopters under `payload/`, which cannot import `bin/`. `drop` is
    injected so a test that cannot become another account can stub it.
    """
    if drop is None:
        drop = _drop_privileges
    read_fd, write_fd = os.pipe()
    sys.stdout.flush()
    sys.stderr.flush()
    pid = os.fork()
    if pid == 0:
        os.close(read_fd)
        try:
            drop(uid, gid)
            try:
                account = pwd.getpwuid(uid)
            except KeyError:
                raise SettingsError(
                    f"there is no account with uid {uid} on this machine") from None
            os.environ["HOME"] = account.pw_dir
            os.environ["USER"] = account.pw_name
            os.environ["LOGNAME"] = account.pw_name
            result = action()
            payload = json.dumps({"ok": True, "result": result}).encode("utf-8")
        except BaseException as exc:
            payload = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
        try:
            with os.fdopen(write_fd, "wb") as out:
                out.write(len(payload).to_bytes(8, "big"))
                out.write(payload)
        finally:
            os._exit(0)
    os.close(write_fd)
    with os.fdopen(read_fd, "rb") as inp:
        header = inp.read(8)
        size = int.from_bytes(header, "big") if header else 0
        data = inp.read(size) if size else b""
    os.waitpid(pid, 0)
    decoded = json.loads(data.decode("utf-8")) if data else {"ok": False,
                                                              "error": "the child reported nothing"}
    if not decoded.get("ok"):
        raise SettingsError(decoded.get("error") or "the child failed silently")
    return decoded.get("result")


# -- the bucket-setup report: steps for the operator, and two policy documents

def credential_policy(bucket_name: str) -> dict:
    """The least-privilege IAM policy for one bucket's own limited credential:
    put, get and list, never a delete of a version, a lifecycle change or a
    lock change."""
    resource = f"arn:aws:s3:::{bucket_name}"
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "BuilderBackupReadWrite",
                "Effect": "Allow",
                "Action": ["s3:PutObject", "s3:GetObject", "s3:GetObjectVersion",
                          "s3:ListBucket", "s3:ListBucketVersions"],
                "Resource": [resource, f"{resource}/*"],
            },
            {
                "Sid": "BuilderBackupNoDeleteOrConfigChange",
                "Effect": "Deny",
                "Action": ["s3:DeleteObject", "s3:DeleteObjectVersion",
                          "s3:PutLifecycleConfiguration",
                          "s3:PutBucketObjectLockConfiguration", "s3:PutBucketVersioning",
                          "s3:PutObjectRetention", "s3:BypassGovernanceRetention"],
                "Resource": [resource, f"{resource}/*"],
            },
        ],
    }


def bucket_no_overwrite_policy(bucket_name: str) -> dict:
    """Amazon's documented bucket policy refusing an upload with no
    `If-None-Match` header
    (https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes-enforce.html).
    It also refuses a copy into the bucket, since a copy uses the same
    `s3:PutObject` permission."""
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "DenyObjectUploadsWithoutIfNoneMatchHeader",
                "Effect": "Deny",
                "Principal": "*",
                "Action": "s3:PutObject",
                "Resource": f"arn:aws:s3:::{bucket_name}/*",
                "Condition": {"Null": {"s3:if-none-match": "true"}},
            },
        ],
    }


def bucket_setup_report(bucket_id: str, bucket: dict) -> dict:
    """What the operator does by hand for `bucket_id`, as a list of steps, and
    the two policy documents: the credential policy and the bucket's own
    no-overwrite policy. Never applied by this module, which holds no
    bucket-administering credential of its own."""
    name = bucket["name"]
    steps = [
        f"Create the bucket {name!r} (region {bucket['region']!r}) with versioning and "
        f"Object Lock both enabled. Object Lock can only be turned on when the bucket is "
        f"created, never added afterward.",
        "Set the bucket's default Object Lock retention to governance mode, never "
        "compliance: nothing on this machine needs to remove a backup early, and "
        "compliance mode would stop even the bucket's own administrator from doing so.",
        "Apply the bucket policy below. It refuses an upload with no If-None-Match "
        "header, so a backup can never silently overwrite an earlier one.",
        "Create one IAM user (or role) for this install's own limited credential, with "
        "no console access, and attach the credential policy below to it.",
        f"Mint an access key for that user, and add it with "
        f"`builder-backup credential add {bucket_id}`.",
    ]
    return {
        "bucket": bucket_id,
        "steps": steps,
        "credential_policy": credential_policy(name),
        "bucket_policy": bucket_no_overwrite_policy(name),
    }
