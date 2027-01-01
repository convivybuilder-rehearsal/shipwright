"""The table of backup set kinds `builder-backup run` builds, and what each one builds.

**THIS IS THE TABLE SLICES 5 AND 6 EACH ADD A ROW TO.** `engine.py`'s own run loop reads it
and the dispatch in `all_set_specs` and `build_set` below, never a kind name spelled out in
`engine.py` itself — so adding `library`, `archives` (slice 5) or `agent-runs` (slice 6) means
adding a `SetKind` entry here, never touching the loop that drives one.

Seven kinds so far:

- `orient`: one set, id `orient`, no entity. An integrity-checked copy of Orient's own
  `control.db`, made with SQLite's backup API, exactly as `payload/bin/builder-backup`'s local
  `--orient-only` path makes one — but never written to disk unscrubbed until it has passed
  `PRAGMA integrity_check`, so a corrupt copy is never what gets encrypted.
- `knowledge`: one set per entity, id `knowledge:<entity>`, a verified git bundle of every ref
  in the knowledge repository (`git bundle create --all`, then `git bundle verify`) — the one
  repository every entity's own agents account can read, exactly as the local backup's own
  `bundle_knowledge` makes one.
- `library`: one set, id `library`, no entity (slice 5). The Library's database, cold store and
  vector index, plus the credential and marker files under the Library account's own
  `~/.orient-control` and its `bosun-client-token` — everything a restore needs to put the
  Library's own account back exactly as it was.
- `archives`: one set, id `archives`, no entity (slice 5). The Archives' own database, cold and
  vector files, any sealed Depository volumes, and the blob refs the dated copy relies on.
- `agent-runs`: one set per entity, id `agent-runs:<entity>` (slice 6). Every finished run's
  transcript, run records, brief and tool-call log, and every session's handoff and drafts,
  under that entity's own agents account's `<root>/agent-runs/`. See "AGENT-RUNS OBJECTS ARE
  THEIR OWN BACKUPS" below.
- `gateway-spend`: one set, id `gateway-spend`, no entity. An integrity-checked copy of the
  model gateway's own spend record — the one SQLite file, `.local/state/gateway-spend/spend.db`,
  that holds every entity's calls through the gateway Builder installs — made the same way
  `orient`'s is, with `_copy_and_check_sqlite`. The manifest beside it also records the number
  of rows the copy's own `calls` table holds, so a restore can tell the copy it placed back
  matches (`build_gateway_spend`).
- `project-db`: one set per accepted declaration, id `project-db:<project>:<database>`, entity
  the one its project's registry row named when `project-db accept` recorded it. Unlike every
  other kind, its sets are not derived from `entities` at all — see `project_db_specs`, and
  `payload/lib/builder_backup/project_db.py`'s own module docstring for the declarations and
  clusters slice this depends on. `build_project_db` dispatches on the set's own cluster
  (`settings.cluster_engine`): `_build_project_db_postgres` (slice 2) runs `pg_dump` against a
  snapshot exported from a `REPEATABLE READ` transaction held open for the whole dump, as the
  cluster's own role — see its own docstring, and "PROJECT-DB IS THE ONE EXCEPTION TO 'NO PATH
  EVER REACHES...'" below; `_build_project_db_sqlite` (the SQLite databases section) copies the
  declared file with SQLite's own backup API instead, the same way `build_orient` already does.

## `agent-runs`: what it carries, and how it is keyed

**WHERE RUNS AND SESSIONS LIVE.** `<root>/agent-runs/<YYYY-MM-DD>/run-<id>/` or `sub-<id>/` for
a run, `<root>/agent-runs/<YYYY-MM-DD>/co-<name>-<HHMM>[-<n>]/` for a session — `<root>` is
`BuildInputs.agent_runs_root`, resolved by the caller (`payload/bin/builder-backup`), never
guessed here.

**A RUN IS FINISHED ONLY ONCE `outcome.json` EXISTS AND NOTHING IN ITS DIRECTORY HAS CHANGED
FOR A DAY** (`_run_finished`): files land after `outcome.json` is written: `docs_consulted.json`
in the same finalize, and `pr-link.json` whenever the dispatching session opens the pull request,
which can be hours later. A run is uploaded once and never read again, so it waits a day with
nothing new arriving; on a daily schedule that delays it by a day, well inside the 35 days
before agent-platform thins it. An unfinished run is skipped this pass.

**WHAT IS CARRIED, FOR A RUN** (`_run_included_files`): the fixed set of record, brief,
transcript and tool-call files named beside `_RUN_CARRIED_NAMES` and `_RUN_CARRIED_PROMPT_NAMES`
below; `detach.out.log` only when it differs from `transcript.jsonl` (both carry the same bytes
when agentctl's own tee wrote them, so the duplicate is dropped); nothing else — not `plugin/`,
`registry.json`, `project-instructions.md`, `zdotdir/`, `tool-session-marker`,
`meta.json.lock`, `cost-partial.json`, `claude_account`, nor any file this rule does not name.
**FOR A SESSION** (`_session_included_files`): every file, no curated list.

**EITHER WAY, A FILE OVER THE SIZE CAP IS LEFT OUT, AND AN INCLUDE PATTERN OVERRIDES BOTH
RULES.** `BuildInputs.agent_runs_size_cap_bytes` (20 MiB by default, `settings.size_cap_bytes`)
drops a file the rules above would otherwise carry; `BuildInputs.agent_runs_include_patterns`
(fnmatch, matched against the path relative to the run or session directory) adds back any file
either rule left out, cap included. A symlink, file or directory, is never followed: it is
simply left out of the walk, never raising and never counted against the cap.

**A RUN OBJECT IS KEYED BY ITS OWN ID, NEVER ITS CONTENT, AND UPLOADED AT MOST ONCE.**
Agent-platform's own retention thins a run directory after 35 days (keeping only its records)
and deletes it after 100, so keying by content would read the thinned copy as a new version.
The bucket's own listing of `<prefix>/runs/` decides what is already there — never a local
record, the same reasoning `engine.should_write_monthly` already applies to the monthly folder —
so a second pass uploads nothing for a run already uploaded, the local copy's own thinning
included.

**A SESSION OBJECT IS KEYED BY A DIGEST OF WHAT IT CARRIES, SINCE A SESSION DIRECTORY CHANGES
OVER ITS OWN LIFETIME.** `_content_digest` hashes each carried file's own relative path and
bytes, sorted, so an unchanged session's digest is the same next pass (nothing new to upload)
and a changed one's is not (a new version, the old one kept). The bucket's own listing of
`<prefix>/sessions/` decides which digests already exist, the same way.

**AGENT-RUNS OBJECTS ARE THEIR OWN BACKUPS, SO THE DATED COPY AND ITS MANIFEST CARRY NOTHING.**
Every other kind's `build` returns the files its own dated copy and manifest exist to protect;
`build_agent_runs` returns none, because each run or session object this kind uploads is
already a complete, independently restorable backup, named by its own id or digest rather than
by a date this run happens to run on. All of the real work — finding what is new, building each
object, and uploading it — happens in `_agent_runs_pre_upload`, before the (otherwise near-empty)
dated copy and its manifest, exactly as `archives`' own blobs are uploaded before its dated copy
(see "NEW BLOBS ARE UPLOADED BEFORE THE DATED COPY" below) — so `engine.py`'s own rule, that a
set's manifest is the last object it uploads, still holds: it is just that for this kind, the
manifest is bookkeeping for the one near-empty dated copy, never for the objects a restore
actually needs, each of which stands on its own.

**`library` AND `archives` SHARE ONE EXPORT.** Both come from one run of the Library's own
`backup_export.py`, never two: `LibraryExportCoordinator` below runs it once, lazily, the first
time either set's own `build_library` or `build_archives` asks for it, and caches the result for
whichever of the two asks second. Which flag it runs with, and whether it runs at all, depends on
both sets' own `enabled`/`bucket` state, which only `engine.run` can see before either set's build
is called — so `engine.run` builds the coordinator once, before its own per-set loop, and hands
it to both sets through `BuildInputs.library_export`.

**BLOBS ARE NOT PART OF THE DATED COPY.** The export's own `<out>/archives/blobs/<ref>` holds
every blob the Archives' dated copy relies on, named by its own content ref — the same shape
`archives/blobs/<first 2 chars>/<ref>.gpg` takes in the bucket. Every other file under
`<out>/archives/`, `manifest.json` and any sealed Depository volume included, is **not**
content-addressed and is backed up with the ordinary dated copy, the same way `orient`'s and
`knowledge`'s single file are: there is nothing in a volume's own name that would let a later
run tell "this is the same volume as last time" from "this is a new one with the same name", so
it is kept with the dated copy, never deduplicated against the bucket. A blob's name IS its own
content hash, so the bucket's own listing (never a local record) safely says which ones it
already holds — the same reasoning `engine.should_write_monthly` already applies to the monthly
folder. `build_archives` returns only the dated-copy files; `LibraryExportCoordinator.archives_payload`
separates the two, and `KINDS["archives"]`'s own `extra_manifest_fields` lists the blob refs in
the manifest.

**EACH DATED-COPY FILE KEEPS ITS OWN PLACE IN THE EXPORT'S SHAPE, UNDER `ARCHIVES_STAGING_SUBDIR`.**
`engine._backup_one` otherwise encrypts a kind's own dated-copy files by bare basename alone,
which would both lose the Depository's own `depository/<volume_id>.ldv` files their directory
and risk two files sharing one basename colliding. `build_archives` instead moves every
dated-copy file into the engine's own per-set staging directory, at its own path relative to the
export directory, under `ARCHIVES_STAGING_SUBDIR` — never bare at the top of staging, which
`engine.py` reserves for its own `manifest.json` and would otherwise collide with the export's
own file of that same name. `engine._backup_one` then encrypts and uploads each one keyed by
that same nested path (`pathlib.Path.relative_to(staging)`), so a restore can recover every
file's own place, `manifest.json` and the Depository's own files included — see `restore.py`'s
own `stage_archives_set`. Moved with `shutil.move`, never copied: the export directory and the
engine's own staging directory are both throwaway temp directories, normally on the same
filesystem, so this costs no extra disk even for a large file such as `cold.db`.

**NEW BLOBS ARE UPLOADED BEFORE THE DATED COPY, AND JUDGED AGAINST THE LIMIT WITH IT.** A
backup exists once its manifest does (`engine.py`'s own rule), so a blob upload that could fail
must happen before anything the manifest names is uploaded, never after: `KINDS["archives"]`'s
own `pre_upload` (see `SetKind` below) lists the bucket's `blobs/` prefix once to find which of
the export's blobs are new, reports their total size (source bytes plus `engine.py`'s own
`_backup_one` combines that with the dated copy's and the manifest's own encrypted size for one
limit check), and uploads them — only once that check has passed, and before the dated copy's
own files or its manifest reach the bucket at all.

**NO PATH EVER REACHES A RAISED `SetError`'S MESSAGE — EXCEPT `project-db`'S OWN.** Every other
kind's failed build reports one of its own fixed strings, never an interpolated `Path` and
never a subprocess's raw stderr, because that message reaches `builder-backup --status --json`
and the off-site run's own report verbatim, and the contract requires an `error` of one line
with no secret and no path inside a home directory. `build_project_db` is the one exception:
a dump that fails reports `psql`'s or `pg_dump`'s own first stderr line, since a cluster's own
connection and permission errors are what an operator actually needs to see to fix one — but
still one line, and still with any path under a home directory replaced before it is raised
(`_project_db_scrub_home`), so the no-secret, no-home-path half of the contract still holds.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import hashlib
import json
import os
import pathlib
import pwd
import re
import shutil
import sqlite3
import stat
import subprocess
import tarfile
import tempfile
from typing import Callable

from . import crypt, s3, settings as settings_mod


class SetError(Exception):
    """A set could not be built. One line, safe to report: see the module docstring."""


@dataclasses.dataclass(frozen=True)
class BuildInputs:
    """What a kind's own `build` function may read from, for the one set it was called for.
    A field a kind does not need is simply not read."""

    entity: str | None
    orient_db: pathlib.Path | None
    knowledge: pathlib.Path | None
    gateway_spend_db: pathlib.Path | None = None
    library_export: "LibraryExportCoordinator | None" = None
    agent_runs_root: pathlib.Path | None = None
    agent_runs_include_patterns: tuple[str, ...] = ()
    agent_runs_size_cap_bytes: int = settings_mod.DEFAULT_AGENT_RUNS_SIZE_CAP_BYTES
    # Read only by `build_project_db`, resolved by `engine._backup_one` from the set's own
    # entry (`project`, `database`) and `settings["clusters"][entry["cluster"]]`
    # (`project_db_cluster`: `account`, `socket_dir`, `port`, `role`, `password_file`,
    # `bin_dir` — never a password). `None`/empty for every other kind, which never recorded
    # these on its own entry.
    project_db_project: str | None = None
    project_db_database: str | None = None
    project_db_cluster: dict | None = None


@dataclasses.dataclass(frozen=True)
class PreUpload:
    """What a kind's own `pre_upload` hook found, before anything is uploaded: `extra_bytes` is
    the size, in bytes, of what `build` left out of the dated copy and `commit` is about to
    upload — added to the dated copy's and the manifest's own encrypted size for one limit
    check, in `engine._backup_one`. `commit` performs the upload itself, called only once that
    check has passed, and returns the extra fields the kind's own report needs."""

    extra_bytes: int
    commit: Callable[[], dict]


