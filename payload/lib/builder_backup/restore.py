"""Restore a single-account install from an off-site backup: `builder-backup restore` and
`builder-backup restore --list`.

**THE RESTORE ORDER THIS MODULE BUILDS, FOR ONE ACCOUNT.** Refuse first: a backup folder names
its own release, and its manifest names the shape and entities it was taken on; none of those
may differ from this install's own before anything is downloaded beyond those small, encrypted
manifests. Then download, verify and decrypt every dated-copy file the chosen sets name, into a
staging directory nothing else reads, before a single job is stopped or a single file on this
machine is touched. Only once every check has passed does this module stop the jobs, place the
Library's three databases, its token stores and TLS files, replace the credential and marker
files under `~/.orient-control` together with `bosun-client-token`, correct `person_id`, place
Orient's database and the model gateway's own spend record, run the job preparation step and
start the Library, import the Archives (if backed up and not excluded), restore each knowledge
repository, unpack agent runs, and start everything else.

**ON TWO AND THREE ACCOUNTS, THIS RUNS AS ROOT AND DROPS INTO EACH ACCOUNT IN TURN.** Every
download, decrypt and check above still happens once, as root, in the one root-only staging
directory. Placing a set is different: `restore` looks up the set's own owning account
(`settings.owning_account`: the Library's own account for `library` and `archives`, Orient's
own for `orient`, the model gateway's own account for `gateway-spend`, an entity's own agents
account for its `knowledge` and `agent-runs` sets) and
calls the same placement functions below -- unchanged, and still unaware of which account owns
which path -- inside a child dropped to that account (`settings.run_as_account`, the same seam
`requests.py` already uses). `_grant_access` hands that account read access to its own already-
decrypted plaintext first: it was written by root, and a dropped child cannot read a file it was
never given, however private the root-only staging directory around it stays to every other
account. `correct_person_id` is the exception: a backup names one `person_id`, read once from
the Library's own restored database by a child dropped to the Library's account (opening it as
root could leave root-owned -wal and -shm files beside it), carried across by root, then
written into every operator.json this shape has (the Library's own, and each entity's own agents
account's) by a child dropped to that one file's own account -- never by re-reading the Library's
database as an account that cannot. See `RestoreTargets`'s own docstring for how one is built per
owning account rather than once for the whole install.

**EVERY OBJECT THIS MODULE DOWNLOADS IS NAMED BY A KEY `engine._backup_one` CHOSE.**
`engine._backup_one` encrypts each file a kind's own `build` returns under a key: a bare
basename for every kind but `archives`, and, for `archives` alone, that file's own path
relative to the engine's own per-set staging directory — which keeps the Depository's own
`depository/<volume_id>.ldv` files under their own directory rather than losing it to a bare
basename (`sets.py`'s own `ARCHIVES_STAGING_SUBDIR`). Either way, the key is also the prefix
`engine.split_file` names the result's parts under, `<key>.gpg.000`, `.001`, .... A restore
therefore groups a manifest's own "objects" list back into one file per key (`_group_parts`),
refusing a key this module never wrote (an absolute path, a `..`, or anything else that would
resolve outside the directory it is about to be written under — every key comes from a
backup's own manifest, which this module treats as untrusted), downloads and verifies each
part against the manifest's own SHA-256 and size before concatenating them, and only then
decrypts the result. This is also why `place_library_set` below can place only the plain,
uniquely-named files the Library's export is known to carry (the three databases, the two
token stores, the three TLS files, and person-save's own plain files) — a bare git clone such
as person-save's own `knowledge.git` cannot travel through that flat, basename-keyed scheme,
and this module refuses by name rather than guess at one.

**THE LIBRARY'S OWN IMPORT OF THE ARCHIVES IS A BOUNDARY THIS MODULE CALLS, NEVER
REIMPLEMENTS.** `RestoreHooks.import_archives` is given the staged export directory
(`manifest.json`, `archives.db`, `cold.db`, `vectors.db`, any sealed Depository volume under
`depository/`, and each blob at `blobs/<first two hex characters of its ref>/<ref>`, laid out
exactly as `backup_export.py` writes them, and exactly as its own counterpart `backup_import.py`
reads them back) and runs that counterpart, as `<library python> backup_import.py <set_dir>`,
the staged directory given positionally — never by a flag — against the now-running Library.
The caller wires that hook; this module only verifies and stages what it is given.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tarfile
from datetime import datetime
from pathlib import Path
from typing import Callable

from . import crypt, s3, sets
from . import settings as st


class RestoreError(Exception):
    """A restore that was refused, or stopped, before it finished. One line, safe to show."""


# `engine._folder_name`'s own shape: "<UTC timestamp>-v<release>".
FOLDER_RE = re.compile(r"^\d{8}T\d{6}Z-v(?P<version>.+)$")
# `engine.split_file`'s own part naming: "<key>.gpg.<3-digit index>" -- `key` may itself hold
# `/`, for `archives` alone (see the module docstring).
PART_RE = re.compile(r"^(?P<name>.+)\.gpg\.(?P<index>\d{3})$")
# A blob's own name IS its own content hash (sets.py, "A blob's name IS its own content
# hash"): a SHA-256 hex digest, nothing else -- `stage_archives_set` refuses any
# `manifest["blob_refs"]` entry that is not exactly this shape before using it in a path.
BLOB_REF_RE = re.compile(r"^[0-9a-f]{64}$")

# Duplicated from `payload/bin/builder-backup`'s own names, for the reason every such constant
# in this codebase is duplicated across `payload/bin` and `payload/lib`: the library cannot
# import the command that carries it.
DB_NAME = "library.db"
COLD_NAME = "cold.db"
VECTORS_NAME = "vectors.db"
API_TOKENS_NAME = "api-tokens.json"
CLIENT_TOKENS_NAME = "client-tokens.json"
TLS_CERT_NAME = "server.crt"
TLS_KEY_NAME = "server.key"
TLS_CA_NAME = "ca.crt"
ORIENT_DB_FILE = "control.db"  # the off-site `orient` set's own name; see sets.build_orient.
BOSUN_CLIENT_TOKEN_NAME = "bosun-client-token"
KNOWLEDGE_BUNDLE_NAME = "knowledge.bundle"
# `sets.py`'s own `GATEWAY_SPEND_DB_FILE` and `GATEWAY_SPEND_MANIFEST_FILE`, duplicated for the
# reason every such name shared across this boundary already is.
GATEWAY_SPEND_DB_FILE = "spend.db"
GATEWAY_SPEND_MANIFEST_FILE = "gateway-spend-manifest.json"
GATEWAY_SPEND_TABLE = "calls"

# `sets.py`'s own `_GRANTED_MARKERS`, duplicated for the same reason.
GRANTED_MARKERS = ("library-token-registry-read-granted", "library-client-token-post-draft-granted")

# `bin/place-person-save`'s own plain-file entries that can travel through this slice's flat,
# basename-keyed object scheme: everything but `knowledge.git` (a bare clone, a directory, which
# this scheme cannot carry) and `orient-statement-key.json` (kept from the new install; see the
# module docstring and `PERSON_SAVE_KEPT` below).
PERSON_SAVE_FILES = ("root-ca.crt", "commit-signing-key", "commit-signing-key.pub",
                    "github-app.pem", "github-app.json")
PERSON_SAVE_PRIVATE = ("commit-signing-key", "github-app.pem")
# Kept from the new install: it matches the key the new Orient made, which an older one in the
# backup does not (the restore order's own step 4).
PERSON_SAVE_KEPT = "orient-statement-key.json"

LIBRARY_DB_FILES = (DB_NAME, COLD_NAME, VECTORS_NAME)
LIBRARY_TOKEN_STORE_FILES = (API_TOKENS_NAME, CLIENT_TOKENS_NAME)
LIBRARY_TLS_FILES = (TLS_CERT_NAME, TLS_KEY_NAME, TLS_CA_NAME)


# -- locating backups, by folder name alone: no private key needed ----------------------------

def set_prefixes(entities: list[str]) -> dict[str, str]:
    """Every set id this slice restores, mapped to its own bucket key prefix, in the order
    `sets.all_set_specs` names them."""
    prefixes = {"library": "library", "archives": "archives", "orient": "orient",
               "gateway-spend": "gateway-spend"}
    for entity in entities:
        prefixes[f"knowledge:{entity}"] = f"knowledge/{entity}"
        prefixes[f"agent-runs:{entity}"] = f"agent-runs/{entity}"
    return prefixes


@dataclasses.dataclass(frozen=True)
class BackupFolder:
    set_id: str
    cadence: str
    folder: str
    release: str


# `engine._upload_parts` writes a backup under `daily/` and, once a month, the same bytes again
# under `monthly/`; daily is read first when both are present.
CADENCES = ("daily", "monthly")


def list_backups(client: s3.Client, entities: list[str]) -> list[BackupFolder]:
    """Every backup folder this bucket holds, for every set `entities` names, with each one's
    release read from its own folder name alone: `--list`'s own contract, needing no private
    key, since a release is encoded in the folder `engine._folder_name` writes before anything
    inside it is ever encrypted."""
    found: list[BackupFolder] = []
    for set_id, prefix in set_prefixes(entities).items():
        for cadence in CADENCES:
            base = f"{prefix}/{cadence}/"
            seen: set[str] = set()
            for key in client.list_keys(prefix=base):
                folder = key[len(base):].split("/", 1)[0]
                if folder in seen:
                    continue
                seen.add(folder)
                match = FOLDER_RE.match(folder)
                if match:
                    found.append(BackupFolder(set_id, cadence, folder, match.group("version")))
    return found


def _folder_release(folder: str) -> str:
    match = FOLDER_RE.match(folder)
    if not match:
        raise RestoreError(f"{folder!r} is not a backup folder name this restore recognises")
    return match.group("version")


def _latest_folder(client: s3.Client, prefix: str) -> str | None:
    """The lexicographically greatest folder under `prefix`'s own `daily/` or `monthly/` --
    folder names are UTC timestamps, so lexicographic order is chronological, the latest backup
    last. `monthly/` counts because retention expires a daily copy while its monthly copy, the
    same folder name, is kept."""
    folders: set[str] = set()
    for cadence in CADENCES:
        base = f"{prefix}/{cadence}/"
        folders |= {key[len(base):].split("/", 1)[0] for key in client.list_keys(prefix=base)}
    return max(folders) if folders else None


def _folder_cadence(client: s3.Client, prefix: str, folder: str) -> str | None:
    """`daily` when `prefix/daily/folder/` holds a manifest, else `monthly` when
    `prefix/monthly/folder/` does, else None. The two copies are the same encrypted bytes
    (`engine._upload_parts`), so either restores the same backup."""
    for cadence in CADENCES:
        if client.list_keys(prefix=f"{prefix}/{cadence}/{folder}/manifest.json.gpg."):
            return cadence
    return None


@dataclasses.dataclass(frozen=True)
class SetSource:
    """Where one set's own backup was found: the bucket, the folder and the cadence."""

    client: s3.Client
    folder: str
    cadence: str


