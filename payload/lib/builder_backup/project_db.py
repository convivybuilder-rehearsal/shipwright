"""`project-db`: a registered project's own declared database, and the Postgres clusters a
project's database can be declared on.

**THIS MODULE IS DECLARATIONS AND CLUSTERS ALONE.** A project registers a database by
declaring it, and `pg-cluster` records where a cluster lives and who connects to it; neither
action runs `pg_dump` — that is `build_project_db`'s own job, in `sets.py`, which runs it
against a snapshot exported from a transaction held open for the whole dump, as the cluster's
own role `settings.define_cluster` recorded.

**THE REGISTRY IS THE ONE SOURCE OF TRUTH FOR WHAT IS DECLARED.** This module never writes to
it; `fetch_registry` reads it over the Library's own `GET /registry` (protocol section 6.8),
and every other function here reads what that call returned, or settings this install already
holds. `project-db accept` and `apply_requests`'s own reconciliation (`reconcile`) both read a
fresh copy on every call, never a cached one — the same reasoning `engine.should_write_monthly`
already applies to a bucket's own listing: the registry's current state, not a local record of
it, decides whether a declaration still stands.

**A DECLARATION IS A REQUEST, NEVER APPLIED ON ITS OWN.** `declared_databases` only reads what
a project's row names; nothing happens to it until `project-db accept` records a set, or
`reconcile` stops one whose backing in the registry has gone (see each function's own
docstring for the refusals and the entity rule).
"""

from __future__ import annotations

import json
import os
import pwd
import sqlite3
import stat
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import settings as settings_mod

PROG = "builder-backup"

# The Library's own fixed address, as every other off-site caller in this codebase names it
# (`payload/bin/builder-backup`'s own LIBRARY_URL, `bin/sync-knowledge-index`'s own).
LIBRARY_URL = "http://127.0.0.1:8100"

# `bin/sync-knowledge-index`'s own credential name, minted by `jobs/library.toml`'s `prepare`
# into every entity's own agents account and, on a single-account install, into the operator's
# own home (which the Library already runs as there) — see `registry_token_path`'s own
# docstring for where root reads its copy.
REGISTRY_READER_TOKEN_NAME = "agent-platform-registry-reader-token"

# `bin/deliver-library-credentials`'s own `REGISTRY_READER_ROOT_NAME`, duplicated here for the
# reason every name shared across the `bin`/`payload` boundary already is in this codebase:
# `payload/` ships to adopters without `bin/`, so neither side can import the other's copy.
ROOT_REGISTRY_READER_TOKEN_NAME = "registry-reader-token"

# The reason recorded on a project-db set whose registry entity no longer matches the one
# `project-db accept` last recorded — `engine.run`'s own generic `blocked_reason` early exit
# reports this verbatim, and it is also what this module's own docstrings quote.
ENTITY_CHANGED_REASON = (
    "the project's entity changed; re-accept it with builder-backup project-db accept")


class RegistryUnreachable(Exception):
    """The project registry could not be read, or did not answer with a list of projects."""


# -- reading the registry -----------------------------------------------------------------------

def registry_token_path(system: str | None, prefix: Path, install_shape: str | None) -> Path | None:
    """Where this process can read the Library's own registry-reader credential, or `None`
    when there is nowhere to read it from.

    **Single account** (`system` is `None`): this process already is the account the Library
    itself runs as (company decision 0025 point 5 runs the Library as the operator there), so
    its own `~/.orient-control/agent-platform-registry-reader-token` already holds it, no
    delivery step needed.

    **Root-administered, three-account shape**: `bin/deliver-library-credentials` places the
    very same bytes at a fixed root path, `{prefix}/etc/registry-reader-token`, because that
    shape's own root-run review launcher needs to read it as root too (see that script's own
    "ON THE THREE-ACCOUNT SHAPE..." section).

    **Root-administered, two-account shape**: nothing ever places a root-owned copy —
    `deliver-library-credentials` only does that `if three_account` — and root has no
    account's own `.orient-control` to read either, since shape two has no `reviewers`
    account and so nothing root-run ever needed one delivered there. This returns `None`
    rather than inventing a path nothing writes to; `apply_requests` then skips reading the
    registry for this poll, the same way it already skips everything when no backup token is
    present."""
    if system is None:
        return Path.home() / ".orient-control" / REGISTRY_READER_TOKEN_NAME
    if install_shape == "three":
        return prefix / "etc" / ROOT_REGISTRY_READER_TOKEN_NAME
    return None