@dataclasses.dataclass(frozen=True)
class SetKind:
    kind: str
    expires: bool  # retention.expires in the report; see the contract.
    prefix: Callable[[str | None], str]  # entity -> this kind's own key prefix.
    build: Callable[[pathlib.Path, BuildInputs], list[pathlib.Path]]  # staging, inputs -> files.
    # Both `None` for every kind but `archives` and `agent-runs` (see the module docstring,
    # "BLOBS ARE NOT PART OF THE DATED COPY", "NEW BLOBS ARE UPLOADED BEFORE THE DATED COPY" and
    # "AGENT-RUNS OBJECTS ARE THEIR OWN BACKUPS"): `extra_manifest_fields` returns extra keys
    # `engine._backup_one` merges into the manifest it already builds. `pre_upload` runs once,
    # before the dated copy or the manifest are built at all, given the staging directory
    # (cleaned up by the caller regardless of how the run ends) and the run's own clock, to list
    # the bucket for what it already holds and report the size of what `build` deliberately left
    # out of the dated copy (`PreUpload.extra_bytes`, folded into `engine._backup_one`'s own
    # limit check); `PreUpload.commit` then uploads it, called only once that check has passed,
    # and before the dated copy's own files or its manifest.
    extra_manifest_fields: Callable[[BuildInputs], dict] | None = None
    pre_upload: Callable[
        [BuildInputs, "s3.Client", str, pathlib.Path, pathlib.Path, Callable[[], object]],
        "PreUpload",
    ] | None = None
    # `None` for every kind but `agent-runs`: extra keys `engine.run` merges into a set's own
    # status-report entry, from that set's own settings `entry` — generic in `engine.py`, which
    # never names a kind, the same way the two hooks above are.
    report_fields: Callable[[dict], dict] | None = None


@dataclasses.dataclass(frozen=True)
class SetSpec:
    """One set this install has, resolved from a `SetKind` and (for `knowledge`) an entity."""

    id: str
    kind: str
    entity: str | None
    expires: bool
    prefix: str