def _complete_backups(clients: list[s3.Client], prefix: str) -> list[SetSource]:
    """Every backup under `prefix` in any of `clients`' buckets whose manifest was uploaded --
    the last object a run writes, so a folder without one is a run that did not finish. A folder
    held under both cadences is listed once, as its daily copy."""
    found: dict[str, SetSource] = {}
    for client in clients:
        for cadence in CADENCES:
            base = f"{prefix}/{cadence}/"
            for key in client.list_keys(prefix=base):
                folder, _, name = key[len(base):].partition("/")
                if name.startswith("manifest.json.gpg.") and FOLDER_RE.match(folder):
                    found.setdefault(folder, SetSource(client, folder, cadence))
    return list(found.values())


def _folder_time(folder: str) -> datetime:
    return datetime.strptime(folder.split("-", 1)[0], "%Y%m%dT%H%M%SZ")


def locate_sets(clients_for: Callable[[str], list[s3.Client]], prefixes: dict[str, str],
                at: str | None) -> dict[str, SetSource]:
    """The backup of each set in `prefixes` this restore will use. A set with none is absent.

    **EACH SET HAS ITS OWN FOLDER NAME.** `engine._backup_one` stamps a set's folder when that
    set is uploaded, so two sets of one run differ by the time the first one took. On an install
    with an administrator, each account also runs its own sets on its own schedule, into its own
    bucket (`settings.assign_bucket`). Looking every set up under the Library's own folder name
    would therefore find the Library and miss the rest.

    **A SET IS SEARCHED FOR ONLY IN ITS OWN ACCOUNT'S BUCKETS.** `clients_for(set_id)` gives them.
    An account's credential can write any key in its own bucket, and the public key every backup
    is encrypted to is world-readable, so an agents account can upload a well-formed backup of the
    Library, or of another entity's set, to its own bucket. Never search every bucket for every
    set: that backup would be restored if its folder carried the newest date.

    The Library's backup is chosen first: the one at `at`, or its newest. Every other set then
    uses its own backup nearest to that one in time, from the same release, so a restore from an
    older Library backup brings back the other sets as they were then."""
    library = {source.folder: source
               for source in _complete_backups(clients_for("library"), prefixes["library"])}
    if at is not None:
        _folder_release(at)
        if at not in library:
            raise RestoreError(f"no library backup at {at} in the buckets named")
    elif not library:
        raise RestoreError("no backup found for the library set in the buckets named")
    chosen = library[at if at is not None else max(library)]
    release, when = _folder_release(chosen.folder), _folder_time(chosen.folder)

    sources = {"library": chosen}
    for set_id, prefix in prefixes.items():
        if set_id == "library":
            continue
        candidates = [source for source in _complete_backups(clients_for(set_id), prefix)
                      if _folder_release(source.folder) == release]
        if candidates:
            sources[set_id] = min(
                candidates, key=lambda source: abs(_folder_time(source.folder) - when))
    return sources


# -- downloading, verifying and decrypting ---------------------------------------------------

def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _refuse_unsafe_name(name: str) -> None:
    """Refuses a `name` that is absolute, or names `..` or an empty component anywhere in it --
    every name grouped or placed by this module comes from a backup's own manifest, which this
    module treats as untrusted, and never writes under a path that name could make resolve
    outside the directory it is about to be written under."""
    # An embedded NUL passes every check below and then raises ValueError at the first
    # filesystem call, after the jobs may already be stopped (review round 3).
    if (not name or "\x00" in name or name.startswith("/")
            or any(part in ("", "..") for part in name.split("/"))):
        raise RestoreError("the manifest names an object this restore refuses to write")


def _group_parts(objects: list[dict], key_prefix: str) -> dict[str, list[dict]]:
    """`objects` (a manifest's own "objects" list), grouped by each original file's own key --
    `key_prefix` is this manifest's own `f"{prefix}/daily/{folder}/"`, so a key may itself hold
    `/` (see the module docstring) without being cut down to its last segment. Refuses, naming
    the key, when an object's key is outside `key_prefix`, is not the one shape every part this
    engine ever writes takes, or is unsafe to write (`_refuse_unsafe_name`)."""
    groups: dict[str, list[tuple[int, dict]]] = {}
    for obj in objects:
        key = obj.get("key")
        if not isinstance(key, str) or not key.startswith(key_prefix):
            raise RestoreError("the manifest names an object outside its own backup folder")
        rest = key[len(key_prefix):]
        match = PART_RE.match(rest)
        if not match:
            raise RestoreError(f"the manifest names an object this restore does not recognise: {rest!r}")
        name = match.group("name")
        _refuse_unsafe_name(name)
        groups.setdefault(name, []).append((int(match.group("index")), obj))
    return {name: [obj for _, obj in sorted(parts)] for name, parts in groups.items()}


def _download_verify(client: s3.Client, parts: list[dict], dest: Path) -> None:
    """`parts`, in order, concatenated into `dest` -- refusing, and leaving nothing at `dest`,
    unless every part's downloaded bytes match the manifest's own size and SHA-256 exactly."""
    try:
        with open(dest, "wb") as out:
            for part in parts:
                tmp = dest.with_name(f".{dest.name}.part")
                client.get_object(part["key"], tmp)
                try:
                    if tmp.stat().st_size != part["size"] or _sha256_file(tmp) != part["sha256"]:
                        raise RestoreError(
                            f"{part['key']}: the downloaded bytes do not match the backup's "
                            f"own manifest. Nothing has been changed.")
                    with open(tmp, "rb") as f:
                        shutil.copyfileobj(f, out)
                finally:
                    tmp.unlink(missing_ok=True)
    except BaseException:
        dest.unlink(missing_ok=True)
        raise