def fetch_registry(token_path: Path, library_url: str = LIBRARY_URL) -> list[dict]:
    """Every project row the Library's `GET /registry` answers with (`registry_rows`). Raises
    `RegistryUnreachable` naming no path under a home directory, on anything short of a parsed
    registry document — a missing or unreadable token file included, so a
    caller never needs to check `token_path.is_file()` itself first."""
    try:
        token = token_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise RegistryUnreachable(f"the registry-reader credential could not be read: {exc}") from exc
    if not token:
        raise RegistryUnreachable("the registry-reader credential file is empty")
    request = urllib.request.Request(
        f"{library_url}/registry", method="GET",
        headers={"Library-Protocol": "1", "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        raise RegistryUnreachable(f"the Library answered {exc.code} to GET /registry") from exc
    except urllib.error.URLError as exc:
        raise RegistryUnreachable(f"the Library could not be reached: {exc}") from exc
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise RegistryUnreachable(f"the registry answer could not be parsed: {exc}") from exc
    if not isinstance(parsed, dict):
        raise RegistryUnreachable("the registry answer was not a registry document")
    return registry_rows(parsed)


def registry_rows(document: dict) -> list[dict]:
    """One row per project in `document`, the registry document `GET /registry` serves: an
    object keyed by project slug, beside `_`-prefixed metadata keys such as `_scopes`, which are
    not projects. Each row is the project's own entry with its slug added as `slug`."""
    return [{**entry, "slug": slug} for slug, entry in document.items()
            if not slug.startswith("_") and isinstance(entry, dict)]


def make_registry_fetch(token_path: Path | None,
                        library_url: str = LIBRARY_URL) -> Callable[[], list[dict]] | None:
    """A zero-argument callable `apply_requests` can call for a fresh registry read, or `None`
    when `token_path` is `None` — see `registry_token_path`'s own docstring for when that is."""
    if token_path is None:
        return None
    return lambda: fetch_registry(token_path, library_url)


# -- reading a project's own row ------------------------------------------------------------------

def _project_slug(row: dict) -> str | None:
    slug = row.get("slug")
    return slug if isinstance(slug, str) and slug else None


def _project_entity(row: dict) -> str | None:
    """The project's entity: the row's `entity`, which the registry holds as one name or null,
    or `None` when it is null, empty or not a string -- the plan's "has exactly one non-empty
    entity" rule."""
    entity = row.get("entity")
    return entity if isinstance(entity, str) and entity else None


def _is_archived(row: dict) -> bool:
    """Whether the registry marks the project archived: its `lifecycle` is `archived`."""
    return row.get("lifecycle") == "archived"


def _declared_entries(row: dict) -> list[dict]:
    """Every well-shaped `{database, cluster}` entry `row`'s own `backup_databases` names,
    silently skipping a malformed one — the registry is the one source of truth, but a row this
    reads is not this install's own data to refuse by raising on; `project-db accept` reports a
    specific declaration's own absence by name when asked to accept it."""
    declared = row.get("backup_databases")
    if not isinstance(declared, list):
        return []
    found = []
    for entry in declared:
        if not isinstance(entry, dict):
            continue
        database, cluster = entry.get("database"), entry.get("cluster")
        if (isinstance(database, str) and settings_mod.DATABASE_NAME.fullmatch(database)
                and isinstance(cluster, str) and cluster):
            found.append({"database": database, "cluster": cluster})
    return found


def _rows_by_slug(registry_rows: list[dict]) -> dict[str, dict]:
    return {slug: row for row in registry_rows if (slug := _project_slug(row)) is not None}


# -- declared_databases and the waiting list --------------------------------------------------

def declared_databases(registry_rows: list[dict]) -> list[dict]:
    """Every `{project, database, cluster}` any row in `registry_rows` declares, archived
    projects included: the waiting list (below) is for an operator deciding whether to accept
    a declaration, and an archived project's own declaration is still worth seeing there, even
    though `project-db accept` itself refuses one (see `accept`)."""
    found = []
    for row in registry_rows:
        slug = _project_slug(row)
        if slug is None:
            continue
        for entry in _declared_entries(row):
            found.append({"project": slug, **entry})
    return found


def waiting_declarations(registry_rows: list[dict], data: dict) -> list[dict]:
    """Every declaration `declared_databases` finds that no recorded set in `data["sets"]`
    matches on project, database and cluster key alike — what `apply_requests` reports as
    waiting for an operator to run `project-db accept` on. A set id already carries the
    project and database (`settings_mod.project_db_set_id`), so this reads the recorded set's
    own `cluster` field for the third part of the match: a second declaration of a name
    already accepted on another cluster stays listed, as does a declaration whose cluster key
    the operator changed after accepting it. Changes nothing."""
    sets = data["sets"]
    found = []
    for d in declared_databases(registry_rows):
        entry = sets.get(settings_mod.project_db_set_id(d["project"], d["database"]))
        if entry is None or entry.get("cluster") != d["cluster"]:
            found.append(d)
    return found


# -- accepting a declaration --------------------------------------------------------------------

def accept(data: dict, registry_rows: list[dict], project: str, database: str) -> str:
    """Record `project-db:<project>:<database>` in `data`, applying the plan's own six
    refusals in order, after a first check that `project` is a slug, and return the set id.
    Raises `settings_mod.SettingsError`, one line, naming no path under a home directory, on
    the first refusal that applies:

    0. `project` is not a slug (`settings_mod.PROJECT_SLUG`): the registry's file loader allows
       any non-empty key, and the slug becomes part of the set's bucket prefix;
    1. the project's row is missing, archived, or does not name exactly one entity;
    2. the project's row declares the named database more than once (on different clusters);
    3. the project's row does not declare the named database at all;
    4. the declaration's own cluster is not configured;
    5. a set already holds the declaration's own cluster key: for a PostgreSQL cluster, only
       when it also names the same database, for another project (named in the refusal) —
       several databases may share one server; for a SQLite source, any other set at all,
       whatever its label and whichever project declares it, the same project included, since
       the key names one file (named in the refusal);
    6. (adding the set id to Orient's own backup token is the caller's own next step, not
       this function's — see `add_backup_set`, called separately so a test can check each in
       isolation)."""
    if not settings_mod.PROJECT_SLUG.fullmatch(project):
        raise settings_mod.SettingsError(
            f"project {project!r} is not a slug a project may be backed up under: a lowercase "
            f"letter followed by lowercase letters, digits or hyphens")
    rows = _rows_by_slug(registry_rows)
    row = rows.get(project)
    if row is None:
        raise settings_mod.SettingsError(f"no project {project!r} in the registry")
    if _is_archived(row):
        raise settings_mod.SettingsError(f"project {project!r} is archived")
    entity = _project_entity(row)
    if entity is None:
        raise settings_mod.SettingsError(
            f"project {project!r} does not declare exactly one entity")
    matches = [e for e in _declared_entries(row) if e["database"] == database]
    if len(matches) > 1:
        clusters = ", ".join(repr(e["cluster"]) for e in matches)
        raise settings_mod.SettingsError(
            f"project {project!r} declares database {database!r} more than once, on "
            f"clusters {clusters}; each declared database needs its own name")
    if not matches:
        raise settings_mod.SettingsError(
            f"project {project!r} does not declare database {database!r}")
    declared = matches[0]
    cluster_key = declared["cluster"]
    cluster_cfg = settings_mod.cluster_entry(data, cluster_key)
    if cluster_cfg is None:
        raise settings_mod.SettingsError(f"cluster {cluster_key!r} is not configured")
    is_sqlite = settings_mod.cluster_engine(cluster_cfg) == "sqlite"
    set_id = settings_mod.project_db_set_id(project, database)
    for other_id, other_entry in data["sets"].items():
        if other_id == set_id:
            continue
        if settings_mod.parse_project_db_set_id(other_id) is None:
            continue
        if other_entry.get("cluster") != cluster_key:
            continue
        if is_sqlite:
            raise settings_mod.SettingsError(
                f"{cluster_key!r} already backs up {other_id!r}; to give the file a new "
                f"label, run `project-db remove` on it first")
        if other_entry.get("database") == database:
            raise settings_mod.SettingsError(
                f"database {database!r} on cluster {cluster_key!r} is already backed up for "
                f"project {other_entry.get('project')!r}")
    settings_mod.record_project_db_accept(data, set_id, project=project, database=database,
                                          cluster=cluster_key, entity=entity)
    return set_id


# -- reconciling an already-accepted set against the registry's current state -------------------

def _still_declared(row: dict | None, database: str) -> bool:
    return row is not None and not _is_archived(row) and any(
        e["database"] == database for e in _declared_entries(row))


def reconcile(data: dict, registry_rows: list[dict]) -> dict[str, dict]:
    """For every `project-db` set recorded in `data`, apply the plan's own "Accepting a
    declaration" rules against `registry_rows`' current state, mutating `data` in place:

    - **gone** (the project has left the registry, is archived, or no longer declares this
      database): the set is turned off (`settings_mod.enable_set(..., False)`), which
      `engine.run` reports as `off`, and `settings_mod.PROJECT_DB_GONE_REASON` is recorded as
      its `blocked_reason`, so a `set_enabled` request that turns it back on before the next
      poll still builds nothing.
    - **entity changed** (the project still declares the database, but its registry row now
      names a different entity than the one recorded at accept): a `blocked_reason` is
      recorded, read by `engine.run`'s generic early exit to report the set `failed` with
      that one line, without attempting to build it; the recorded entity itself is left
      untouched — only `project-db accept` ever changes it.
    - neither: a `blocked_reason` is cleared if one was recorded (the registry's entity has
      reverted to the one already on file) — this reconciliation is a pure function of the
      registry's own current state each poll, never a sticky one a past poll's failure must be
      reversed by hand.

    Returns `{set_id: {"off": bool, "blocked_reason": str | None}}` for every set this call
    changed, for the caller to log; a set already in the state this call would leave it in is
    left out."""
    rows = _rows_by_slug(registry_rows)
    changed: dict[str, dict] = {}
    for set_id, entry in list(data["sets"].items()):
        parsed = settings_mod.parse_project_db_set_id(set_id)
        if parsed is None:
            continue
        project, database = parsed
        row = rows.get(project)
        if not _still_declared(row, database):
            gone = settings_mod.PROJECT_DB_GONE_REASON
            if entry.get("enabled") or entry.get("blocked_reason") != gone:
                settings_mod.enable_set(data, set_id, False)
                settings_mod.record_blocked(data, set_id, gone)
                changed[set_id] = {"off": True, "blocked_reason": gone}
            continue
        entity = _project_entity(row)
        reason = ENTITY_CHANGED_REASON if entity != entry.get("entity") else None
        if entry.get("blocked_reason") != reason:
            settings_mod.record_blocked(data, set_id, reason)
            changed[set_id] = {"off": False, "blocked_reason": reason}
    return changed


# -- adding the accepted set to Orient's own backup token ----------------------------------------

# Orient's own token store, and the one entry kind this module ever touches in it — duplicated
# from `bin/place-backup-token`'s own names, for the reason every name shared across the
# `bin`/`payload` boundary already is in this codebase: `payload/` ships to adopters without
# `bin/`, so neither side can import the other's copy.
BACKUP_TOKEN_KIND = "backup"


def orient_tokens_path(home: Path) -> Path:
    return home / ".local" / "state" / "orient" / "api-tokens.json"


def add_backup_set(tokens_path: Path, set_id: str) -> bool:
    """Add `set_id` to the existing `kind == "backup"` entry's own `backup_sets` in
    `tokens_path`, preserving every other entry and every other field of that one untouched —
    never `bin/place-backup-token`'s own `ensure_store_entry`, which recomputes the whole list
    from `entities` and would drop this id again the next time it runs: project-db sets are not
    derived from `entities` at all (`settings_mod.project_db_owning_account`'s own docstring).
    Returns whether anything was written; raises `settings_mod.SettingsError`, naming no path
    under a home directory, when `tokens_path` holds no such entry yet — minting one is
    `bin/place-backup-token`'s own job, which `project-db accept`'s caller runs first."""
    try:
        raw = json.loads(tokens_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise settings_mod.SettingsError(f"Orient's backup token could not be read: {exc}") from exc
    if not isinstance(raw, dict):
        raise settings_mod.SettingsError("Orient's token store does not hold a JSON object")
    for secret, entry in raw.items():
        if isinstance(entry, dict) and entry.get("kind") == BACKUP_TOKEN_KIND:
            backup_sets = entry.get("backup_sets")
            current = list(backup_sets) if isinstance(backup_sets, list) else []
            if set_id in current:
                return False
            raw[secret] = {**entry, "backup_sets": current + [set_id]}
            settings_mod.write_private(
                tokens_path, (json.dumps(raw, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                0o600)
            return True
    raise settings_mod.SettingsError("Orient holds no backup token to add this set to yet")


# -- pg-cluster add: the three checks before a cluster is saved ---------------------------------

def _run_psql(psql: Path, socket_dir: Path, port: int, role: str, password_file: Path | None,
             query: str) -> tuple[bool, str]:
    env = dict(os.environ)
    if password_file is not None:
        env["PGPASSFILE"] = str(password_file)
    try:
        result = subprocess.run(
            [str(psql), "-h", str(socket_dir), "-p", str(port), "-U", role, "-d", "postgres",
             "-tAc", query],
            capture_output=True, text=True, env=env, timeout=15)
    except OSError as exc:
        return False, str(exc)
    if result.returncode != 0:
        return False, (result.stderr.strip().splitlines()[-1] if result.stderr.strip()
                       else f"psql exited {result.returncode}")
    return True, result.stdout.strip()


def check_cluster_connection(bin_dir: Path, socket_dir: Path, port: int, role: str,
                            password_file: Path | None,
                            run_query: Callable[[Path, Path, int, str, Path | None, str],
                                                tuple[bool, str]] = _run_psql) -> str | None:
    """`None` when all three of the plan's own checks pass; otherwise one line naming the first
    that failed. `run_query` is injectable so a test can stand in for a real `psql` and a real
    server (this slice ships with no live PostgreSQL to test against)."""
    psql = bin_dir / "psql"
    if not psql.is_file():
        return f"no psql at {psql}"
    ok, version_or_why = run_query(psql, socket_dir, port, role, password_file, "SELECT version()")
    if not ok:
        return f"could not read the server version: {version_or_why}"
    ok, membership_or_why = run_query(
        psql, socket_dir, port, role, password_file,
        "SELECT pg_has_role(current_user, 'pg_read_all_data', 'MEMBER')")
    if not ok:
        return f"could not check pg_read_all_data membership: {membership_or_why}"
    if membership_or_why != "t":
        return f"{role!r} is not a member of pg_read_all_data"
    return None


def check_offsite_account(account: str, entities: list[str], system: str | None,
                          operator_account: str | None = None) -> str | None:
    """`None` when `account` runs an off-site job on this install, so a set accepted onto a
    cluster or source it owns will actually be built: any account at all on a single-account
    install, where there is only one; on a root-administered install the Library's own account,
    Orient's own, one of `entities`' own agents accounts (never a reviewers account, which runs
    no off-site job), or `operator_account` itself when the operator's own off-site backup job
    is on and `install.json` records that account. Otherwise one line naming the accounts that
    do — the check `pg-cluster add` and `sqlite-db add` both run before saving an entry."""
    if system is None:
        return None
    if operator_account is not None and account == operator_account:
        return None
    qualifying = sorted({settings_mod.owning_account(set_id, entities, system=system)
                         for set_id in settings_mod.all_set_ids(entities)})
    if account not in qualifying:
        return (f"{account!r} runs no off-site job on this install; use one of: "
               f"{', '.join(qualifying)}")
    return None


def check_sqlite_source(file: Path, account: str) -> str | None:
    """`None` when all three of the SQLite databases section's own checks pass, in order:
    `file` is a regular file, never a symlink; it is owned by `account`; and it can be opened
    read-only and its schema read. Otherwise one line naming the first that failed — never a
    SQLite error message verbatim, which can itself name the file."""
    try:
        info = file.lstat()
    except OSError as exc:
        return f"{file} could not be read: {exc}"
    if not stat.S_ISREG(info.st_mode):
        return f"{file} is not a regular file"
    try:
        owner = pwd.getpwuid(info.st_uid).pw_name
    except KeyError:
        owner = None
    if owner != account:
        return f"{file} is owned by {owner!r}, not {account!r}"
    try:
        conn = sqlite3.connect(f"file:{file}?mode=ro", uri=True, timeout=5)
        try:
            conn.execute("SELECT name FROM sqlite_master").fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return f"{file} could not be opened as a SQLite database"
    return None


def role_creation_sql(role: str, password: str) -> tuple[str, str]:
    """The two statements `pg-cluster add` prints for the operator to run by hand, creating a
    LOGIN role with exactly the reach a dump needs — never run by this module itself, which
    holds no superuser credential."""
    return (
        f"CREATE ROLE {role} LOGIN PASSWORD '{password}';",
        f"GRANT pg_read_all_data TO {role};",
    )