def _open_live(src: pathlib.Path) -> sqlite3.Connection:
    """A connection to the live database at `src`, opened read-only as `builder-backup`'s own local
    `copy_database` opens its source, and read once so that a refused open shows here.

    A WAL-mode database whose last connection has closed has neither `-wal` nor `-shm` beside
    it, and a rehearsal on macOS found a `mode=ro` open of such a database (Orient's, idle)
    refused with "unable to open database file", while a plain open of the same file succeeded.
    Whether `mode=ro` can create the missing `-shm` itself differs between SQLite builds, so a
    refused read-only open is retried once as a read-write open that never creates the file
    (`mode=rw`). That open may create `-wal` and `-shm` beside the source, as any reader of a
    WAL database does, and changes none of the source's pages: only SQLite's backup API reads
    through it. `immutable=1` is never used, because it would read wrongly if the service wrote
    during the copy."""
    live = None
    try:
        live = sqlite3.connect(f"file:{src}?mode=ro", uri=True, isolation_level=None, timeout=30)
        live.execute("SELECT count(*) FROM sqlite_master").fetchone()
        return live
    except BaseException as exc:
        if live is not None:
            live.close()
        # Only the refusal described above is retried. Any other error, a busy database's
        # "database is locked" included, is raised as it stands.
        if not (isinstance(exc, sqlite3.OperationalError)
                and "unable to open database file" in str(exc)):
            raise
    # mode=rw, never a bare URI: a bare open may create a missing file, so a source removed
    # between the caller's check and this retry would be backed up as an empty database.
    live = sqlite3.connect(f"file:{src}?mode=rw", uri=True, isolation_level=None, timeout=30)
    try:
        live.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except BaseException:
        live.close()
        raise
    return live


def _copy_and_check_sqlite(src: pathlib.Path | None, dst: pathlib.Path, *, what: str,
                           drop: tuple[str, ...] = ()) -> None:
    """Copy `src` into `dst` with SQLite's own backup API, then refuse to keep `dst` unless
    `PRAGMA integrity_check` on the copy reads back exactly `["ok"]`. The rows of every table in
    `drop` are deleted from a copy held in memory, which alone is then written to `dst`, so they
    never reach the disk. A table that is missing fails the set, as in `builder-backup`'s own
    local copy: it is not the database the drop was written for."""
    if src is None or not src.is_file():
        raise SetError(f"no {what} to back up")
    try:
        copy = sqlite3.connect(":memory:" if drop else dst, isolation_level=None)
        try:
            live = _open_live(src)
            try:
                live.backup(copy)
            finally:
                live.close()
            if not drop:
                # `live.backup` carries the source's own journal-mode setting into the copy
                # (it lives in the database header, not just the live connection) — WAL for a
                # source such as the model gateway's own spend record. Left alone, a later open
                # of `dst` for a read alone, this integrity_check included, would create a
                # `-wal`/`-shm` beside it; `builder-backup`'s own local `copy_database` already
                # resets this for the same reason.
                copy.execute("PRAGMA journal_mode = DELETE")
            integrity = [row[0] for row in copy.execute("PRAGMA integrity_check")]
            for table in drop:
                copy.execute(f"DELETE FROM {table}")
            if drop:
                copy.execute("VACUUM INTO ?", (str(dst),))
        finally:
            copy.close()
    except sqlite3.Error:
        # SQLite's own message can name the file, so it never reaches the report.
        dst.unlink(missing_ok=True)
        raise SetError(f"the {what} could not be copied") from None
    if integrity != ["ok"]:
        dst.unlink(missing_ok=True)
        raise SetError(f"the {what} failed integrity_check")
    os.chmod(dst, 0o600)


# `payload/bin/builder-backup`'s own `ORIENT_DROPPED`: each row holds one browser's push secret, and a
# restored install makes its own notification key, so none would work again.
ORIENT_DROPPED = ("push_subscriptions",)