def fetch_manifest(client: s3.Client, prefix: str, folder: str, home: crypt.GpgHome,
                   private_key_file: Path, passphrase: str, work_dir: Path,
                   cadence: str = "daily") -> dict:
    """The decrypted manifest at `prefix/cadence/folder/`, format-checked. No part of it is
    verified against anything but gpg's own authenticated decryption: the manifest is the root
    of trust every other file in this set is checked against, so nothing else checks it."""
    manifest_prefix = f"{prefix}/{cadence}/{folder}/manifest.json.gpg."
    keys = sorted(client.list_keys(prefix=manifest_prefix))
    if not keys:
        raise RestoreError(f"no manifest found at {prefix}/{cadence}/{folder}/")
    ciphertext = work_dir / f"manifest-{prefix.replace('/', '_')}-{folder}.gpg"
    with open(ciphertext, "wb") as out:
        for key in keys:
            tmp = work_dir / ".manifest.part"
            client.get_object(key, tmp)
            with open(tmp, "rb") as f:
                shutil.copyfileobj(f, out)
            tmp.unlink()
    plaintext = ciphertext.with_suffix("")
    home.decrypt(ciphertext, plaintext, private_key_file, passphrase)
    ciphertext.unlink()
    try:
        manifest = json.loads(plaintext.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RestoreError(f"the manifest at {prefix}/{cadence}/{folder}/ could not be read") from None
    finally:
        plaintext.unlink(missing_ok=True)
    if not isinstance(manifest, dict) or not isinstance(manifest.get("objects"), list):
        raise RestoreError(
            f"the manifest at {prefix}/{cadence}/{folder}/ does not hold the expected shape")
    return manifest


def check_manifest_matches(manifest: dict, *, folder_release: str, installed_version: str,
                           installed_shape: str, installed_entities: list[str]) -> None:
    """Refuses, naming what differs, when the backup is not for this exact install: a different
    release, shape or entity list. Checked before any dated-copy file is downloaded."""
    if folder_release != installed_version or manifest.get("builder_version") != installed_version:
        raise RestoreError(
            f"the backup is release {folder_release!r}, but this install is "
            f"{installed_version!r}. Install {folder_release!r} first, then restore. Nothing "
            f"has been changed.")
    if manifest.get("shape") != installed_shape:
        raise RestoreError(
            f"the backup was taken on a {manifest.get('shape')!r}-account install; this one is "
            f"{installed_shape!r}. Restore only onto the same shape. Nothing has been changed.")
    if manifest.get("entities") != installed_entities:
        raise RestoreError(
            f"the backup names entities {manifest.get('entities')!r}; this install has "
            f"{installed_entities!r}. Restore only onto the same entities. Nothing has been "
            f"changed.")


def fetch_and_decrypt_objects(client: s3.Client, manifest: dict, home: crypt.GpgHome,
                              private_key_file: Path, passphrase: str, work_dir: Path, *,
                              key_prefix: str, read_prefix: str | None = None
                              ) -> dict[str, Path]:
    """Every file `manifest["objects"]` names: downloaded, verified against its own SHA-256 and
    size, and decrypted, reassembling a split file's parts in order first. `key_prefix` is this
    manifest's own `f"{prefix}/daily/{folder}/"` (see `_group_parts`). Returns `{file's own
    key: plaintext path under work_dir}`, the key nested under `work_dir` when it names a
    directory of its own (`archives` alone — see the module docstring). Raises `RestoreError`,
    with nothing outside `work_dir` touched, on the first object that fails its check."""
    groups = _group_parts(manifest["objects"], key_prefix)
    if read_prefix is not None and read_prefix != key_prefix:
        # A monthly copy's manifest is the daily one's own bytes, so it names the daily keys;
        # the same part sits under `read_prefix` with the same size and SHA-256.
        groups = {name: [{**part, "key": read_prefix + part["key"][len(key_prefix):]}
                         for part in parts] for name, parts in groups.items()}
    result: dict[str, Path] = {}
    for name, parts in groups.items():
        ciphertext = work_dir / f"{name}.gpg"
        ciphertext.parent.mkdir(parents=True, exist_ok=True)
        _download_verify(client, parts, ciphertext)
        plaintext = work_dir / name
        home.decrypt(ciphertext, plaintext, private_key_file, passphrase)
        ciphertext.unlink()
        result[name] = plaintext
    return result


# -- placing one set's own files ---------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class RestoreTargets:
    """Where one account's own pieces live. On a single-account install there is exactly one of
    these, covering every set: every field is given. On a two- or three-account install
    `restore` builds one per owning account instead -- the Library's own, Orient's own, the
    model gateway's own account, and each entity's own agents account -- and each one leaves
    every field its own account's sets never use at `None`: Orient's targets name only
    `orient_db`; the gateway's own account's targets name only `gateway_spend_db`; an entity's
    agents account's targets name only `operator_config`, `knowledge_repo` and
    `agent_runs_root`; the Library's own names everything but those last three. A placement
    function reads only the fields its own set ever needs, so it never notices which shape
    built the `RestoreTargets` it was handed."""

    library_state: Path | None = None
    orient_control_dir: Path | None = None
    orient_db: Path | None = None
    person_save_dir: Path | None = None
    bosun_client_token: Path | None = None
    operator_config: Path | None = None
    knowledge_repo: Path | None = None
    agent_runs_root: Path | None = None
    gateway_spend_db: Path | None = None


def _replace_file(dest: Path, source: Path, mode: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}")
    # Created at `mode` rather than copied and then narrowed, so a restored secret is never on
    # disk at the umask's wider mode, as settings.write_private does for small files.
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "wb") as out, open(source, "rb") as src:
            shutil.copyfileobj(src, out)
        os.chmod(tmp, mode)
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _drop_wal_shm(dest: Path) -> None:
    for suffix in ("-wal", "-shm"):
        Path(f"{dest}{suffix}").unlink(missing_ok=True)


def _grant_access(path: Path, work_dir: Path, owner: tuple[int, int]) -> None:
    """Hands `path` -- one set's own already-decrypted plaintext in this run's root-only
    staging, a single file or (for a set whose files keep a directory shape, such as a
    knowledge bundle's own staging directory) everything already under it -- to `owner`, the
    account a dropped child is about to place or unpack it as. Every file and directory under
    `path` is `chown`'d to `owner` and left private to it alone (`0700` for a directory, `0600`
    for a file); `work_dir`, the one staging directory every set this run restores shares, only
    gains the execute bit for other -- never read, which listing it or opening a name inside it
    without already knowing the exact path both need -- so a dropped child of a different uid
    can walk through to the one path it was handed, and reach nothing else `work_dir` holds."""
    uid, gid = owner
    os.chmod(work_dir, work_dir.stat().st_mode | 0o001)
    os.chmod(path, 0o700 if path.is_dir() else 0o600)
    # Deepest first, `path` itself last, never following a link: until a directory is chowned,
    # its root-owned 0700 mode keeps `owner` from changing any entry in it, so no entry root has
    # yet to chown can be swapped for a link to a file elsewhere on this machine.
    pieces = [*path.rglob("*"), path] if path.is_dir() else [path]
    pieces.sort(key=lambda piece: len(piece.parts), reverse=True)
    for piece in pieces:
        os.chown(piece, uid, gid, follow_symlinks=False)


def place_library_set(files: dict[str, Path], targets: RestoreTargets) -> dict[str, str]:
    """The restore order's steps 4 and 5: the Library's three databases, its two token stores,
    its three TLS files and person-save's own plain files, keeping the new install's own
    `orient-statement-key.json`; then the Library account's own `~/.orient-control` credential
    and marker files together with `bosun-client-token`, replaced as one group, selected by
    name -- never the whole directory, which on a single account also holds Orient's own files
    (`control.db`, `vapid.json`; see `sets.py`'s own `_token_files`).

    Returns which category each file in `files` was placed under. Refuses, naming every name
    left over, when `files` holds one this slice does not recognise."""
    remaining = dict(files)
    placed: dict[str, str] = {}

    for name in LIBRARY_DB_FILES:
        source = remaining.pop(name, None)
        if source is None:
            continue
        dest = targets.library_state / name
        _replace_file(dest, source, 0o600)
        _drop_wal_shm(dest)
        placed[name] = "database"

    for name in LIBRARY_TOKEN_STORE_FILES:
        source = remaining.pop(name, None)
        if source is None:
            continue
        _replace_file(targets.library_state / name, source, 0o600)
        placed[name] = "token store"

    for name in LIBRARY_TLS_FILES:
        source = remaining.pop(name, None)
        if source is None:
            continue
        _replace_file(targets.library_state / "tls" / name, source, 0o600)
        placed[name] = "TLS file"

    for name in PERSON_SAVE_FILES:
        source = remaining.pop(name, None)
        if source is None:
            continue
        mode = 0o600 if name in PERSON_SAVE_PRIVATE else 0o644
        _replace_file(targets.person_save_dir / name, source, mode)
        placed[name] = "person-save"

    if remaining.pop(PERSON_SAVE_KEPT, None) is not None:
        placed[PERSON_SAVE_KEPT] = "kept the new install's own copy"

    # Step 5: remove the fresh *-token files and bosun-client-token first, then place the
    # backed-up ones and the two granted markers -- together, as one group.
    for existing in targets.orient_control_dir.glob("*-token"):
        existing.unlink()
    for marker_name in GRANTED_MARKERS:
        marker = targets.orient_control_dir / marker_name
        marker.unlink(missing_ok=True)
    targets.bosun_client_token.unlink(missing_ok=True)

    # bosun-client-token goes beside the Library's database, not in ~/.orient-control. Its name
    # also ends in "-token", so it is taken out before the loop below claims every such name.
    source = remaining.pop(BOSUN_CLIENT_TOKEN_NAME, None)
    if source is not None:
        _replace_file(targets.bosun_client_token, source, 0o600)
        placed[BOSUN_CLIENT_TOKEN_NAME] = "bosun client token"
    for name in list(remaining):
        if name.endswith("-token"):
            source = remaining.pop(name)
            _replace_file(targets.orient_control_dir / name, source, 0o600)
            placed[name] = "token file"
    for marker_name in GRANTED_MARKERS:
        source = remaining.pop(marker_name, None)
        if source is None:
            continue
        _replace_file(targets.orient_control_dir / marker_name, source, 0o600)
        placed[marker_name] = "granted marker"

    if remaining:
        raise RestoreError(
            "the library backup names files this restore does not recognise: "
            + ", ".join(sorted(remaining)))
    return placed


