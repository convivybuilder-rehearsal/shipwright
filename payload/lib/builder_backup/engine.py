"""The backup engine: `run`, sizes, limits, cost, projection and the status report.

**WHAT ONE RUN DOES.** For each set `sets.all_set_specs` names that this account owns, is
turned on, and has a bucket for: build it (`sets.build_set`), run its own `pre_upload` hook if
it has one (`archives` and `agent-runs` do — see `sets.py`, "NEW BLOBS ARE UPLOADED BEFORE THE
DATED COPY" and "AGENT-RUNS OBJECTS ARE THEIR OWN BACKUPS"), encrypt every file it produced to
the operator's public key on local disk, check whether the upload — the files, the manifest,
and whatever that hook found — would take the bucket's `stored_bytes` past its `limit_bytes`,
then upload what the hook found, the files, and the manifest last. **A backup exists once its
manifest does**, so the manifest is always the last object this module uploads for a set, and a
failure after any of that but before the manifest still reads `failed`.

**JUDGED ONE SET AT A TIME, IN A FIXED ORDER.** `sets.all_set_specs` fixes that order (`library`,
`archives`, `orient`, `gateway-spend`, then each entity's own `knowledge:<entity>` and
`agent-runs:<entity>`),
and `sets.project_db_specs` appends every `project-db:<project>:<database>` set settings
records, in settings' own order (never from `entities` — see that function's own docstring); a
set over its own bucket's limit reads `over_limit` and uploads nothing, and the account's next
set still runs.

**THE STATUS FILE IS THE ONLY STATE A RUN CARRIES FORWARD.** `run` reads the account's previous
report (if any) to carry a set's `stored_bytes` and `last_success_at` forward when that set does
not run this time (`off`, `no_bucket`, `skipped`, or a credential/bucket failure), then writes
its own report over it, matching the off-site status contract's field names and rules exactly.
`limit_reached_on` is projected from a size history that lives beside the status file, in its
own file, never inside it.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import pathlib
import secrets
import tempfile
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import crypt, s3, sets
from . import settings as settings_mod

SCHEMA_VERSION = 1
DEFAULT_AGE_LIMIT_HOURS = 48
DEFAULT_DAILY_DAYS = 30
DEFAULT_MONTHLY_MONTHS = 12
PART_LIMIT = 1 << 30  # 1 GiB; a file at or under this still gets one part, .000.
HISTORY_WINDOW_DAYS = 30

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _stamp(dt: datetime) -> str:
    return dt.strftime(TIME_FORMAT)


def _parse(stamp: str) -> datetime:
    return datetime.strptime(stamp, TIME_FORMAT).replace(tzinfo=timezone.utc)


def new_run_id() -> str:
    return "bkr_" + secrets.token_hex(13)


def _folder_name(now: datetime, builder_version: str) -> str:
    return f"{now.strftime('%Y%m%dT%H%M%SZ')}-v{builder_version}"


# -- splitting and hashing ----------------------------------------------------

def split_file(path: pathlib.Path, dest_dir: pathlib.Path, *, name: str | None = None,
               part_limit: int = PART_LIMIT) -> list[pathlib.Path]:
    """`path`, split into `dest_dir/<name>.NNN` parts of at most `part_limit` bytes each.
    `name` defaults to `path.name`; a caller that needs a part's own key to carry more than a
    bare basename (`_backup_one`'s own per-file loop, for a kind whose dated copy is nested --
    see `sets.py`'s own `ARCHIVES_STAGING_SUBDIR`) passes one with its own `/`, and this
    function creates whatever directory under `dest_dir` that needs. A file at or under the
    limit still gets exactly one part, `.000`."""
    name = path.name if name is None else name
    size = path.stat().st_size
    parts: list[pathlib.Path] = []
    with open(path, "rb") as src:
        index = 0
        while True:
            written = 0
            part_path = dest_dir / f"{name}.{index:03d}"
            part_path.parent.mkdir(parents=True, exist_ok=True)
            with open(part_path, "wb") as dst:
                while written < part_limit:
                    chunk = src.read(min(65536, part_limit - written))
                    if not chunk:
                        break
                    dst.write(chunk)
                    written += len(chunk)
            os.chmod(part_path, 0o600)
            parts.append(part_path)
            if written < part_limit or src.tell() >= size:
                break
            index += 1
    return parts


def _sha256_file(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


# -- sizes, cost ---------------------------------------------------------------

def bucket_total_bytes(client: s3.Client) -> int:
    """Every object version in the whole bucket — what the provider bills it for."""
    return sum(v.size or 0 for v in client.list_versions())


def prefix_total_bytes(client: s3.Client, prefix: str) -> int:
    """Every object version under one set's own prefix."""
    return sum(v.size or 0 for v in client.list_versions(prefix=f"{prefix}/"))


def monthly_cost(stored_bytes: int, price: dict) -> float:
    """`stored_bytes` divided by 2**30 (a gigabyte of S3 storage, not 10**9), times
    `price["per_gb_month"]`."""
    return stored_bytes / (1 << 30) * price["per_gb_month"]


# -- limit projection, from a size history kept beside the status file --------

def load_size_history(path: pathlib.Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_size_history(path: pathlib.Path, history: dict) -> None:
    settings_mod.write_private(
        path, (json.dumps(history, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o600)


def project_limit_reached(samples: list[dict], now: datetime, limit_bytes: int | None) -> str | None:
    """The date the bucket's growth over `samples` (each `{"at": ..., "stored_bytes": ...}`,
    already trimmed to the last 30 days) would reach `limit_bytes` — `None` when there is no
    limit, fewer than two samples to measure growth from, or the bucket is not growing."""
    if limit_bytes is None or len(samples) < 2:
        return None
    oldest, newest = samples[0], samples[-1]
    days = (_parse(newest["at"]) - _parse(oldest["at"])).total_seconds() / 86400
    if days <= 0:
        return None
    growth_per_day = (newest["stored_bytes"] - oldest["stored_bytes"]) / days
    if growth_per_day <= 0:
        return None
    remaining = limit_bytes - newest["stored_bytes"]
    if remaining <= 0:
        return now.date().isoformat()
    return (now + timedelta(days=remaining / growth_per_day)).date().isoformat()


def record_bucket_size(history: dict, bucket_id: str, now: datetime, stored_bytes: int) -> list[dict]:
    """Append this run's sample for `bucket_id` to `history`, drop samples older than the
    30-day window, and return the kept list — at least the newest sample, even when it alone
    is older than the window (a bucket checked less often than every 30 days still projects
    from whatever two samples it has)."""
    samples = history.setdefault(bucket_id, [])
    samples.append({"at": _stamp(now), "stored_bytes": stored_bytes})
    cutoff = now - timedelta(days=HISTORY_WINDOW_DAYS)
    kept = [s for s in samples if _parse(s["at"]) >= cutoff] or samples[-1:]
    history[bucket_id] = kept
    return kept


# -- retention, bucket/credential wiring --------------------------------------

def retention_report(entry: dict, expires: bool) -> dict:
    """The contract's own `retention` object for one set's `entry`. `daily_days`/`monthly_months`
    are what `builder-backup retention` last actually applied to the bucket
    (`entry["retention_applied"]`, written by `retention.write_plan`); `recorded` is the
    operator's own wanted values — what was explicitly set with `set retention`, or the 30/12
    defaults otherwise — while they differ from what is applied, and `None` once applying
    retention has caught them up."""
    if not expires:
        return {"daily_days": None, "monthly_months": None, "expires": False, "recorded": None}
    recorded_in = entry.get("retention") or {}
    daily = recorded_in.get("daily_days")
    monthly = recorded_in.get("monthly_months")
    wanted_daily = daily if daily is not None else DEFAULT_DAILY_DAYS
    wanted_monthly = monthly if monthly is not None else DEFAULT_MONTHLY_MONTHS
    applied = entry.get("retention_applied")
    if (applied is not None and applied.get("daily_days") == wanted_daily
            and applied.get("monthly_months") == wanted_monthly):
        return {"daily_days": wanted_daily, "monthly_months": wanted_monthly, "expires": True,
                "recorded": None}
    return {
        "daily_days": applied.get("daily_days") if applied else None,
        "monthly_months": applied.get("monthly_months") if applied else None,
        "expires": True,
        "recorded": {"daily_days": wanted_daily, "monthly_months": wanted_monthly},
    }


def _bucket_descriptor(bucket_cfg: dict) -> dict:
    return {"provider": "aws", "name": bucket_cfg["name"], "region": bucket_cfg["region"],
            "endpoint": bucket_cfg.get("endpoint")}


def build_clients(settings: dict, credential_dir: pathlib.Path) -> dict[str, s3.Client]:
    """One `s3.Client` per bucket this account holds a credential for and that settings still
    defines — every bucket `buckets[]` in the report names."""
    clients: dict[str, s3.Client] = {}
    for bucket_id in settings_mod.list_credentials(credential_dir):
        bucket_cfg = settings["buckets"].get(bucket_id)
        credential = settings_mod.read_credential(credential_dir, bucket_id)
        if bucket_cfg is None or credential is None:
            continue
        try:
            clients[bucket_id] = s3.Client(
                bucket=bucket_cfg["name"], access_key=credential["access_key"],
                secret_key=credential["secret_key"], region=bucket_cfg["region"],
                endpoint=bucket_cfg.get("endpoint"),
                path_style=(bucket_cfg.get("address_style") == "path"))
        except ValueError:
            # An endpoint saved before `set bucket` checked it. The sets that write to this
            # bucket fail by name in `run`; the account's other buckets still run.
            continue
    return clients


# -- the per-set lock ----------------------------------------------------------

def try_lock_set(lock_dir: pathlib.Path, set_id: str) -> int | None:
    """A non-blocking exclusive lock naming `set_id`, or `None` when another run already holds
    it — that account's own run reads `skipped` for this set rather than waiting."""
    settings_mod.ensure_dir(lock_dir, 0o700)
    path = lock_dir / f".lock-{set_id.replace(':', '_')}"
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


# -- monthly, and uploading -----------------------------------------------------

def should_write_monthly(client: s3.Client, prefix: str, now: datetime) -> bool:
    """Whether this is the first success this UTC calendar month for `prefix`: read from the
    bucket's own listing, never a local record, which the design calls out as the thing that
    cannot go stale."""
    year_month = now.strftime("%Y%m")
    monthly_prefix = f"{prefix}/monthly/"
    for key in client.list_keys(prefix=monthly_prefix):
        folder = key[len(monthly_prefix):].split("/", 1)[0]
        if folder.startswith(year_month):
            return False
    return True


def _upload_parts(client: s3.Client, prefix: str, folder: str, parts: list[pathlib.Path],
                  write_monthly: bool, base: pathlib.Path) -> tuple[list[dict], int, int]:
    """Upload `parts` under `prefix/daily/folder/`, and again under `prefix/monthly/folder/`
    when `write_monthly` — the same encrypted bytes, a second object. Each part's own key is
    its path relative to `base` (the per-set staging directory): a bare basename for every kind
    but `archives`, whose own dated-copy files are nested under their own path inside `base`
    (see `sets.py`'s own `ARCHIVES_STAGING_SUBDIR`) — `relative_to` reduces to `part.name` for
    everything else, so this changes nothing for them. Returns the daily objects (for the
    manifest's own listing), the total bytes sent, and the total objects sent."""
    objects = []
    uploaded_bytes = 0
    uploaded_objects = 0
    for part_path in parts:
        size = part_path.stat().st_size
        rel = part_path.relative_to(base).as_posix()
        key = f"{prefix}/daily/{folder}/{rel}"
        client.put_object(key, part_path)
        uploaded_bytes += size
        uploaded_objects += 1
        objects.append({"key": key, "sha256": _sha256_file(part_path), "size": size})
        if write_monthly:
            monthly_key = f"{prefix}/monthly/{folder}/{rel}"
            client.put_object(monthly_key, part_path)
            uploaded_bytes += size
            uploaded_objects += 1
    return objects, uploaded_bytes, uploaded_objects


def _daily_objects(prefix: str, folder: str, parts: list[pathlib.Path],
                   base: pathlib.Path) -> list[dict]:
    """The manifest's listing of `parts` under `prefix/daily/folder/`: each key, SHA-256 and
    size, all known before anything is uploaded. See `_upload_parts` for what a part's own key
    is built from."""
    return [{"key": f"{prefix}/daily/{folder}/{part.relative_to(base).as_posix()}",
             "sha256": _sha256_file(part), "size": part.stat().st_size} for part in parts]


def _backup_one(spec, staging: pathlib.Path, client: s3.Client, bucket_id: str, bucket_cfg: dict,
                bucket_usage: dict, finish, prev: dict, *, public_key_file: pathlib.Path,
                orient_db, knowledge, gateway_spend_db, library_export, builder_version: str,
                install_shape: str, entities: list[str], clock, entry: dict, agent_runs_root,
                clusters: dict) -> dict:
    """Build, encrypt, check against the limit and upload one set, returning its report entry.
    Each stage reports its own failure in one fixed line, so no message from gpg, SQLite, git
    or the provider, which can name a path under a home directory, reaches the report, and one
    set's failure never stops the account's other sets. `project-db` is the one kind whose own
    build reports a subprocess's real stderr line instead — see `sets.py`'s own docstring,
    "PROJECT-DB IS THE ONE EXCEPTION...".
    """
    kind = sets.KINDS[spec.kind]
    # `project` / `database` / `cluster` are only ever on a project-db set's own entry
    # (`settings_mod.record_project_db_accept`); `entry.get(...)` is `None` for every other
    # kind, which never recorded them, so `BuildInputs`'s own project-db fields are simply
    # unread there.
    inputs = sets.BuildInputs(entity=spec.entity, orient_db=orient_db, knowledge=knowledge,
                              gateway_spend_db=gateway_spend_db,
                              library_export=library_export, agent_runs_root=agent_runs_root,
                              agent_runs_include_patterns=tuple(settings_mod.include_patterns(entry)),
                              agent_runs_size_cap_bytes=settings_mod.size_cap_bytes(entry),
                              project_db_project=entry.get("project"),
                              project_db_database=entry.get("database"),
                              project_db_cluster=(clusters.get(entry["cluster"])
                                                  if entry.get("cluster") else None))
    try:
        built_files = sets.build_set(spec, staging, inputs)
    except sets.SetError as exc:
        return finish("failed", str(exc))
    except OSError:
        return finish("failed", "building the set failed")

    # Before anything else is built: what this kind left out of the dated copy (the Archives
    # set's own new blobs — see sets.py, "NEW BLOBS ARE UPLOADED BEFORE THE DATED COPY"), so its
    # size counts against the limit below and it can be uploaded before the dated copy and the
    # manifest that will name it. `None` for every kind but `archives`.
    pre_upload = None
    if kind.pre_upload is not None:
        try:
            pre_upload = kind.pre_upload(inputs, client, spec.prefix, public_key_file, staging, clock)
        except (sets.SetError, crypt.Failed, s3.S3Error, OSError):
            return finish("failed", "blob upload failed")

    folder = _folder_name(clock(), builder_version)
    try:
        encrypted_parts = []
        for built in built_files:
            # A built file's own key is its path relative to `staging` when `build_set` placed
            # it there (every kind but `library`, whose own files stay in the Library export's
            # temp directory) — a bare basename for a flat kind, and a nested path for `archives`
            # (see `sets.py`'s own `ARCHIVES_STAGING_SUBDIR`), which keeps each of its dated
            # files' own place in the export's shape instead of just its basename. Falls back to
            # `built.name` for a kind whose files live outside `staging` altogether.
            key = built.relative_to(staging).as_posix() if built.is_relative_to(staging) else built.name
            encrypted = staging / f"{key}.gpg"
            encrypted.parent.mkdir(parents=True, exist_ok=True)
            crypt.encrypt(built, encrypted, public_key_file)
            encrypted_parts += split_file(encrypted, staging, name=f"{key}.gpg")
        # The manifest is built before any upload, from what will be uploaded, so its own
        # size counts against the limit below; it is still uploaded last.
        manifest = {"created_at": _stamp(clock()), "builder_version": builder_version,
                    "shape": install_shape, "entities": entities,
                    "objects": _daily_objects(spec.prefix, folder, encrypted_parts, staging)}
        if kind.extra_manifest_fields is not None:
            manifest.update(kind.extra_manifest_fields(inputs))
        manifest_path = staging / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        manifest_encrypted = staging / "manifest.json.gpg"
        crypt.encrypt(manifest_path, manifest_encrypted, public_key_file)
        manifest_parts = split_file(manifest_encrypted, staging)
    except (crypt.Failed, sets.SetError, OSError):
        return finish("failed", "encryption failed")

    try:
        write_monthly = should_write_monthly(client, spec.prefix, clock())
    except s3.S3Error:
        return finish("failed", f"bucket {bucket_id!r} could not be listed")
    planned_bytes = (sum(p.stat().st_size for p in encrypted_parts + manifest_parts)
                     * (2 if write_monthly else 1)) + (pre_upload.extra_bytes if pre_upload else 0)
    limit_bytes = bucket_cfg.get("limit_bytes")
    if limit_bytes is not None and bucket_usage[bucket_id] + planned_bytes > limit_bytes:
        return finish("over_limit", None)

    # The new blobs this kind left out of the dated copy, uploaded first — a backup exists once
    # its manifest does, so nothing the manifest is about to name may be uploaded after it.
    extra = {}
    if pre_upload is not None:
        try:
            extra = pre_upload.commit()
        except (sets.SetError, crypt.Failed, s3.S3Error, OSError):
            return finish("failed", "blob upload failed")

    try:
        _objects, files_bytes, files_objects = _upload_parts(
            client, spec.prefix, folder, encrypted_parts, write_monthly, staging)
        _manifest_objects, manifest_bytes, manifest_objects = _upload_parts(
            client, spec.prefix, folder, manifest_parts, write_monthly, staging)
    except (s3.S3Error, OSError):
        return finish("failed", "upload failed")

    uploaded_bytes = files_bytes + manifest_bytes + extra.get("blobs_bytes", 0)
    uploaded_objects = files_objects + manifest_objects + extra.get("blobs_uploaded", 0)
    bucket_usage[bucket_id] += uploaded_bytes

    try:
        stored_bytes = prefix_total_bytes(client, spec.prefix)
    except s3.S3Error:
        stored_bytes = prev.get("stored_bytes", 0) + uploaded_bytes
    return finish("ok", None, uploaded_bytes=uploaded_bytes,
                  uploaded_objects=uploaded_objects,
                  stored_bytes=stored_bytes, succeeded=True)


# -- the status file ------------------------------------------------------------

def read_status(status_path: pathlib.Path) -> dict | None:
    try:
        return json.loads(status_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_status(status_path: pathlib.Path, report: dict) -> None:
    status_path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(status_path.parent, 0o700)
    settings_mod.write_private(
        status_path, (json.dumps(report, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o600)


# -- the run ---------------------------------------------------------------------

def run(*, account: str, entities: list[str], system: str | None, install_shape: str,
        settings: dict, public_key_file: pathlib.Path, credential_dir: pathlib.Path,
        status_path: pathlib.Path, size_history_path: pathlib.Path, builder_version: str,
        trigger: str = "command", request_id: str | None = None,
        orient_db: pathlib.Path | None = None, knowledge: pathlib.Path | None = None,
        gateway_spend_db: pathlib.Path | None = None,
        library_export_inputs: "sets.LibraryExportInputs | None" = None,
        agent_runs_root: pathlib.Path | None = None,
        clock: Callable[[], datetime] | None = None) -> dict:
    """Build, encrypt and upload every set this account owns that is on and has a bucket; write
    and return the contract's report object. `clock` is injected for tests; it defaults to the
    real UTC time and is called once per "now" a step needs, never cached across steps, so a
    test can advance it between them."""
    clock = clock or (lambda: datetime.now(timezone.utc))
    started = clock()
    # A fresh account, every set off, reaches no per-set lock, which is what used to make this
    # directory; the size history and the status are written here whatever the sets did.
    settings_mod.ensure_dir(status_path.parent, 0o700)
    settings_mod.ensure_dir(size_history_path.parent, 0o700)
    previous = read_status(status_path)
    previous_sets = {s["id"]: s for s in (previous or {}).get("sets", [])}
    previous_buckets = {b["name"]: b for b in (previous or {}).get("buckets", [])}

    # `project-db` sets are never derived from `entities` (see `sets.project_db_specs`'s own
    # docstring), so they are read from settings and merged in separately, and their own owning
    # account comes from their cluster, never `settings_mod.owning_account` (which only knows
    # the fixed kinds `all_set_specs` itself builds).
    specs = sets.all_set_specs(entities) + sets.project_db_specs(settings)

    def _owns(spec: "sets.SetSpec") -> bool:
        if system is None:
            return True
        if spec.kind == settings_mod.PROJECT_DB_KIND:
            try:
                return settings_mod.project_db_owning_account(settings, spec.id) == account
            except settings_mod.SettingsError:
                # Its own cluster was removed (`pg-cluster remove`) after it was accepted: no
                # account owns it until the operator reconfigures it, so no account's run
                # reaches it — never a reason to fail every OTHER set this account owns.
                return False
        return settings_mod.owning_account(spec.id, entities, system=system) == account

    owned = [spec for spec in specs if _owns(spec)]

    # `library` and `archives` share one export (see sets.py, "`library` AND `archives` SHARE
    # ONE EXPORT"), so whether it runs, and with which flag, is decided here — before either
    # set's own build is called — from both sets' own `enabled`/`bucket` state, never from
    # just the one this run happens to reach first.
    library_export = None
    if library_export_inputs is not None and any(spec.id in ("library", "archives") for spec in owned):
        library_entry = settings["sets"].get("library") or settings_mod.default_set_settings()
        archives_entry = settings["sets"].get("archives") or settings_mod.default_set_settings()
        want_library = bool(library_entry.get("enabled")) and library_entry.get("bucket") is not None
        want_archives = bool(archives_entry.get("enabled")) and archives_entry.get("bucket") is not None
        if want_library or want_archives:
            library_export = sets.LibraryExportCoordinator(
                library_export_inputs, want_library=want_library, want_archives=want_archives)

    # The export directory holds the Library's databases and token files in plain text, so it
    # is removed however the per-set loop ends, an escaping exception included.
    try:
        clients = build_clients(settings, credential_dir)
        # A bucket this account cannot list fails only the sets that write to it, never the run.
        bucket_usage: dict[str, int | None] = {}
        for bucket_id, client in clients.items():
            try:
                bucket_usage[bucket_id] = bucket_total_bytes(client)
            except s3.S3Error:
                bucket_usage[bucket_id] = None

        set_reports = []
        for spec in owned:
            entry = settings["sets"].get(spec.id) or settings_mod.default_set_settings()
            enabled = bool(entry.get("enabled"))
            bucket_id = entry.get("bucket")
            bucket_cfg = settings["buckets"].get(bucket_id) if bucket_id else None
            prev = previous_sets.get(spec.id) or {}
            price = settings_mod.set_price(entry)
            kind = sets.KINDS[spec.kind]
            base = {
                "id": spec.id, "kind": spec.kind, "entity": spec.entity, "enabled": enabled,
                "bucket": _bucket_descriptor(bucket_cfg) if bucket_cfg else None,
                "age_limit_hours": DEFAULT_AGE_LIMIT_HOURS, "price": price,
                "retention": retention_report(entry, spec.expires),
                # `None` for every kind but `project-db`, whose own `report_fields` overrides
                # it with the project's registry name (the contract's own "project" key).
                "project": None,
                **(kind.report_fields(entry) if kind.report_fields is not None else {}),
            }

            def finish(result: str, error: str | None, *, uploaded_bytes: int = 0,
                       uploaded_objects: int = 0, stored_bytes: int | None = None,
                       succeeded: bool = False, _prev=prev, _base=base) -> dict:
                # `last_success_at` for a set that just succeeded is set to the report's own
                # `finished_at`, below, once that is known — every other result carries the
                # previous report's value forward unchanged. `over_age` is filled in there too,
                # since the contract measures it against the REPORT's finished_at, not a per-set
                # one: a run's many sets finish at slightly different moments, and the contract
                # gives them one shared clock to be judged against.
                sb = _prev.get("stored_bytes", 0) if stored_bytes is None else stored_bytes
                lsa = None if succeeded else _prev.get("last_success_at")
                return {**_base, "result": result, "error": error, "uploaded_bytes": uploaded_bytes,
                        "uploaded_objects": uploaded_objects, "stored_bytes": sb,
                        "last_success_at": lsa, "_succeeded": succeeded,
                        "monthly_cost": monthly_cost(sb, _base["price"])}

            # A generic hook no kind but `project-db` sets today (`settings_mod.record_blocked`,
            # written by `apply_requests`'s own `project_db.reconcile` when a set's registry
            # entity no longer matches the one recorded at accept): report `failed` with that
            # one line and never attempt to build it, checked before `enabled` so a set an
            # operator left on still reports the real reason rather than `off`.
            # A set reconcile turned off because its backing is gone reports `off`, as the plan
            # says; only one turned back on since reports the reason.
            blocked_reason = entry.get("blocked_reason")
            if blocked_reason == settings_mod.PROJECT_DB_GONE_REASON and not enabled:
                blocked_reason = None
            if blocked_reason is not None:
                set_reports.append(finish("failed", blocked_reason))
                continue
            if not enabled:
                set_reports.append(finish("off", None))
                continue
            if bucket_id is None:
                set_reports.append(finish("no_bucket", None))
                continue
            client = clients.get(bucket_id)
            if client is None or bucket_cfg is None:
                reason = (f"bucket {bucket_id!r} has an endpoint the S3 client refuses"
                          if bucket_cfg is not None and bucket_id in settings_mod.list_credentials(credential_dir)
                          else f"no credential for bucket {bucket_id!r}")
                set_reports.append(finish("failed", reason))
                continue

            if bucket_usage.get(bucket_id) is None:
                set_reports.append(finish("failed", f"bucket {bucket_id!r} could not be listed"))
                continue

            lock_fd = try_lock_set(status_path.parent, spec.id)
            if lock_fd is None:
                set_reports.append(finish("skipped", None))
                continue
            try:
                with tempfile.TemporaryDirectory(
                        prefix=f"run-{spec.id.replace(':', '_')}-", dir=str(status_path.parent)) as staging_name:
                    set_reports.append(_backup_one(
                        spec, pathlib.Path(staging_name), client, bucket_id, bucket_cfg, bucket_usage,
                        finish, prev, public_key_file=public_key_file, orient_db=orient_db,
                        knowledge=knowledge, gateway_spend_db=gateway_spend_db,
                        library_export=library_export, builder_version=builder_version,
                        install_shape=install_shape, entities=entities, clock=clock,
                        entry=entry, agent_runs_root=agent_runs_root,
                        clusters=settings.get("clusters", {})))
            finally:
                os.close(lock_fd)
    finally:
        if library_export is not None:
            library_export.cleanup()

    finished = clock()
    for set_report in set_reports:
        if set_report.pop("_succeeded"):
            set_report["last_success_at"] = _stamp(finished)
        age_limit = set_report["age_limit_hours"]
        lsa = set_report["last_success_at"]
        set_report["over_age"] = (False if age_limit is None else
                                  (lsa is None or finished - _parse(lsa) > timedelta(hours=age_limit)))

    history = load_size_history(size_history_path)
    buckets_report = []
    # Every bucket this account holds a credential for and settings defines, as the contract
    # asks, including one whose saved endpoint the client refuses and so has no client.
    for bucket_id in settings_mod.list_credentials(credential_dir):
        bucket_cfg = settings["buckets"].get(bucket_id)
        if bucket_cfg is None:
            continue
        client = clients.get(bucket_id)
        stored = None
        if client is not None:
            try:
                stored = bucket_total_bytes(client)
                samples = record_bucket_size(history, bucket_id, finished, stored)
            except s3.S3Error:
                stored = None
        if stored is None:
            # No fresh figure: report what this run last knew, else the previous report's figure
            # for this bucket, and add no sample a projection would read as real. Never 0 for a
            # bucket that is only unreachable, which would read as empty.
            stored = bucket_usage.get(bucket_id)
            if stored is None:
                stored = previous_buckets.get(bucket_cfg["name"], {}).get("stored_bytes", 0)
            samples = history.get(bucket_id, [])
        buckets_report.append({
            "provider": "aws", "name": bucket_cfg["name"], "region": bucket_cfg["region"],
            "endpoint": bucket_cfg.get("endpoint"), "stored_bytes": stored,
            "limit_bytes": bucket_cfg.get("limit_bytes"),
            "limit_reached_on": project_limit_reached(samples, finished, bucket_cfg.get("limit_bytes")),
        })
    save_size_history(size_history_path, history)

    report = {
        "schema_version": SCHEMA_VERSION, "run_id": new_run_id(), "account": account,
        "started_at": _stamp(started), "finished_at": _stamp(finished), "trigger": trigger,
        "request_id": request_id, "builder_version": builder_version,
        "buckets": buckets_report, "sets": set_reports,
    }
    _write_status(status_path, report)
    return report