def build_orient(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    dst = staging / "control.db"
    _copy_and_check_sqlite(inputs.orient_db, dst, what="Orient database", drop=ORIENT_DROPPED)
    return [dst]


# `gateway/spend_callback.py`'s own table, in the model gateway's spend record: one row per call
# through the gateway, from every entity.
GATEWAY_SPEND_DB_FILE = "spend.db"
GATEWAY_SPEND_MANIFEST_FILE = "gateway-spend-manifest.json"
GATEWAY_SPEND_TABLE = "calls"


def _gateway_spend_row_count(db_path: pathlib.Path) -> int:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return conn.execute(f"SELECT count(*) FROM {GATEWAY_SPEND_TABLE}").fetchone()[0]
    finally:
        conn.close()


def build_gateway_spend(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    """Copy the model gateway's own spend record with SQLite's own backup API
    (`_copy_and_check_sqlite`, the same function that already copies Orient's database), while
    the gateway writes to it. A second file beside the copy, `GATEWAY_SPEND_MANIFEST_FILE`
    (never `manifest.json`, which `engine.py` reserves for its own per-run upload manifest),
    records the number of rows the copy's own `calls` table holds, taken from the copy rather
    than the live file — `restore.place_gateway_spend_set`'s own check against it."""
    dst = staging / GATEWAY_SPEND_DB_FILE
    _copy_and_check_sqlite(inputs.gateway_spend_db, dst, what="gateway spend record")
    manifest = {"calls_row_count": _gateway_spend_row_count(dst)}
    manifest_path = staging / GATEWAY_SPEND_MANIFEST_FILE
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)
    return [dst, manifest_path]


def _bundle_knowledge(repo: pathlib.Path | None, dst: pathlib.Path) -> None:
    if repo is None or not (repo / ".git").exists():
        raise SetError("no knowledge repository to back up")
    git = ["git", "-C", str(repo)]
    made = subprocess.run([*git, "bundle", "create", str(dst), "--all"],
                          capture_output=True, text=True)
    if made.returncode != 0:
        raise SetError("git bundle create failed")
    checked = subprocess.run([*git, "bundle", "verify", str(dst)], capture_output=True, text=True)
    if checked.returncode != 0:
        dst.unlink(missing_ok=True)
        raise SetError("git bundle verify failed")
    os.chmod(dst, 0o600)


def build_knowledge(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    dst = staging / "knowledge.bundle"
    _bundle_knowledge(inputs.knowledge, dst)
    return [dst]


# -- the Library's own export, shared by `library` and `archives` ------------

@dataclasses.dataclass(frozen=True)
class LibraryExportInputs:
    """What one off-site run needs to call the Library's own `backup_export.py` once: its own
    interpreter and script, every `LIBRARY_*` environment variable its export reads the
    Library's live state, credential stores and TLS files from (`identity.py` and `mtls.py`),
    and the two places a restore needs copied verbatim from the Library account — its
    credential and marker files under `~/.orient-control`, and the Bosun's own
    `bosun-client-token`, which lives beside the Library's database instead (see
    `bin/deliver-library-credentials`). Resolved by the caller (`payload/bin/builder-backup`'s
    own `library_export_inputs`), the same way it already resolves `orient_db` and `knowledge`
    before calling `engine.run` — this module never guesses a path a job declaration already
    gives."""

    python: pathlib.Path
    export_script: pathlib.Path
    env: dict[str, str]  # every LIBRARY_* key `jobs/library.toml`'s own [environment] table
                        # sets, exactly as the export's own interface names them.
    orient_control_dir: pathlib.Path  # the Library account's own ~/.orient-control
    bosun_client_token: pathlib.Path  # {state}/library/bosun-client-token


# The two one-time idempotency markers `jobs/library.toml`'s own `prepare` writes beside its
# credentials, named directly rather than matched by a pattern — see
# `bin/deliver-library-credentials`'s own `NON_CREDENTIAL_MARKERS`, read from there since this
# module cannot import `bin/`. Neither ends in `-token`, so `*-token` would miss them.
_GRANTED_MARKERS = ("library-token-registry-read-granted", "library-client-token-post-draft-granted")


def _token_files(inputs: LibraryExportInputs) -> list[pathlib.Path]:
    """Every file the `library` set must carry so a restore can put the Library account's own
    credentials back: every `*-token` file directly under its `~/.orient-control` (never the
    whole directory — a single-account install's `~/.orient-control` also holds Orient's own
    files), the two markers above, and `bosun-client-token`, which lives beside the Library's
    database instead of under `~/.orient-control` at all."""
    found: list[pathlib.Path] = []
    control = inputs.orient_control_dir
    if control.is_dir():
        found += sorted(p for p in control.glob("*-token") if p.is_file())
        for name in _GRANTED_MARKERS:
            marker = control / name
            if marker.is_file():
                found.append(marker)
    if inputs.bosun_client_token.is_file():
        found.append(inputs.bosun_client_token)
    return found


def _export_sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_export_manifest(export_dir: pathlib.Path) -> bool:
    """Whether `export_dir/manifest.json` (the export's own manifest, format 1 — a different
    document from the one `engine._backup_one` builds for upload) exists and every file it
    lists is present with the SHA-256 it names. False for anything short of that: a missing
    manifest, a bad shape, a missing file, or a hash that does not match."""
    try:
        manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(manifest, dict) or manifest.get("format") != 1:
        return False
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        return False
    for entry in files:
        if not isinstance(entry, dict):
            return False
        rel, sha = entry.get("path"), entry.get("sha256")
        if not isinstance(rel, str) or not isinstance(sha, str):
            return False
        target = export_dir / rel
        if not target.is_file() or _export_sha256(target) != sha:
            return False
    return True


def _export_files(export_dir: pathlib.Path) -> list[pathlib.Path]:
    """Every regular file the export wrote under `export_dir`, other than its own manifest."""
    return [p for p in sorted(export_dir.rglob("*")) if p.is_file() and p.name != "manifest.json"]


# Where `build_archives` moves the Archives export's own dated-copy files, inside the engine's
# own per-set staging directory: never bare at the top of staging, which `engine.py` reserves
# for its own `manifest.json` and which the export's own file of that same name would otherwise
# collide with. See the module docstring, "EACH DATED-COPY FILE KEEPS ITS OWN PLACE...".
ARCHIVES_STAGING_SUBDIR = "export"


def _archives_payload(
    export_dir: pathlib.Path,
) -> tuple[list[pathlib.Path], list[tuple[str, pathlib.Path]], list[str]]:
    """`(dated_files, blobs, blob_refs)` for the Archives export at `export_dir`: every file
    under it other than `blobs/` itself goes with the dated copy, the export's own
    `manifest.json` included (see the module docstring, "BLOBS ARE NOT PART OF THE DATED
    COPY" — a restore needs that manifest to run the Library's own import); `blobs/<ref>` is
    content-addressed by its own file name, which is also the ref the dated copy's own manifest
    lists."""
    blobs_dir = export_dir / "blobs"
    blobs: list[tuple[str, pathlib.Path]] = []
    refs: list[str] = []
    if blobs_dir.is_dir():
        for path in sorted(blobs_dir.rglob("*")):
            if path.is_file():
                blobs.append((path.name, path))
                refs.append(path.name)
    dated = [p for p in sorted(export_dir.rglob("*"))
             if p.is_file() and blobs_dir not in p.parents]
    return dated, blobs, refs


class LibraryExportCoordinator:
    """Runs the Library's own `backup_export.py` once, lazily, the first time either
    `build_library` or `build_archives` asks for its own set's files, and caches the result for
    whichever of the two asks second. One instance per `engine.run` call, built only when that
    run owns `library` or `archives` — see the module docstring, "`library` AND `archives`
    SHARE ONE EXPORT". `cleanup` removes its own staging directory; the caller (`engine.run`)
    calls it once, after its own per-set loop, whether or not either set was actually built."""

    def __init__(self, inputs: LibraryExportInputs, *, want_library: bool, want_archives: bool):
        self.inputs = inputs
        self.want_library = want_library
        self.want_archives = want_archives
        self._ran = False
        self._dir: pathlib.Path | None = None
        self._library_files: list[pathlib.Path] | None = None
        self._library_error: str | None = None
        self._archives_export_dir: pathlib.Path | None = None
        self._archives_files: list[pathlib.Path] | None = None
        self._archives_blobs: list[tuple[str, pathlib.Path]] = []
        self._archives_refs: list[str] = []
        self._archives_error: str | None = None
        self._archives_moved = False

    def _run(self) -> None:
        if self._ran:
            return
        self._ran = True
        self._dir = pathlib.Path(tempfile.mkdtemp(prefix="library-export-"))
        out = self._dir / "out"
        args = [str(self.inputs.python), str(self.inputs.export_script), "--out", str(out)]
        if not self.want_archives:
            args.append("--library-only")
        env = {**os.environ, **self.inputs.env}
        try:
            result = subprocess.run(args, capture_output=True, text=True, env=env)
        except OSError:
            self._library_error = "the Library export could not be run"
            if self.want_archives:
                self._archives_error = "the Library export could not be run"
            return

        if _verify_export_manifest(out / "library"):
            self._library_files = _export_files(out / "library")
        else:
            self._library_error = "the Library export failed"

        if not self.want_archives:
            return
        if self._library_error is not None:
            # The whole export is suspect once the Library's own manifest does not check out —
            # see the module docstring, "If the Library manifest is missing or does not check
            # out, both sets fail."
            self._archives_error = "the Library export failed"
        elif result.returncode == 0 and _verify_export_manifest(out / "archives"):
            self._archives_export_dir = out / "archives"
            self._archives_files, self._archives_blobs, self._archives_refs = \
                _archives_payload(self._archives_export_dir)
        else:
            # The export's own exit code is the authoritative word on whether it finished
            # everything it was asked for (see `LibraryExportInputs`'s own docstring quoting
            # its interface): a non-zero exit fails archives even if its own manifest happens
            # to check out, since the export may have exited after writing it but before
            # finishing something else archives relies on.
            self._archives_error = "the Archives export failed"

    def library_files(self) -> list[pathlib.Path]:
        self._run()
        if self._library_error is not None:
            raise SetError(self._library_error)
        return list(self._library_files or []) + _token_files(self.inputs)

    def archives_payload(self) -> tuple[list[pathlib.Path], list[tuple[str, pathlib.Path]], list[str]]:
        self._run()
        if self._archives_error is not None:
            raise SetError(self._archives_error)
        return list(self._archives_files or []), list(self._archives_blobs), list(self._archives_refs)

    def move_archives_dated_files(self, staging: pathlib.Path) -> list[pathlib.Path]:
        """`archives_payload()`'s own dated files, moved into `staging` under
        `ARCHIVES_STAGING_SUBDIR`, each at its own path relative to the export directory — see
        the module docstring, "EACH DATED-COPY FILE KEEPS ITS OWN PLACE...". Idempotent:
        `_archives_manifest_fields` and `_archives_pre_upload` also ask this coordinator for the
        Archives payload, after `build_archives` has already moved the files, so a second call
        returns the same, already-moved list rather than moving anything twice."""
        self._run()
        if self._archives_error is not None:
            raise SetError(self._archives_error)
        if not self._archives_moved:
            moved = []
            export_dir = self._archives_export_dir
            for path in self._archives_files or []:
                rel = path.relative_to(export_dir)
                dest = staging / ARCHIVES_STAGING_SUBDIR / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(path), str(dest))
                moved.append(dest)
            self._archives_files = moved
            self._archives_moved = True
        return list(self._archives_files or [])

    def cleanup(self) -> None:
        if self._dir is not None:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None


def build_library(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    if inputs.library_export is None:
        raise SetError("no Library export is configured for this run")
    return inputs.library_export.library_files()


def build_archives(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    """The Archives set's own dated-copy files, moved into `staging` so each one keeps its own
    place in the export's shape — see the module docstring, "EACH DATED-COPY FILE KEEPS ITS OWN
    PLACE..."."""
    if inputs.library_export is None:
        raise SetError("no Library export is configured for this run")
    return inputs.library_export.move_archives_dated_files(staging)


def _archives_manifest_fields(inputs: BuildInputs) -> dict:
    _files, _blobs, refs = inputs.library_export.archives_payload()
    return {"blob_refs": refs}


# The margin added to a blob's own source size when estimating what its encrypted upload will
# cost against the bucket's limit, before it is encrypted (`_archives_pre_upload`'s
# `extra_bytes`, read by `engine._backup_one`'s limit check before anything is uploaded).
# Compression is off for a blob, so gpg adds only its framing, which has two parts:
# - a fixed part: the recipient's encrypted session key, as long as an RSA key's modulus and
#   so set by the operator's key, plus the packet headers and the integrity check;
# - a part that grows with the content: gpg streams the content as a run of partial-length
#   chunks and, for an AEAD packet, a tag per chunk.
# `key use` accepts any key gpg can encrypt to, so the fixed part is measured, never assumed:
# `measure_fixed_overhead` encrypts an empty file, named like a blob, to the operator's own key
# once per run, and GPG_BLOB_FIXED_MARGIN_BYTES is added for header lengths that vary.
# Measured with GnuPG 2.5.24: an empty blob costs 524 bytes to the rsa3072 key `crypt.new_key`
# makes and 158 to a Curve25519 key. Growth is about one byte per 8.9 KiB of content: 1,089
# bytes at 8 MiB, 3,873 at 32 MiB and 15,010 at 128 MiB. The growing part allowed is one byte
# per 4 KiB, about twice that. `tools/test_backup_library_archives.py` measures blobs up to
# 32 MiB, and an rsa4096 key, against the allowance.
GPG_BLOB_FIXED_MARGIN_BYTES = 512
GPG_BLOB_OVERHEAD_BYTES_PER = 4096


def measure_fixed_overhead(public_key_file: pathlib.Path) -> int:
    """What gpg adds to an empty blob encrypted to `public_key_file` with compression off, plus
    GPG_BLOB_FIXED_MARGIN_BYTES. Raises `crypt.Failed` as `crypt.encrypt` does."""
    with tempfile.TemporaryDirectory(prefix="archives-overhead-") as tmp:
        empty = pathlib.Path(tmp) / ("0" * 64)
        empty.write_bytes(b"")
        encrypted = pathlib.Path(tmp) / f"{empty.name}.gpg"
        crypt.encrypt(empty, encrypted, public_key_file, compress=False)
        return encrypted.stat().st_size + GPG_BLOB_FIXED_MARGIN_BYTES


def gpg_blob_overhead_bytes(size: int, fixed: int) -> int:
    """The most gpg is allowed to add to a `size`-byte blob encrypted with compression off, given
    `fixed` from `measure_fixed_overhead` for the key it is encrypted to."""
    return fixed + size // GPG_BLOB_OVERHEAD_BYTES_PER


def _archives_pre_upload(inputs: BuildInputs, client: "s3.Client", prefix: str,
                         public_key_file: pathlib.Path, _staging: pathlib.Path,
                         _clock: Callable[[], object]) -> PreUpload:
    """Before anything is uploaded: list `prefix/blobs/` once to find which of the Archives
    export's own blobs are new — the bucket's own listing decides what is missing, never a local
    record, the same reasoning `engine.should_write_monthly` already applies to the monthly
    folder — and report their total estimated size. `commit` uploads exactly those blobs, keyed
    by their own ref, called by the caller only once its own limit check, against that estimate,
    has passed, and before the dated copy or its manifest. Compression is off, since blob content
    is typically compressed already."""
    _files, blobs, _refs = inputs.library_export.archives_payload()
    if not blobs:
        return PreUpload(extra_bytes=0, commit=lambda: {"blobs_uploaded": 0, "blobs_bytes": 0})
    blobs_prefix = f"{prefix}/blobs/"
    existing = {key[len(blobs_prefix):].split("/", 1)[-1][:-len(".gpg")]
               for key in client.list_keys(prefix=blobs_prefix) if key.endswith(".gpg")}
    new_blobs = [(ref, source) for ref, source in blobs if ref not in existing]
    extra_bytes = 0
    if new_blobs:
        fixed = measure_fixed_overhead(public_key_file)
        for _ref, source in new_blobs:
            size = source.stat().st_size
            extra_bytes += size + gpg_blob_overhead_bytes(size, fixed)

    def commit() -> dict:
        uploaded = 0
        uploaded_bytes = 0
        with tempfile.TemporaryDirectory(prefix="archives-blob-") as tmp:
            tmp_path = pathlib.Path(tmp)
            for ref, source in new_blobs:
                encrypted = tmp_path / f"{ref}.gpg"
                crypt.encrypt(source, encrypted, public_key_file, compress=False)
                uploaded_bytes += encrypted.stat().st_size
                client.put_object(f"{prefix}/blobs/{ref[:2]}/{ref}.gpg", encrypted)
                encrypted.unlink()
                uploaded += 1
        return {"blobs_uploaded": uploaded, "blobs_bytes": uploaded_bytes}

    return PreUpload(extra_bytes=extra_bytes, commit=commit)


# -- `agent-runs`: every finished run and every session, each its own backup -----------------

def build_agent_runs(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    """No dated-copy files: see the module docstring, "AGENT-RUNS OBJECTS ARE THEIR OWN
    BACKUPS". `_agent_runs_pre_upload` does the real work."""
    return []


# A run's own fixed set of carried files: the run records, the brief and the transcript and
# tool-call log (see the module docstring). `detach.out.log` is handled separately, since
# whether it is carried depends on `transcript.jsonl`'s own content.
_RUN_CARRIED_NAMES = frozenset({
    "transcript.jsonl", "tool_calls.jsonl", "meta.json", "outcome.json", "cost.json",
    "policy.json", "pr-link.json", "docs_consulted.json", "verdict.json", "subagent.json",
    "stderr.log", "detach.err.log", "primary_mutations.json", "started_head.txt",
    "started_remote.txt", "started_dirty.txt", "started_primaries.json",
})
_RUN_CARRIED_PROMPT_NAMES = frozenset({"prompts/system.md", "prompts/user.md"})

# How long a run's own directory must hold still, every file in it unmodified, before it reads
# as finished (`_run_finished`): see the module docstring, "A RUN IS FINISHED ONLY ONCE...".
_RUN_FINISHED_AGE_SECONDS = 24 * 3600


def _iter_files(base: pathlib.Path) -> list[tuple[str, pathlib.Path]]:
    """Every regular file under `base`, as `(relative_posix_path, absolute_path)`, never
    following a symlink: a symlinked file is skipped, and a symlinked directory is pruned
    before `os.walk` would otherwise descend into it."""
    found: list[tuple[str, pathlib.Path]] = []
    for root, dirs, files in os.walk(base, followlinks=False):
        root_path = pathlib.Path(root)
        dirs[:] = [d for d in dirs if not (root_path / d).is_symlink()]
        for name in files:
            path = root_path / name
            # lstat, so a symlink is never followed, and regular files only: a FIFO stats as
            # size 0 and would block the run forever once opened for its digest or tar.
            try:
                if not stat.S_ISREG(path.lstat().st_mode):
                    continue
            except OSError:
                continue
            found.append((path.relative_to(base).as_posix(), path))
    return found


def _run_finished(run_dir: pathlib.Path, now) -> bool:
    outcome = run_dir / "outcome.json"
    if not outcome.is_file() or outcome.is_symlink():
        return False
    newest = None
    for _rel, path in _iter_files(run_dir):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if newest is None or mtime > newest:
            newest = mtime
    if newest is None:
        return False
    return (now.timestamp() - newest) >= _RUN_FINISHED_AGE_SECONDS


def _files_identical(a: pathlib.Path, b: pathlib.Path) -> bool:
    if a.stat().st_size != b.stat().st_size:
        return False
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            chunk_a, chunk_b = fa.read(65536), fb.read(65536)
            if chunk_a != chunk_b:
                return False
            if not chunk_a:
                return True


def _run_base_carried(rel: str, run_dir: pathlib.Path) -> bool:
    """Whether `rel` is one of a run's own carried files, before the size cap and include
    patterns (`_run_included_files`) are applied."""
    if rel in _RUN_CARRIED_NAMES or rel in _RUN_CARRIED_PROMPT_NAMES:
        return True
    if rel == "detach.out.log":
        transcript = run_dir / "transcript.jsonl"
        try:
            transcript_is_regular = stat.S_ISREG(transcript.lstat().st_mode)
        except OSError:
            transcript_is_regular = False
        return not (transcript_is_regular and _files_identical(transcript, run_dir / rel))
    return False


def _run_included_files(run_dir: pathlib.Path, include_patterns: tuple[str, ...],
                        size_cap_bytes: int) -> list[tuple[str, pathlib.Path]]:
    included = []
    for rel, path in _iter_files(run_dir):
        carried = _run_base_carried(rel, run_dir)
        if carried and path.stat().st_size > size_cap_bytes:
            carried = False
        if not carried and any(fnmatch.fnmatch(rel, pattern) for pattern in include_patterns):
            carried = True
        if carried:
            included.append((rel, path))
    return included


def _session_included_files(session_dir: pathlib.Path, include_patterns: tuple[str, ...],
                            size_cap_bytes: int) -> list[tuple[str, pathlib.Path]]:
    included = []
    for rel, path in _iter_files(session_dir):
        carried = path.stat().st_size <= size_cap_bytes
        if not carried and any(fnmatch.fnmatch(rel, pattern) for pattern in include_patterns):
            carried = True
        if carried:
            included.append((rel, path))
    return included


def _content_digest(files: list[tuple[str, pathlib.Path]]) -> str:
    """A digest of exactly the relative paths and bytes `files` carries, sorted by relative
    path, so a session's key depends on what will be uploaded and never on file order or mtimes.
    Each path is preceded by its length in 8 bytes and followed by its content's own SHA-256, a
    fixed 32 bytes, so no content byte can be read as a boundary and two different sets of files
    never give the same stream."""
    digest = hashlib.sha256()
    for rel, path in sorted(files, key=lambda item: item[0]):
        rel_bytes = rel.encode("utf-8")
        digest.update(len(rel_bytes).to_bytes(8, "big"))
        digest.update(rel_bytes)
        content = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                content.update(chunk)
        digest.update(content.digest())
    return digest.hexdigest()


def _write_tar(files: list[tuple[str, pathlib.Path]], tar_path: pathlib.Path) -> None:
    with tarfile.open(tar_path, "w") as tar:
        for rel, path in sorted(files, key=lambda item: item[0]):
            tar.add(path, arcname=rel, recursive=False)
    os.chmod(tar_path, 0o600)


def _agent_runs_pre_upload(inputs: BuildInputs, client: "s3.Client", prefix: str,
                           public_key_file: pathlib.Path, staging: pathlib.Path,
                           clock: Callable[[], object]) -> PreUpload:
    """Before anything is uploaded: build every new run's and changed session's own tar,
    directly under `staging` (removed by the caller regardless of how this run ends, over_limit
    included — see `engine.run`'s own per-set `tempfile.TemporaryDirectory`), and report their
    total estimated encrypted size. `commit` encrypts and uploads exactly those tars, called by
    the caller only once its own limit check, against that estimate, has passed. Compression is
    off, the same reasoning `_archives_pre_upload` already applies to a blob."""
    no_upload = PreUpload(extra_bytes=0, commit=lambda: {"blobs_uploaded": 0, "blobs_bytes": 0})
    root = inputs.agent_runs_root
    if root is None or not root.is_dir():
        return no_upload

    now = clock()
    include_patterns = inputs.agent_runs_include_patterns
    size_cap_bytes = inputs.agent_runs_size_cap_bytes
    runs_prefix, sessions_prefix = f"{prefix}/runs/", f"{prefix}/sessions/"
    existing_run_keys = set(client.list_keys(prefix=runs_prefix))
    existing_session_keys = set(client.list_keys(prefix=sessions_prefix))

    work = staging / "agent-runs-work"
    work.mkdir(parents=True, exist_ok=True)
    plans: list[tuple[str, pathlib.Path]] = []
    extra_bytes = 0
    # Oldest day first, so a run interrupted part way leaves a consistent prefix (see the
    # module docstring).
    for day_dir in sorted(p for p in root.iterdir() if p.is_dir() and not p.is_symlink()):
        day = day_dir.name
        for entry_dir in sorted(p for p in day_dir.iterdir() if not p.is_symlink()):
            if not entry_dir.is_dir():
                continue
            name = entry_dir.name
            if name.startswith("run-") or name.startswith("sub-"):
                key = f"{runs_prefix}{day}/{name}.tar.gpg"
                if key in existing_run_keys or not _run_finished(entry_dir, now):
                    continue
                files = _run_included_files(entry_dir, include_patterns, size_cap_bytes)
                tar_path = work / f"run-{day}-{name}.tar"
                _write_tar(files, tar_path)
            elif name.startswith("co-"):
                files = _session_included_files(entry_dir, include_patterns, size_cap_bytes)
                if not files:
                    continue
                digest = _content_digest(files)
                key = f"{sessions_prefix}{day}/{name}/{digest}.tar.gpg"
                if key in existing_session_keys:
                    continue
                tar_path = work / f"session-{day}-{name}-{digest[:12]}.tar"
                _write_tar(files, tar_path)
            else:
                continue
            plans.append((key, tar_path))

    if plans:
        fixed = measure_fixed_overhead(public_key_file)
        for _key, tar_path in plans:
            size = tar_path.stat().st_size
            extra_bytes += size + gpg_blob_overhead_bytes(size, fixed)

    def commit() -> dict:
        uploaded = 0
        uploaded_bytes = 0
        for key, tar_path in plans:
            encrypted = tar_path.parent / f"{tar_path.name}.gpg"
            crypt.encrypt(tar_path, encrypted, public_key_file, compress=False)
            client.put_object(key, encrypted)
            uploaded_bytes += encrypted.stat().st_size
            uploaded += 1
            # A first run holds every finished run's tar in staging; drop each pair once it is
            # uploaded, so staging never holds an encrypted copy of the whole tree as well.
            encrypted.unlink()
            tar_path.unlink()
        return {"blobs_uploaded": uploaded, "blobs_bytes": uploaded_bytes}

    return PreUpload(extra_bytes=extra_bytes, commit=commit)


def _agent_runs_report_fields(entry: dict) -> dict:
    return {"include_patterns": settings_mod.include_patterns(entry)}


# -- `project-db`: a registered project's own declared database (slice 2: dump and upload —
# declarations and clusters are payload/lib/builder_backup/project_db.py's own job) -----------

# A path under a home directory, scrubbed from the one place this module lets a subprocess's
# own stderr reach a raised `SetError` — see the module docstring, "PROJECT-DB IS THE ONE
# EXCEPTION...".
_PROJECT_DB_HOME_PATH = re.compile(r"(?:/home|/Users)/[^\s/]+(?:/\S*)?")


def _project_db_scrub_home(line: str, home: str | None = None) -> str:
    """`line` with every path under `/home` or `/Users` replaced, and with `home` replaced
    wherever it appears: the running account's own home, read from the password database, since
    the cluster's account is whichever one the operator named and its home can be anywhere."""
    if home is None:
        try:
            home = pwd.getpwuid(os.getuid()).pw_dir
        except KeyError:
            home = None
    if home and home not in ("/", ""):
        line = line.replace(home.rstrip("/"), "<redacted>")
    return _PROJECT_DB_HOME_PATH.sub("<redacted>", line)


def _project_db_first_line(text: str | None) -> str:
    """`text`'s own first line, home paths scrubbed, or `""` when `text` is empty."""
    stripped = (text or "").strip()
    return _project_db_scrub_home(stripped.splitlines()[0]) if stripped else ""


# The row `_project_db_open_snapshot`'s own table listing is followed by, so the loop reading it
# back can stop without first knowing how many tables there are.
_PROJECT_DB_END_MARKER = "__builder_backup_project_db_end__"


def _project_db_env(password_file: str | None) -> dict:
    """The environment `psql` and `pg_dump` are run in: `PGPASSFILE` when the cluster has a
    password file, never a password itself — see the plan's own rule, quoted in
    `build_project_db`'s docstring."""
    env = dict(os.environ)
    if password_file:
        env["PGPASSFILE"] = password_file
    return env


def _project_db_read_line(proc: subprocess.Popen) -> str | None:
    """One line from `proc`'s own stdout, its trailing newline stripped, or `None` on EOF —
    `proc` has exited and closed it, which is what a connection or query failure looks like
    from this side of the pipe."""
    line = proc.stdout.readline()
    return None if line == "" else line.rstrip("\n")


def _project_db_failure(proc: subprocess.Popen) -> str:
    """`proc`'s own first stderr line, once its stdout has read as EOF. Closes `proc`'s stdin
    first, in case it is still open and the process is only slow to exit, then waits for it."""
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    stderr = proc.stderr.read() if proc.stderr is not None else ""
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
    return _project_db_first_line(stderr) or f"psql exited {proc.returncode}"


class _ProjectDbOpenError(Exception):
    """Opening the snapshot transaction, or counting a table inside it, failed. Carries the
    same one-line, home-scrubbed message `build_project_db` raises as a `SetError`."""


def _project_db_send(proc: subprocess.Popen, *statements: str) -> None:
    """Write `statements` (each already ending in `;\\n`) to `proc`'s own stdin and flush.
    `psql` connects before it ever reads stdin, so a bad `-d database` or a refused role has
    already made it exit and close its own end of this pipe by the time this is first called —
    which a write to a pipe with no reader raises as `BrokenPipeError`, caught here the same
    way a read's own EOF is."""
    try:
        for statement in statements:
            proc.stdin.write(statement)
        proc.stdin.flush()
    except (BrokenPipeError, OSError):
        raise _ProjectDbOpenError(_project_db_failure(proc)) from None


def _project_db_open_snapshot(psql: pathlib.Path, socket_dir: str, port: int, role: str,
                              database: str, env: dict) -> tuple[subprocess.Popen, str, str, dict]:
    """Open a `REPEATABLE READ` transaction against `database` as `role`, through `psql`, and
    export its snapshot: `(proc, snapshot_id, server_version, table_counts)`, with the
    transaction still open in `proc`'s own session — the caller runs `pg_dump` against that
    same snapshot while it stays open, then closes it with `_project_db_close`. Every row `pg_dump`
    will read is counted here, in the same transaction, so the counts describe exactly what gets
    dumped. Raises `_ProjectDbOpenError`, one line, on the first step that fails, having already
    closed `proc` itself (`_project_db_send` and `_project_db_failure` both do)."""
    proc = subprocess.Popen(
        [str(psql), "-h", str(socket_dir), "-p", str(port), "-U", role, f"--dbname={database}",
         "--no-password", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
    _project_db_send(proc, "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ;\n",
                     "SELECT version();\n", "SELECT pg_export_snapshot();\n")
    server_version = _project_db_read_line(proc)
    snapshot_id = _project_db_read_line(proc)
    if server_version is None or snapshot_id is None:
        raise _ProjectDbOpenError(_project_db_failure(proc))

    # One JSON object per table, so a `|` or a newline in a schema or table name (both valid in
    # PostgreSQL identifiers) cannot split a line; the server quotes the name for the count query.
    _project_db_send(
        proc,
        "SELECT json_build_object('s', schemaname, 't', tablename, "
        "'q', format('%I.%I', schemaname, tablename))::text FROM pg_tables "
        "WHERE schemaname NOT IN ('pg_catalog', 'information_schema') "
        "ORDER BY schemaname, tablename;\n",
        f"SELECT '{_PROJECT_DB_END_MARKER}';\n")
    tables: list[tuple[str, str, str]] = []
    while True:
        line = _project_db_read_line(proc)
        if line is None:
            raise _ProjectDbOpenError(_project_db_failure(proc))
        if line == _PROJECT_DB_END_MARKER:
            break
        row = json.loads(line)
        tables.append((row["s"], row["t"], row["q"]))

    counts: dict[str, int] = {}
    for schema, table, quoted in tables:
        _project_db_send(proc, f"SELECT count(*) FROM {quoted};\n")
        line = _project_db_read_line(proc)
        if line is None:
            raise _ProjectDbOpenError(_project_db_failure(proc))
        # Keyed by the server's own quoted name, unambiguous where `schema.table` is not: a `.`
        # is legal inside a quoted identifier, so two tables could otherwise share one key.
        counts[quoted] = int(line)
    return proc, snapshot_id, server_version, counts


def _project_db_close(proc: subprocess.Popen) -> None:
    """End `proc`'s own transaction — always rolled back, never committed, since it only ever
    read — and wait for it to exit. Never raises: a session already dead from its own failure
    closes the same way as one that is still healthy."""
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.write("ROLLBACK;\n\\q\n")
            proc.stdin.flush()
    except (BrokenPipeError, OSError):
        pass
    try:
        if proc.stdin is not None and not proc.stdin.closed:
            proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _project_db_version(pg_dump: pathlib.Path) -> str:
    result = subprocess.run([str(pg_dump), "--version"], capture_output=True, text=True)
    if result.returncode != 0:
        raise SetError(_project_db_first_line(result.stderr or result.stdout)
                       or "pg_dump --version failed")
    return result.stdout.strip()


def _build_project_db_postgres(staging: pathlib.Path, cluster: dict, database: str) -> list[pathlib.Path]:
    """Dump the project's own declared database with `pg_dump`, against a snapshot exported
    from a `REPEATABLE READ` transaction held open in a `psql` child for as long as `pg_dump`
    runs (`_project_db_open_snapshot`, `_project_db_close`), as the cluster's own role, through
    its own socket directory and port. Returns the dump and a second file beside it holding the
    server's and `pg_dump`'s own version, the dump's size and SHA-256, and every table's row
    count taken in that same transaction — `engine._backup_one` encrypts and uploads both like
    any other kind's dated-copy files, under the daily and monthly prefixes `inputs`'s own
    `project_db_project`/`project_db_database` already name (`project_db_specs`). Named
    `project-db-manifest.json`, never `manifest.json`: `engine.py` reserves that bare name in
    `staging` for its own per-run upload manifest.

    The password, when the cluster has one on file, reaches `psql` and `pg_dump` only through
    `PGPASSFILE` (`_project_db_env`), never on a command line or in a log; with none, peer
    authentication is assumed, the same as `project_db.check_cluster_connection`."""
    bin_dir = pathlib.Path(cluster["bin_dir"])
    socket_dir, port, role = cluster["socket_dir"], cluster["port"], cluster["role"]
    env = _project_db_env(cluster.get("password_file"))
    pg_dump_version = _project_db_version(bin_dir / "pg_dump")

    try:
        proc, snapshot_id, server_version, table_counts = _project_db_open_snapshot(
            bin_dir / "psql", socket_dir, port, role, database, env)
    except _ProjectDbOpenError as exc:
        raise SetError(str(exc)) from None

    dump_path = staging / f"{database}.dump"
    try:
        result = subprocess.run(
            [str(bin_dir / "pg_dump"), "-h", str(socket_dir), "-p", str(port), "-U", role,
             "--format=custom", f"--snapshot={snapshot_id}", "--no-password",
             "--file", str(dump_path), f"--dbname={database}"],
            capture_output=True, text=True, env=env)
    finally:
        _project_db_close(proc)

    if result.returncode != 0:
        dump_path.unlink(missing_ok=True)
        raise SetError(_project_db_first_line(result.stderr) or f"pg_dump exited {result.returncode}")
    os.chmod(dump_path, 0o600)

    manifest = {
        "engine": "postgres", "server_version": server_version, "pg_dump_version": pg_dump_version,
        "database": database, "size": dump_path.stat().st_size,
        "sha256": _export_sha256(dump_path), "table_counts": table_counts,
    }
    manifest_path = staging / "project-db-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)
    return [dump_path, manifest_path]


def sqlite_quote_ident(name: str) -> str:
    """`name`, quoted the way SQLite identifiers are: wrapped in double quotes, with any
    embedded double quote doubled — the same shape PostgreSQL's own `format('%I.%I', ...)`
    gives `_project_db_open_snapshot` and `restore.restored_project_db_table_counts`, so a row
    count query is never split or misread by a name holding an odd character."""
    return '"' + name.replace('"', '""') + '"'


def project_db_sqlite_table_counts(db_path: pathlib.Path) -> dict[str, int]:
    """Every ordinary table's row count in the SQLite database at `db_path`, keyed by its own
    name. A virtual table is left out: counting one can need an extension this process does not
    load (the SQLite databases section's own rule)."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        tables = conn.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        counts: dict[str, int] = {}
        for name, sql in tables:
            if sql and sql.strip().upper().startswith("CREATE VIRTUAL TABLE"):
                continue
            counts[name] = conn.execute(f"SELECT count(*) FROM {sqlite_quote_ident(name)}").fetchone()[0]
        return counts
    finally:
        conn.close()


def _build_project_db_sqlite(staging: pathlib.Path, cluster: dict, database: str) -> list[pathlib.Path]:
    """Copy the project's own declared SQLite file with SQLite's own backup API, in a single
    step that holds one read lock throughout (`_copy_and_check_sqlite`, the same function that
    already copies Orient's database), refusing to keep the copy unless `PRAGMA integrity_check`
    reads back exactly `["ok"]`. Returns the copy and a second file beside it holding the
    SQLite version, the copy's size and SHA-256, and every ordinary table's row count taken from
    the copy — the SQLite databases section's own twin of `_build_project_db_postgres`."""
    source = pathlib.Path(cluster["file"])
    dst = staging / f"{database}.sqlite3"
    _copy_and_check_sqlite(source, dst, what=f"project database {database!r}")
    table_counts = project_db_sqlite_table_counts(dst)
    manifest = {
        "engine": "sqlite", "sqlite_version": sqlite3.sqlite_version, "database": database,
        "size": dst.stat().st_size, "sha256": _export_sha256(dst), "table_counts": table_counts,
    }
    manifest_path = staging / "project-db-manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.chmod(manifest_path, 0o600)
    return [dst, manifest_path]


def build_project_db(staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    """Build the project's own declared database's dated copy: `_build_project_db_postgres`
    (`pg_dump`) when the set's own cluster is a PostgreSQL one, `_build_project_db_sqlite` (a
    SQLite backup-API copy) when it names a SQLite source instead (`settings.cluster_engine`)."""
    cluster = inputs.project_db_cluster
    project, database = inputs.project_db_project, inputs.project_db_database
    if cluster is None or not project or not database:
        raise SetError("no project-db cluster is configured for this set")
    if settings_mod.cluster_engine(cluster) == "sqlite":
        return _build_project_db_sqlite(staging, cluster, database)
    return _build_project_db_postgres(staging, cluster, database)


def _project_db_report_fields(entry: dict) -> dict:
    return {"project": entry.get("project")}


KINDS: dict[str, SetKind] = {
    "orient": SetKind(kind="orient", expires=True, prefix=lambda entity: "orient",
                      build=build_orient),
    "gateway-spend": SetKind(kind="gateway-spend", expires=True, prefix=lambda entity: "gateway-spend",
                             build=build_gateway_spend),
    "knowledge": SetKind(kind="knowledge", expires=True,
                         prefix=lambda entity: f"knowledge/{entity}", build=build_knowledge),
    "library": SetKind(kind="library", expires=True, prefix=lambda entity: "library",
                       build=build_library),
    "archives": SetKind(kind="archives", expires=True, prefix=lambda entity: "archives",
                        build=build_archives, extra_manifest_fields=_archives_manifest_fields,
                        pre_upload=_archives_pre_upload),
    "agent-runs": SetKind(kind="agent-runs", expires=False,
                          prefix=lambda entity: f"agent-runs/{entity}", build=build_agent_runs,
                          pre_upload=_agent_runs_pre_upload,
                          report_fields=_agent_runs_report_fields),
    # `prefix` is never called for a project-db set: its own `SetSpec` is built directly by
    # `project_db_specs` below, never by `all_set_specs` (which only ever calls `kind.prefix`
    # with an entity, never the project+database a project-db set's own prefix needs). Supplied
    # anyway, since `SetKind.prefix` is not an optional field.
    "project-db": SetKind(kind="project-db", expires=True, prefix=lambda entity: "project-db",
                         build=build_project_db, report_fields=_project_db_report_fields),
}


def project_db_specs(settings: dict) -> list[SetSpec]:
    """Every `project-db:<project>:<database>` set `project-db accept` has recorded in
    `settings`, as its own `SetSpec` — unlike every other kind's specs, these are never derived
    from `entities`: a project's own entity is whatever its registry row named at accept time
    (`settings_mod.record_project_db_accept`), never a fixed, install-wide list. Order is
    settings' own dict order, which Python keeps as insertion order — the order sets were
    accepted in."""
    specs = []
    for set_id, entry in settings.get("sets", {}).items():
        parsed = settings_mod.parse_project_db_set_id(set_id)
        if parsed is None:
            continue
        project, database = parsed
        specs.append(SetSpec(id=set_id, kind="project-db", entity=entry.get("entity"),
                             expires=True, prefix=f"project-db/{project}/{database}"))
    return specs


def all_set_specs(entities: list[str]) -> list[SetSpec]:
    """Every set this slice knows how to build: `library`, `archives`, `orient` and
    `gateway-spend`, in that fixed order, then each entity's own `knowledge:<entity>` and
    `agent-runs:<entity>`, in `entities`' own order — the order `run` judges an account's sets
    in, and the same order `settings.all_set_ids` already names them in. Never a `project-db`
    set: see `project_db_specs`, which `engine.run` adds separately."""
    specs = []
    for kind_name in ("library", "archives", "orient", "gateway-spend"):
        kind = KINDS[kind_name]
        specs.append(SetSpec(id=kind_name, kind=kind_name, entity=None, expires=kind.expires,
                             prefix=kind.prefix(None)))
    knowledge, agent_runs = KINDS["knowledge"], KINDS["agent-runs"]
    for entity in entities:
        specs.append(SetSpec(id=f"knowledge:{entity}", kind="knowledge", entity=entity,
                             expires=knowledge.expires, prefix=knowledge.prefix(entity)))
        specs.append(SetSpec(id=f"agent-runs:{entity}", kind="agent-runs", entity=entity,
                             expires=agent_runs.expires, prefix=agent_runs.prefix(entity)))
    return specs


def build_set(spec: SetSpec, staging: pathlib.Path, inputs: BuildInputs) -> list[pathlib.Path]:
    """The source file(s) `spec`'s own kind builds into `staging`, ready to encrypt."""
    return KINDS[spec.kind].build(staging, inputs)