def _library_set_recognised(name: str) -> bool:
    # The library set is flat: every file it places is a bare name in one directory. A name
    # carrying a separator would otherwise pass the "-token" rule below and be written into a
    # new subdirectory of ~/.orient-control (security review).
    if "/" in name or "\\" in name or name in ("", ".", ".."):
        return False
    return (name in LIBRARY_DB_FILES or name in LIBRARY_TOKEN_STORE_FILES
            or name in LIBRARY_TLS_FILES or name in PERSON_SAVE_FILES
            or name == PERSON_SAVE_KEPT or name == BOSUN_CLIENT_TOKEN_NAME
            or name in GRANTED_MARKERS or name.endswith("-token"))


def check_library_set(files: dict[str, Path]) -> None:
    """Refuses, naming every name left over, when `files` holds one `place_library_set` does
    not recognise -- called before any job is stopped or any file on this machine is replaced,
    so a library backup that carries an unrecognised file changes nothing."""
    unrecognised = sorted(name for name in files if not _library_set_recognised(name))
    if unrecognised:
        raise RestoreError(
            "the library backup names files this restore does not recognise: "
            + ", ".join(unrecognised))


def check_orient_set(files: dict[str, Path]) -> None:
    """Refuses, naming every name left over, when `files` holds one `place_orient_set` does
    not recognise, or is missing `ORIENT_DB_FILE` outright -- called before any job is stopped
    or any file on this machine is replaced."""
    if ORIENT_DB_FILE not in files:
        raise RestoreError(f"the orient backup carries no {ORIENT_DB_FILE}")
    extra = sorted(set(files) - {ORIENT_DB_FILE})
    if extra:
        raise RestoreError(
            "the orient backup names files this restore does not recognise: "
            + ", ".join(extra))


def place_orient_set(files: dict[str, Path], targets: RestoreTargets) -> dict[str, str]:
    source = files.get(ORIENT_DB_FILE)
    if source is None:
        raise RestoreError(f"the orient backup carries no {ORIENT_DB_FILE}")
    _replace_file(targets.orient_db, source, 0o600)
    _drop_wal_shm(targets.orient_db)
    extra = set(files) - {ORIENT_DB_FILE}
    if extra:
        raise RestoreError(
            "the orient backup names files this restore does not recognise: "
            + ", ".join(sorted(extra)))
    return {ORIENT_DB_FILE: "database"}


def check_gateway_spend_set(files: dict[str, Path]) -> None:
    """Refuses, naming every name left over, when `files` holds one `place_gateway_spend_set`
    does not recognise, or is missing the database or its own row-count manifest outright --
    called before any job is stopped or any file on this machine is replaced."""
    missing = [name for name in (GATEWAY_SPEND_DB_FILE, GATEWAY_SPEND_MANIFEST_FILE)
              if name not in files]
    if missing:
        raise RestoreError(f"the gateway-spend backup carries no {', '.join(missing)}")
    extra = sorted(set(files) - {GATEWAY_SPEND_DB_FILE, GATEWAY_SPEND_MANIFEST_FILE})
    if extra:
        raise RestoreError(
            "the gateway-spend backup names files this restore does not recognise: "
            + ", ".join(extra))


def _gateway_spend_row_count(db_path: Path) -> int:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return conn.execute(f"SELECT count(*) FROM {GATEWAY_SPEND_TABLE}").fetchone()[0]
    finally:
        conn.close()


def place_gateway_spend_set(files: dict[str, Path], targets: RestoreTargets) -> dict[str, str]:
    """Place the model gateway's own spend record: the restored file at mode 0600, with any
    leftover `-wal`/`-shm` beside it dropped first, as the restore order's step for every other
    database this slice places. Then runs SQLite's own `integrity_check` on the placed file and
    counts its own `calls` table, failing when either disagrees with what `sets.build_gateway_spend`
    recorded beside the backup -- the off-site specification's own rule for this set."""
    check_gateway_spend_set(files)
    try:
        manifest = json.loads(files[GATEWAY_SPEND_MANIFEST_FILE].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RestoreError("the gateway-spend manifest could not be read") from None
    if not isinstance(manifest, dict) or not isinstance(manifest.get("calls_row_count"), int):
        raise RestoreError("the gateway-spend manifest does not hold the expected shape")

    dest = targets.gateway_spend_db
    _replace_file(dest, files[GATEWAY_SPEND_DB_FILE], 0o600)
    _drop_wal_shm(dest)

    conn = sqlite3.connect(str(dest))
    try:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    finally:
        conn.close()
    if integrity != ["ok"]:
        raise RestoreError("the restored gateway spend record failed integrity_check")
    row_count = _gateway_spend_row_count(dest)
    if row_count != manifest["calls_row_count"]:
        raise RestoreError(
            f"the restored gateway spend record holds {row_count} row(s) in calls; the "
            f"backup's own manifest names {manifest['calls_row_count']}")
    return {GATEWAY_SPEND_DB_FILE: "database"}


def read_person_id(library_db_path: Path) -> str | None:
    """The restored `library.db`'s own `bootstrap_record.person_id`, or `None` when the
    restored database names none -- a backup taken before the Library bootstrapped anyone."""
    conn = sqlite3.connect(str(library_db_path))
    try:
        try:
            row = conn.execute("SELECT person_id FROM bootstrap_record WHERE id = 1").fetchone()
        except sqlite3.OperationalError:
            return None
    finally:
        conn.close()
    return row[0] if row is not None else None


def write_person_id(person_id: str | None, operator_config_path: Path) -> str | None:
    """`person_id`, written into `operator_config_path`'s own `person_id` key, replacing
    whatever the new install wrote there: the new install's own id is for a person this backup
    never knew about. Returns `person_id` unchanged, or does nothing and returns `None` when
    `person_id` is `None` -- a backup naming none, left exactly as the new install made it."""
    if person_id is None:
        return None
    try:
        content = json.loads(operator_config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        content = {}
    except (OSError, ValueError) as exc:
        raise RestoreError(f"{operator_config_path} could not be read: {exc}") from None
    if not isinstance(content, dict):
        raise RestoreError(f"{operator_config_path} is not a JSON object; refusing to change it")
    mode = operator_config_path.stat().st_mode & 0o777 if operator_config_path.exists() else 0o600
    content["person_id"] = person_id
    operator_config_path.parent.mkdir(parents=True, exist_ok=True)
    st.write_private(operator_config_path,
                     (json.dumps(content, indent=2, sort_keys=True) + "\n").encode("utf-8"), mode)
    return person_id


def correct_person_id(library_db_path: Path, operator_config_path: Path) -> str | None:
    """`read_person_id`, then `write_person_id`: the restore order's step 6, for one account's
    own operator.json, on a single-account install, where the same account owns both the
    Library's just-restored database and the one operator.json there is to correct. On a two-
    or three-account install `restore` calls the two halves separately instead, reading the id
    only once, as root, before dropping into any account -- every operator.json but the
    Library's own belongs to an account that cannot read the Library's database at all."""
    return write_person_id(read_person_id(library_db_path), operator_config_path)


def place_knowledge_set(files: dict[str, Path], targets: RestoreTargets, *,
                        git: Callable[..., "subprocess.CompletedProcess"] | None = None
                        ) -> dict[str, str]:
    """The restore order's step 11: fetch the bundle into `targets.knowledge_repo`'s own
    `main`, reset to it, and force-push to its own remote. Refuses, naming the remote, when
    that remote is not a folder on this machine, because the push would replace whatever it
    serves right now -- the operator decides that by hand, this module never guesses."""
    git = git or _run_git
    check_knowledge_set(files)
    source = files[KNOWLEDGE_BUNDLE_NAME]
    repo = targets.knowledge_repo
    check_knowledge_repo(repo, git=git)
    fetched = git("fetch", str(source), "main:refs/remotes/backup/main", cwd=repo)
    if fetched.returncode != 0:
        raise RestoreError(f"could not fetch the knowledge bundle: {fetched.stderr.strip()}")
    reset = git("reset", "--hard", "backup/main", cwd=repo)
    if reset.returncode != 0:
        raise RestoreError(f"could not reset the knowledge repository: {reset.stderr.strip()}")
    pushed = git("push", "--force", "origin", "main", cwd=repo)
    if pushed.returncode != 0:
        raise RestoreError(f"could not push the restored knowledge repository: {pushed.stderr.strip()}")
    return {KNOWLEDGE_BUNDLE_NAME: "pushed"}


def _run_git(*args: str, cwd: Path) -> "subprocess.CompletedProcess":
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True,
                          check=False)


def check_knowledge_repo(repo: Path, *,
                         git: Callable[..., "subprocess.CompletedProcess"] | None = None) -> None:
    """Refuses, naming the remote, when `repo`'s origin is not a folder on this machine, because
    `place_knowledge_set`'s push would replace whatever that remote serves right now -- the
    operator decides that by hand, this module never guesses. Called before any job is stopped,
    and again by `place_knowledge_set` itself."""
    git = git or _run_git
    origin = git("remote", "get-url", "origin", cwd=repo)
    url = origin.stdout.strip()
    if origin.returncode != 0 or not url:
        raise RestoreError(f"{repo} names no origin; cannot tell where its main is served from")
    local = url[len("file://"):] if url.startswith("file://") else url
    if "://" in local or not Path(local).is_dir():
        raise RestoreError(
            f"{repo}'s origin ({url}) is not a folder on this machine. Restoring the knowledge "
            f"repository would force-push over whatever that remote serves right now. Stop and "
            f"decide by hand whether that is what you want, then push the restored bundle "
            f"yourself.")


def check_knowledge_set(files: dict[str, Path]) -> None:
    """Refuses when `files` lacks the bundle, or names every name left over when it holds one
    `place_knowledge_set` does not recognise -- called before any job is stopped or the
    repository is force-pushed."""
    if KNOWLEDGE_BUNDLE_NAME not in files:
        raise RestoreError(f"the knowledge backup carries no {KNOWLEDGE_BUNDLE_NAME}")
    extra = sorted(set(files) - {KNOWLEDGE_BUNDLE_NAME})
    if extra:
        raise RestoreError(
            "the knowledge backup names files this restore does not recognise: "
            + ", ".join(extra))


def _agent_runs_entries(client: s3.Client, prefix: str) -> list[tuple[str, str, str]]:
    """Every run object this entity's `agent-runs` set holds, and each session's newest version,
    as `(key, day, name)`,
    with `day` and `name` already checked against `_refuse_unsafe_name` -- these objects carry
    no manifest entry of their own (`sets.py`, "AGENT-RUNS OBJECTS ARE THEIR OWN BACKUPS"), so
    this is the only check either ever gets before it is used to build the path it is unpacked
    under."""
    entries: list[tuple[str, str, str]] = []
    base = f"{prefix}/runs/"
    for key in client.list_keys(prefix=base):
        if not key.endswith(".tar.gpg"):
            continue
        parts = key[len(base):].split("/")
        if len(parts) < 2:
            raise RestoreError(f"the bucket names an agent-runs object this restore does "
                               f"not recognise: {key!r}")
        day, name = parts[0], parts[1][: -len(".tar.gpg")]
        _refuse_unsafe_name(day)
        _refuse_unsafe_name(name)
        entries.append((key, day, name))

    # A session is uploaded again under a new content digest each time it changes, and every
    # version is kept. Each version is a whole snapshot of the session, so only the newest one
    # is unpacked: unpacking several into one directory would leave files a later version
    # dropped, and the listing's own order is by digest, which says nothing about age. Each
    # digest key is written once, so its LastModified is when that version was uploaded.
    base = f"{prefix}/sessions/"
    newest: dict[tuple[str, str], tuple[str, str]] = {}
    for version in client.list_versions(prefix=base):
        key = version.key
        if version.is_delete_marker or not version.is_latest or not key.endswith(".tar.gpg"):
            continue
        parts = key[len(base):].split("/")
        if len(parts) < 2:
            raise RestoreError(f"the bucket names an agent-runs object this restore does "
                               f"not recognise: {key!r}")
        day, name = parts[0], parts[1]
        _refuse_unsafe_name(day)
        _refuse_unsafe_name(name)
        candidate = (version.last_modified, key)
        if (day, name) not in newest or candidate > newest[(day, name)]:
            newest[(day, name)] = candidate
    for (day, name), (_modified, key) in sorted(newest.items()):
        entries.append((key, day, name))
    return entries


def unpack_agent_runs(client: s3.Client, prefix: str, home: crypt.GpgHome,
                      private_key_file: Path, passphrase: str, agent_runs_root: Path,
                      work_dir: Path, *, owner: tuple[int, int] | None = None) -> dict[str, int]:
    """The restore order's step 12's own unpacking: every run and session object this entity's
    `agent-runs` set holds, downloaded, decrypted and unpacked under `agent_runs_root` at the
    day and name its own key names, checked by `_agent_runs_entries` before any of them is used
    to build a path. Never a manifest's own object list: these objects are each their own
    backup and carry no entry there (`sets.py`, "AGENT-RUNS OBJECTS ARE THEIR OWN BACKUPS"), so
    gpg's own authenticated decryption is this step's only other integrity check.

    Every object is downloaded and decrypted as root (or, on a single account, the operator),
    the same as every other set -- gpg needs no account other than the one running this process
    at all. `owner`, given on a two- or three-account install, is the entity's own agents
    account that owns `agent_runs_root`: `_grant_access` hands it the one decrypted tar root
    just wrote, and the extraction alone -- the only step that writes under that account's own
    home -- runs in a child dropped to it (`settings.run_as_account`)."""
    unpacked = 0
    for key, day, name in _agent_runs_entries(client, prefix):
        ciphertext = work_dir / "agent-runs-object.tar.gpg"
        client.get_object(key, ciphertext)
        plaintext = work_dir / "agent-runs-object.tar"
        home.decrypt(ciphertext, plaintext, private_key_file, passphrase)
        ciphertext.unlink()
        dest_dir = agent_runs_root / day / name

        def extract() -> None:
            dest_dir.mkdir(parents=True, exist_ok=True)
            with tarfile.open(plaintext, "r") as tar:
                tar.extractall(dest_dir, filter="data")

        if owner is None:
            extract()
        else:
            _grant_access(plaintext, work_dir, owner)
            st.run_as_account(owner[0], owner[1], extract)
        plaintext.unlink()
        unpacked += 1
    return {"unpacked": unpacked}


def check_archives_set(files: dict[str, Path], manifest: dict) -> None:
    """Refuses what `stage_archives_set` would refuse -- a key outside the Archives export's
    shape, an unsafe carried path, or a blob ref that is not a hex digest -- called before any job
    is stopped or any file on this machine is replaced, so a bad Archives backup changes nothing."""
    export_prefix = f"{sets.ARCHIVES_STAGING_SUBDIR}/"
    for name in files:
        if not name.startswith(export_prefix):
            raise RestoreError("the manifest names an object outside the Archives export's shape")
        _refuse_unsafe_name(name[len(export_prefix):])
    for ref in manifest.get("blob_refs") or []:
        if not isinstance(ref, str) or not BLOB_REF_RE.match(ref):
            raise RestoreError("the manifest names a blob ref this restore refuses to write")


def stage_archives_set(files: dict[str, Path], client: s3.Client, prefix: str,
                       home: crypt.GpgHome, private_key_file: Path, passphrase: str,
                       manifest: dict, stage_dir: Path) -> Path:
    """Lays out the Archives export's own shape under `stage_dir/archives`, for
    `RestoreHooks.import_archives`, exactly as `backup_export.py` wrote it and
    `backup_import.py` reads it back: the dated-copy files `files` already holds (each one
    keyed by `sets.ARCHIVES_STAGING_SUBDIR` plus its own path relative to the export directory
    -- see the module docstring), placed back at that same relative path, manifest.json and the
    Depository's own `depository/` files included; and every blob `manifest["blob_refs"]`
    names, downloaded, decrypted, checked against its own ref -- a blob's name IS its own
    content hash (`sets.py`, "A blob's name IS its own content hash") -- and placed at
    `blobs/<first two hex characters of its ref>/<ref>`, the same shard the bucket keeps it
    under. Refuses, before writing anything, a key this restore did not itself stage under
    `ARCHIVES_STAGING_SUBDIR` or that `_refuse_unsafe_name` would refuse."""
    archives_dir = stage_dir / "archives"
    # 0700 whatever the umask, for the reason `restore`'s own per-set staging directories are.
    st.ensure_dir(archives_dir, 0o700)
    export_prefix = f"{sets.ARCHIVES_STAGING_SUBDIR}/"
    for name, source in files.items():
        if not name.startswith(export_prefix):
            raise RestoreError("the manifest names an object outside the Archives export's shape")
        rel = name[len(export_prefix):]
        _refuse_unsafe_name(rel)
        dest = archives_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(source), str(dest))
    blobs_dir = archives_dir / "blobs"
    blobs_dir.mkdir(parents=True, exist_ok=True)
    for ref in manifest.get("blob_refs") or []:
        if not BLOB_REF_RE.match(ref):
            raise RestoreError("the manifest names a blob ref this restore refuses to write")
        ciphertext = stage_dir / f"{ref}.gpg"
        client.get_object(f"{prefix}/blobs/{ref[:2]}/{ref}.gpg", ciphertext)
        shard_dir = blobs_dir / ref[:2]
        shard_dir.mkdir(parents=True, exist_ok=True)
        plaintext = shard_dir / ref
        home.decrypt(ciphertext, plaintext, private_key_file, passphrase)
        ciphertext.unlink()
        if _sha256_file(plaintext) != ref:
            raise RestoreError(f"a blob decrypted to content that does not match its own ref {ref}")
    return archives_dir


# -- the orchestration --------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class RestoreHooks:
    """The boundary this module calls and never reimplements: stopping and starting Builder's
    own jobs, and the Library's own import of the Archives. The caller wires each one to the
    real mechanism (`install-jobs`, the Library's own import counterpart to `backup_export.py`);
    a test stubs every one of them."""

    stop_jobs: Callable[[], None]
    run_job_preparation_and_start_library: Callable[[], None]
    import_archives: Callable[[Path], dict]
    # Called once per knowledge set placed, with the account that owns it on a two- or
    # three-account install (`None` on a single account), since only that account holds the
    # credential the sync presents.
    sync_knowledge_index: Callable[[str | None], None]
    start_everything_else: Callable[[], None]
    check_whoami: Callable[[], dict]
    # Step 9, on a two- or three-account install alone (the restore order's own step 9):
    # `deliver-library-credentials`, re-run so every account's own already-delivered tokens are
    # replaced by the ones this run just restored to the Library's own account -- it compares
    # contents, not existence (see the module docstring). A no-op on a single account, which
    # never calls this at all.
    deliver_library_credentials: Callable[[], None] = lambda: None


def restore(*, clients: "list[s3.Client] | dict[str, list[s3.Client]]", entities: list[str],
           private_key_file: Path, passphrase: str,
           installed_version: str, installed_shape: str, installed_entities: list[str],
           targets: "RestoreTargets | dict[str, RestoreTargets]", hooks: RestoreHooks,
           work_dir: Path, at: str | None = None, without: tuple[str, ...] = ()) -> dict:
    """Restore this install from the buckets `clients` open: the Library's backup at `at`
    (default: its newest), and every other set's own backup nearest to it (`locate_sets`).
    Refuses first on a release, shape or entity mismatch, then downloads, decrypts and checks
    every file before changing anything, as the module docstring's own restore order describes.
    The report's `sources` names the folder each set came from, and `not_found` each set these
    buckets hold no backup of. `without` names a set to skip outright; the only one this slice
    names is `"archives"`, which skips the Archives set -- and so its own import -- entirely.

    On a single-account install `targets` is one `RestoreTargets` covering every set, and this
    process already is the one account there is: every placement below runs directly, exactly
    as before this slice. On a two- or three-account install `targets` is `{account name:
    RestoreTargets}`, one entry per owning account (`settings.owning_account`'s own names), and
    this process is root. `clients` is split the same way: a list on a single account, and
    `{account name: list}` on an administered install, so that a set is only ever read from a
    bucket its own account writes to (`locate_sets`). Placing a set runs in a child dropped to
    that set's own owning account (`settings.run_as_account`), after `_grant_access` hands that
    account read access to its own already-decrypted plaintext. See the module docstring."""
    if installed_shape not in ("single", "two", "three"):
        raise RestoreError(f"{installed_shape!r} is not an install shape this restore knows")
    administered = installed_shape != "single"
    system = "Darwin" if administered else None  # Builder is macOS-only from 1.0 (decision 0042).

    def account_for(set_id: str) -> str | None:
        return st.owning_account(set_id, entities, system=system) if administered else None

    def targets_for(set_id: str) -> RestoreTargets:
        return targets[account_for(set_id)] if administered else targets

    def clients_for(set_id: str) -> list[s3.Client]:
        return clients.get(account_for(set_id), []) if administered else clients

    def as_account(account: str, action):
        """`action()` in a child dropped to `account`, with that account's own `HOME` set
        first. `settings.run_as_account` already sets the child's `HOME` to the dropped
        account's; setting it here too keeps this action's own environment explicit."""
        uid, gid, account_home = st.account_ids(account)

        def run():
            os.environ["HOME"] = str(account_home)
            return action()
        return st.run_as_account(uid, gid, run)

    def place(set_id: str, set_work_dir: Path, fn, *args):
        """Calls `fn(*args)` -- one of the placement functions above -- directly on a
        single-account install, or, on an administered one, inside a child dropped to
        `set_id`'s own owning account, after granting that account access to `set_work_dir`."""
        if not administered:
            return fn(*args)
        uid, gid, _home = st.account_ids(account_for(set_id))
        _grant_access(set_work_dir, work_dir, (uid, gid))
        return as_account(account_for(set_id), lambda: fn(*args))

    prefixes = set_prefixes(entities)
    with crypt.GpgHome() as home:
        wanted = {set_id: prefix for set_id, prefix in prefixes.items() if set_id not in without}
        sources = locate_sets(clients_for, wanted, at)

        manifests: dict[str, dict] = {}
        for set_id, source in sources.items():
            manifest = fetch_manifest(source.client, prefixes[set_id], source.folder, home,
                                      private_key_file, passphrase, work_dir, source.cadence)
            check_manifest_matches(manifest, folder_release=_folder_release(source.folder),
                                   installed_version=installed_version,
                                   installed_shape=installed_shape,
                                   installed_entities=installed_entities)
            manifests[set_id] = manifest

        # Nothing beyond these small, encrypted manifests has been downloaded yet, and nothing
        # on this machine has changed.
        decrypted: dict[str, dict[str, Path]] = {}
        set_work_dirs: dict[str, Path] = {}
        for set_id, manifest in manifests.items():
            if set_id.startswith("agent-runs:"):
                continue
            # Each set gets its own directory: `library` and `archives` both carry a
            # `cold.db` and a `vectors.db` of their own (sets.py's own module docstring,
            # "`library` AND `archives` SHARE ONE EXPORT"), and a shared, flat directory
            # would let one overwrite the other before either was placed -- and, on an
            # administered install, would let `_grant_access` hand one set's own plaintext to
            # an account that owns a different one.
            set_work_dir = work_dir / f"decrypted-{set_id.replace(':', '_')}"
            # 0700 from the start, whatever the umask: on an administered install the first
            # `_grant_access` makes `work_dir` traversable to every account while sets not yet
            # placed still wait here (security review).
            st.ensure_dir(set_work_dir, 0o700)
            set_work_dirs[set_id] = set_work_dir
            source = sources[set_id]
            decrypted[set_id] = fetch_and_decrypt_objects(
                source.client, manifest, home, private_key_file, passphrase, set_work_dir,
                key_prefix=f"{prefixes[set_id]}/daily/{source.folder}/",
                read_prefix=f"{prefixes[set_id]}/{source.cadence}/{source.folder}/")

        # Every file name this restore is about to place, and every agent-runs object's own
        # key, checked before a single job is stopped or a single file on this machine changes
        # -- the same standard a carried Archives path is already held to.
        if "library" in decrypted:
            check_library_set(decrypted["library"])
        if "orient" in decrypted:
            check_orient_set(decrypted["orient"])
        if "gateway-spend" in decrypted:
            check_gateway_spend_set(decrypted["gateway-spend"])
        if "archives" in decrypted:
            check_archives_set(decrypted["archives"], manifests["archives"])
        for set_id in decrypted:
            if set_id.startswith("knowledge:") and targets_for(set_id).knowledge_repo is not None:
                check_knowledge_set(decrypted[set_id])
                repo = targets_for(set_id).knowledge_repo
                if not administered:
                    check_knowledge_repo(repo)
                    continue
                # The owning account chose this path (its own `builder-root`), so its git config is
                # read as that account, never as root -- the way `place_knowledge_set` reads it.
                try:
                    as_account(account_for(set_id), lambda repo=repo: check_knowledge_repo(repo))
                except st.SettingsError as exc:
                    raise RestoreError(str(exc)) from exc
        for set_id, prefix in prefixes.items():
            if (set_id.startswith("agent-runs:") and set_id in manifests
                    and targets_for(set_id).agent_runs_root is not None):
                _agent_runs_entries(sources[set_id].client, prefix)

        # Staged here, before anything changes, because this is where each blob is downloaded and
        # checked against its own hash.
        archives_dir = None
        if "archives" in decrypted:
            archives_dir = stage_archives_set(
                decrypted["archives"], sources["archives"].client, prefixes["archives"], home,
                private_key_file, passphrase, manifests["archives"], work_dir)

        report: dict = {
            "sources": {set_id: source.folder for set_id, source in sources.items()},
            "not_found": [set_id for set_id in wanted if set_id not in sources]}
        hooks.stop_jobs()

        if "library" in decrypted:
            report["library"] = place(
                "library", set_work_dirs["library"], place_library_set, decrypted["library"],
                targets_for("library"))
        if "orient" in decrypted:
            report["orient"] = place(
                "orient", set_work_dirs["orient"], place_orient_set, decrypted["orient"],
                targets_for("orient"))
        if "gateway-spend" in decrypted:
            report["gateway-spend"] = place(
                "gateway-spend", set_work_dirs["gateway-spend"], place_gateway_spend_set,
                decrypted["gateway-spend"], targets_for("gateway-spend"))

        if not administered:
            library_db = targets.library_state / DB_NAME
            if library_db.is_file():
                report["person_id"] = correct_person_id(library_db, targets.operator_config)
        else:
            library_db = targets_for("library").library_state / DB_NAME
            if library_db.is_file():
                # Read once, by a child dropped to the Library's own account, which owns the
                # database: opening it as root could leave root-owned -wal and -shm files in
                # that account's home. Every other account's own operator.json belongs to an
                # account that cannot read the database at all (see the module docstring), so
                # root carries the id across.
                person_id = as_account(account_for("library"), lambda: read_person_id(library_db))
                for account, account_targets in targets.items():
                    if account_targets.operator_config is None:
                        continue
                    written = as_account(
                        account,
                        lambda path=account_targets.operator_config: write_person_id(person_id, path))
                    if account == account_for("library"):
                        report["person_id"] = written

        hooks.run_job_preparation_and_start_library()
        if administered:
            hooks.deliver_library_credentials()

        if archives_dir is not None:
            if administered:
                # The import runs as the Library's own account (`hooks.import_archives`, which
                # drops to it), so that account needs the staged plaintext the same way every
                # set `place` hands over does.
                uid, gid, _home = st.account_ids(account_for("archives"))
                _grant_access(archives_dir, work_dir, (uid, gid))
            report["archives"] = hooks.import_archives(archives_dir)

        for set_id in sorted(decrypted):
            if set_id.startswith("knowledge:") and targets_for(set_id).knowledge_repo is not None:
                report[set_id] = place(
                    set_id, set_work_dirs[set_id], place_knowledge_set, decrypted[set_id],
                    targets_for(set_id))
                hooks.sync_knowledge_index(account_for(set_id))

        for set_id, prefix in prefixes.items():
            if (set_id.startswith("agent-runs:") and set_id in manifests
                    and targets_for(set_id).agent_runs_root is not None):
                owner = None
                if administered:
                    uid, gid, _home = st.account_ids(account_for(set_id))
                    owner = (uid, gid)
                report[set_id] = unpack_agent_runs(
                    sources[set_id].client, prefix, home, private_key_file, passphrase,
                    targets_for(set_id).agent_runs_root, work_dir, owner=owner)

        hooks.start_everything_else()
        report["whoami"] = hooks.check_whoami()
    return report


# -- project-db: restoring one accepted set's own database (slice 3) --------------------------
#
# Entirely independent of `restore`, above: an install restore never reads a `project-db`
# object at all (`set_prefixes` never names one kind), and `restore_project_db` never places a
# Builder file, stops a job, or touches any account but the one running it -- it only downloads
# and decrypts a dump this account can already reach, then runs `pg_restore` against a target
# the caller names directly (`into`, `port`, `role`, `database`), never a configured cluster.
#
# `restore_project_db_sqlite`, below the PostgreSQL functions this section builds, is this same
# shape's own SQLite twin (the SQLite databases section): it names a target file directly
# (`into_file`), never a configured source, and never reads a cluster either.

# A UTC calendar date, as `--date` takes it: matched against a project-db backup folder's own
# leading "YYYYMMDD" (`engine._folder_name`'s own shape), never the whole timestamp -- `--date`
# picks a day's copy, not one exact run.
PROJECT_DB_DATE_RE = re.compile(r"^(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})$")


def project_db_prefix(project: str, database: str) -> str:
    """The bucket key prefix a project-db set's own dumps live under --
    `project-db/<project>/<database>`, `sets.project_db_specs`'s own literal, duplicated here
    for the reason every such literal in this codebase already is: this module takes a set id
    apart itself (`st.parse_project_db_set_id`) rather than reading a `SetSpec`."""
    return f"project-db/{project}/{database}"


def find_project_db_folder(client: s3.Client, prefix: str, date: str | None) -> str:
    """The backup folder to restore for a project-db set at `prefix`: the newest
    (`_latest_folder`) by default, or the one `date` (`YYYY-MM-DD`) names -- matched against a
    folder's own leading calendar date, the latest one that day when more than one run
    happened. Raises `RestoreError`, one line, naming no path under a home directory, when
    `date` is not that shape or nothing matches."""
    if date is None:
        folder = _latest_folder(client, prefix)
        if folder is None:
            raise RestoreError(
                "no backup found for this project-db set in this bucket. Nothing has been "
                "changed.")
        return folder
    match = PROJECT_DB_DATE_RE.fullmatch(date)
    if not match:
        raise RestoreError("--date must be given as YYYY-MM-DD")
    day = f"{match['year']}{match['month']}{match['day']}"
    folders: set[str] = set()
    for cadence in CADENCES:
        base = f"{prefix}/{cadence}/"
        folders |= {key[len(base):].split("/", 1)[0] for key in client.list_keys(prefix=base)}
    matching = sorted(folder for folder in folders if folder.startswith(day))
    if not matching:
        raise RestoreError(
            f"no backup found for {date} for this project-db set in this bucket. Nothing has "
            f"been changed.")
    return matching[-1]


def _project_db_restore_first_line(text: str | None) -> str:
    """`text`'s own first line, or `""` when `text` is empty -- the one-line contract
    `sets.py`'s own `build_project_db` already holds `pg_dump`'s and `psql`'s stderr to,
    carried over here since `pg_restore` and `psql` can raise an error naming a path just as
    easily on this side of a restore."""
    stripped = (text or "").strip()
    return stripped.splitlines()[0] if stripped else ""


def _project_db_run_psql(psql: Path, host: str, port: int, role: str, database: str,
                         env: dict, query: str) -> str:
    """One `psql -c` query against `database`, already reachable: its own stdout, stripped.
    Raises `RestoreError`, one line, on a connection or query failure -- the one function every
    check and count below runs a query through."""
    result = subprocess.run(
        [str(psql), "-h", str(host), "-p", str(port), "-U", role, f"--dbname={database}",
         "--no-password", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1", "-c", query],
        capture_output=True, text=True, env=env)
    if result.returncode != 0:
        raise RestoreError(
            _project_db_restore_first_line(result.stderr) or f"psql exited {result.returncode}")
    return result.stdout.strip()


def refuse_nonempty_project_db_target(psql: Path, host: str, port: int, role: str,
                                      database: str, env: dict) -> None:
    """Refuses, before anything is downloaded or restored is touched by `pg_restore`, unless
    `database` already exists, is reachable as `role`, and holds no table outside
    `pg_catalog` and `information_schema` -- the plan's own rule. A connection failure (a
    missing database among its causes) and a table already there both raise through the same
    `RestoreError`, one line, naming neither a path nor a password."""
    try:
        count = _project_db_run_psql(
            psql, host, port, role, database, env,
            "SELECT count(*) FROM pg_tables WHERE schemaname NOT IN "
            "('pg_catalog', 'information_schema')")
    except RestoreError as exc:
        raise RestoreError(f"the target database {database!r} could not be reached as "
                           f"{role!r}: {exc}. Nothing has been changed.") from None
    if count != "0":
        raise RestoreError(
            f"{database!r} already holds a table outside the system schemas; restore only "
            f"into an empty database. Nothing has been changed.")


def _project_db_list_tables(psql: Path, host: str, port: int, role: str, database: str,
                            env: dict) -> list[str]:
    """Every non-system table's own server-quoted name in `database`, the same way
    `sets._project_db_open_snapshot` lists them for a dump, and for the same reason: a `|` or a
    newline in a schema or table name must not split one of psql's own `-t -A` output lines."""
    listing = _project_db_run_psql(
        psql, host, port, role, database, env,
        "SELECT json_build_object('q', format('%I.%I', schemaname, tablename))::text FROM "
        "pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') ORDER BY "
        "schemaname, tablename")
    return [json.loads(line)["q"] for line in listing.splitlines() if line]


def restored_project_db_table_counts(psql: Path, host: str, port: int, role: str,
                                     database: str, env: dict) -> dict[str, int]:
    """Every table's row count in `database`, right after `pg_restore`, keyed the same way
    `sets.build_project_db`'s own manifest already is: the server's own quoted `schema.table`
    name, `pg_catalog` and `information_schema` left out."""
    return {quoted: int(_project_db_run_psql(psql, host, port, role, database, env,
                                             f"SELECT count(*) FROM {quoted}"))
           for quoted in _project_db_list_tables(psql, host, port, role, database, env)}


def restore_project_db(*, client: s3.Client, set_id: str, date: str | None,
                       private_key_file: Path, passphrase: str, into: str, port: int,
                       role: str, database: str, bin_dir: Path, db_password: str | None,
                       work_dir: Path) -> dict:
    """Restore one accepted `project-db` set's own dump into `database`, as the plan's own
    `builder-backup restore --project-db` describes.

    Downloads the chosen copy (the newest, or the one `date` names --
    `find_project_db_folder`), decrypts it, and refuses, before `database` is touched at all,
    unless the decrypted dump's own size and SHA-256 match `sets.build_project_db`'s own
    `project-db-manifest.json` exactly. Only then does it refuse unless `database` already
    exists, is empty and reachable (`refuse_nonempty_project_db_target`), run
    `pg_restore --no-owner --exit-on-error` with the server's own binaries under `bin_dir` (a
    custom-format dump places `CREATE TRIGGER` in its own post-data section, so no trigger
    exists while the rows load and none can change a count), and count every restored table's
    rows (`restored_project_db_table_counts`) against the manifest's own counts -- returned as
    `mismatched_tables`, one entry per table whose count differs, for the caller to print and
    exit non-zero on; never raised, since every table has already been restored by the time
    this runs.

    The database password, when `db_password` is given, reaches `psql` and `pg_restore` only
    through the `PGPASSWORD` environment variable -- `db_password` is the caller's own, read
    from the terminal, never argv -- never on a command line or in a log; with none, peer
    authentication is assumed."""
    parsed = st.parse_project_db_set_id(set_id)
    if parsed is None:
        raise RestoreError(f"{set_id!r} is not a project-db set")
    project, dump_database = parsed
    prefix = project_db_prefix(project, dump_database)

    psql, pg_restore = bin_dir / "psql", bin_dir / "pg_restore"
    for program in (psql, pg_restore):
        if not program.is_file():
            raise RestoreError(f"no {program.name} under --bin-dir {bin_dir}")

    with crypt.GpgHome() as home:
        folder = find_project_db_folder(client, prefix, date)
        cadence = _folder_cadence(client, prefix, folder)
        if cadence is None:
            raise RestoreError(
                f"no manifest found for {folder} under {prefix}/daily/ or {prefix}/monthly/. "
                f"Nothing has been changed.")
        manifest = fetch_manifest(client, prefix, folder, home, private_key_file, passphrase,
                                  work_dir, cadence)
        key_prefix = f"{prefix}/daily/{folder}/"
        files = fetch_and_decrypt_objects(
            client, manifest, home, private_key_file, passphrase, work_dir,
            key_prefix=key_prefix, read_prefix=f"{prefix}/{cadence}/{folder}/")

    dump_path = files.get(f"{dump_database}.dump")
    pd_manifest_path = files.get("project-db-manifest.json")
    if dump_path is None or pd_manifest_path is None:
        raise RestoreError(
            f"the backup at {prefix}/{cadence}/{folder}/ names no dump or no manifest for "
            f"{dump_database!r}. Nothing has been changed.")
    try:
        pd_manifest = json.loads(pd_manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RestoreError(
            "the project-db manifest could not be read. Nothing has been changed.") from None
    if (not isinstance(pd_manifest, dict) or not isinstance(pd_manifest.get("sha256"), str)
            or not isinstance(pd_manifest.get("size"), int)
            or not isinstance(pd_manifest.get("table_counts"), dict)):
        raise RestoreError(
            "the project-db manifest does not hold the expected shape. Nothing has been "
            "changed.")
    if (dump_path.stat().st_size != pd_manifest["size"]
            or _sha256_file(dump_path) != pd_manifest["sha256"]):
        raise RestoreError(
            "the downloaded dump does not match its own manifest's size or SHA-256. Nothing "
            "has been changed.")

    env = dict(os.environ)
    if db_password:
        env["PGPASSWORD"] = db_password

    refuse_nonempty_project_db_target(psql, into, port, role, database, env)

    result = subprocess.run(
        [str(pg_restore), "-h", str(into), "-p", str(port), "-U", role, "--no-password",
         "--no-owner", "--exit-on-error", f"--dbname={database}", str(dump_path)],
        capture_output=True, text=True, env=env)
    if result.returncode != 0:
        raise RestoreError(
            _project_db_restore_first_line(result.stderr) or
            f"pg_restore exited {result.returncode}")

    restored_counts = restored_project_db_table_counts(psql, into, port, role, database, env)
    mismatched = {name: {"expected": expected, "restored": restored_counts.get(name, 0)}
                 for name, expected in pd_manifest["table_counts"].items()
                 if restored_counts.get(name, 0) != expected}
    return {"project": project, "database": dump_database, "restored_into": database,
           "folder": folder, "cadence": cadence, "restored_tables": len(restored_counts), "mismatched_tables": mismatched}


# -- project-db, SQLite: restoring one accepted set's own file (the SQLite databases section) --
#
# `restore_project_db`'s own twin for a SQLite source: the manifest's own `.dump` key names a
# `pg_dump` custom-format file, which a SQLite source never writes (`sets._build_project_db_sqlite`
# writes `<database>.sqlite3` instead), so the two can never be confused into restoring the
# wrong engine's copy under the other's options.

def refuse_existing_sqlite_target(into_file: Path) -> None:
    """Refuses, naming the first one found, when `into_file` or any of its `-wal`, `-shm` or
    `-journal` siblings already exists -- SQLite would otherwise apply a leftover journal to
    the restored database. Checked only after the backup has been downloaded and verified
    against its own manifest (`restore_project_db_sqlite`'s own order, matching
    `refuse_nonempty_project_db_target`'s place in `restore_project_db`).

    Checks with `os.path.lexists`, not `Path.exists`, so a symbolic link at any of the four
    paths is refused even when it is dangling -- `Path.exists` follows a link and reads False
    for one whose target is missing, which would let a planted dangling symlink through this
    refusal and on to `shutil.move`'s write."""
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = into_file.with_name(into_file.name + suffix)
        if os.path.lexists(candidate):
            raise RestoreError(
                f"{candidate} already exists; restore only into a path, and -wal/-shm/-journal "
                f"siblings, that do not exist yet. Nothing has been changed.")


def restore_project_db_sqlite(*, client: s3.Client, set_id: str, date: str | None,
                              private_key_file: Path, passphrase: str, into_file: Path,
                              work_dir: Path) -> dict:
    """Restore one accepted SQLite `project-db` set's own copy into a new file at `into_file`,
    as the SQLite databases section's own `builder-backup restore --project-db ... --into-file`
    describes.

    Downloads the chosen copy (the newest, or the one `date` names -- `find_project_db_folder`),
    decrypts it, and refuses, before `into_file` is touched at all, unless the decrypted copy's
    own size and SHA-256 match `sets._build_project_db_sqlite`'s own `project-db-manifest.json`
    exactly. Only then does it refuse unless `into_file`, and each of its own
    `-wal`/`-shm`/`-journal` siblings, does not already exist (`refuse_existing_sqlite_target`).
    Writes the file at mode 0600, then runs `PRAGMA integrity_check` and counts every ordinary
    table's rows (`sets.project_db_sqlite_table_counts`), comparing them against the manifest's
    own counts. Neither a failed integrity_check nor a row-count mismatch is raised, since the
    file has already been written by the time either is found; both are returned
    (`integrity_check`, `mismatched_tables`) for the caller to print and exit non-zero on, the
    same way `restore_project_db` reports a mismatched table."""
    parsed = st.parse_project_db_set_id(set_id)
    if parsed is None:
        raise RestoreError(f"{set_id!r} is not a project-db set")
    project, dump_database = parsed
    prefix = project_db_prefix(project, dump_database)

    with crypt.GpgHome() as home:
        folder = find_project_db_folder(client, prefix, date)
        cadence = _folder_cadence(client, prefix, folder)
        if cadence is None:
            raise RestoreError(
                f"no manifest found for {folder} under {prefix}/daily/ or {prefix}/monthly/. "
                f"Nothing has been changed.")
        manifest = fetch_manifest(client, prefix, folder, home, private_key_file, passphrase,
                                  work_dir, cadence)
        key_prefix = f"{prefix}/daily/{folder}/"
        files = fetch_and_decrypt_objects(
            client, manifest, home, private_key_file, passphrase, work_dir,
            key_prefix=key_prefix, read_prefix=f"{prefix}/{cadence}/{folder}/")

    dump_path = files.get(f"{dump_database}.sqlite3")
    pd_manifest_path = files.get("project-db-manifest.json")
    if dump_path is None or pd_manifest_path is None:
        raise RestoreError(
            f"the backup at {prefix}/{cadence}/{folder}/ names no SQLite copy or no manifest "
            f"for {dump_database!r}. Nothing has been changed.")
    try:
        pd_manifest = json.loads(pd_manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise RestoreError(
            "the project-db manifest could not be read. Nothing has been changed.") from None
    if (not isinstance(pd_manifest, dict) or not isinstance(pd_manifest.get("sha256"), str)
            or not isinstance(pd_manifest.get("size"), int)
            or not isinstance(pd_manifest.get("table_counts"), dict)):
        raise RestoreError(
            "the project-db manifest does not hold the expected shape. Nothing has been "
            "changed.")
    if (dump_path.stat().st_size != pd_manifest["size"]
            or _sha256_file(dump_path) != pd_manifest["sha256"]):
        raise RestoreError(
            "the downloaded copy does not match its own manifest's size or SHA-256. Nothing "
            "has been changed.")

    refuse_existing_sqlite_target(into_file)

    shutil.move(str(dump_path), str(into_file))
    os.chmod(into_file, 0o600)

    conn = sqlite3.connect(into_file)
    try:
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
    finally:
        conn.close()
    restored_counts = sets.project_db_sqlite_table_counts(into_file)
    mismatched = {name: {"expected": expected, "restored": restored_counts.get(name, 0)}
                 for name, expected in pd_manifest["table_counts"].items()
                 if restored_counts.get(name, 0) != expected}
    return {"project": project, "database": dump_database, "restored_into": str(into_file),
           "folder": folder, "cadence": cadence, "restored_tables": len(restored_counts),
           "mismatched_tables": mismatched, "integrity_check": integrity}
