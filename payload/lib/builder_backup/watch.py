"""`builder-backup watch`: one alert card per set that is over its bucket's limit or has had
no successful run within its age limit, on the Slate board host-health-evaluate already
writes to, from the off-site status contract's own `result`/`last_success_at`/
`age_limit_hours` fields.

**WHICH BOARD, AND WHY ONE.** `HOST_HEALTH_SLATE` in `session-agent.env` names the one Slate
board every alert card opens on, the same setting `host_health_evaluate.slate_session_key`
reads (duplicated here rather than imported: this module ships to adopters under `payload/`,
which cannot import `lib/agent-platform`, a different repository entirely — see "REACHING
SLATE" below). Deck and sessions read a board under the account that runs the crew it
belongs to, so every card this module opens, whichever account's set raised it, lands under
one account's own home: the first entity's own `agents` account, or the operator on a
single-account install, which already is that account. A multi-entity install's other
entities' own sets still open their cards on this one board rather than each entity's own —
a deliberate simplification, recorded in the pull request this slice lands in, since nothing
in the off-site build plan or the status contract names a per-entity board and there is no
install to test a split against yet.

**REACHING SLATE.** `lib/agent-platform/slate.py` is importable only once this account's own
`agent-platform` checkout is on `sys.path` — the same `{deploy}/agent-platform/lib/agent-platform`
every job that runs plain (non-shared) agent-platform code already resolves against this
account's own home (`jobs/run-register-api.toml`, `jobs/session-follow-watchdog.toml`, and
`jobs/knowledge-watcher.toml`'s own `single-account-command`). `_import_slate` tries a plain
`import slate` first — so a test can stand in for the whole module by setting
`sys.modules["slate"]` before calling in, with no real agent-platform checkout anywhere —
and only then searches that path, never the other way around.

**NEVER OPENED AS ROOT.** A root-administered install's own report for a set lives under
that set's owning account's own home, mode 0600; this module reads it dropped to that
account, the same discipline `requests.py`'s own `_read_status_fields` already applies to
this exact file, and for the same reason: an account's own report is that account's own
claim, never opened by root directly. The board itself is read and written the same way,
dropped to whichever account its home belongs to.

**A SET NEVER CONFIGURED, OR TURNED OFF, RAISES NOTHING**, judged from the CURRENT settings
(`enabled`, `bucket`), never the last report's own stale copy of them — so disabling a set
resolves its cards on this pass, without waiting for a fresh run to write that into a report.
`decide` is a pure function of that settings dict, one account's own report fields and `now`,
so a stopped or failing backup job (no fresh report at all) still reads as over its age limit
on every later pass, exactly as a run that fails outright does — the report's own `over_age`
is fixed to the run that wrote it and is never read here.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable

from . import engine as engine_mod
from . import settings as settings_mod

PROG = "builder-backup"
SOURCE = "builder-backup"

# -- the follow-shipwright-main job's own heartbeat ----------------------------------------------
#
# A SEPARATE CONDITION FROM THE OFF-SITE SETS, CHECKED ON THE SAME PASS AND THE SAME BOARD.
# `jobs/backup-watch.toml` runs this pass whether or not any off-site set exists, so a job that
# has stopped checking in still raises a card when no backup set was ever configured. Only when
# the install's own opt-in record (`settings_mod.single_account_install_json` on a single
# account, `<prefix>/install.json` on two and three) holds `"follow_shipwright_main": true` is
# this checked at all; with the opt-in off it asks nothing, reads nothing and opens nothing.
FOLLOW_STATE_NAME = "follow-shipwright-main"
FOLLOW_HEARTBEAT_FILENAME = "heartbeat"
FOLLOW_HEARTBEAT_AGE_LIMIT_HOURS = 1
FOLLOW_CONDITION_PREFIX = "follow-shipwright-main:"
FOLLOW_HEARTBEAT_CONDITION = FOLLOW_CONDITION_PREFIX + "heartbeat"
FOLLOW_HEARTBEAT_FIX = ("Check that the follow-shipwright-main job is running and its log under "
                        "the state directory; the next completed check resolves this.")

# -- HOST_HEALTH_SLATE: the one setting naming the board, read the way
# `lib/agent-platform/builder_root.configured_raw` and `crew_key.session_key` already do,
# duplicated for the reason the module docstring gives.

HOST_HEALTH_SLATE_KEY = "HOST_HEALTH_SLATE"
_SESSION_KEY_RE = re.compile(r"[^A-Za-z0-9_-]")
_SESSION_KEY_MAX_LEN = 64


def session_agent_env_path(home: Path) -> Path:
    """`home`'s own `session-agent.env`, the per-account config file every reader of
    `HOST_HEALTH_SLATE` (and every other per-machine setting in it) reads fresh, never sourced
    or cached."""
    return home / ".config" / "convivy" / "session-agent.env"


def _configured_raw(config: Path, key: str) -> str | None:
    """`key`'s raw value from `config`, or `None` when it is unset: an absent file, an absent
    key and a line this cannot parse all read the same. Surrounding quotes are stripped, for a
    hand-edited value — `builder_root.configured_raw`'s own parsing rule, read as data, never
    sourced or executed."""
    data = _bounded_read(config)
    if data is None:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        line_key, _, value = line.partition("=")
        if line_key.strip() != key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        return value
    return None


def session_key(name: str) -> str:
    """`crew_key.session_key`'s own charset reduction, duplicated for the reason the module
    docstring gives: every character outside `[A-Za-z0-9_-]` dropped, capped at 64 characters."""
    return _SESSION_KEY_RE.sub("", str(name or ""))[:_SESSION_KEY_MAX_LEN]


def slate_session_key(home: Path) -> str | None:
    """`HOST_HEALTH_SLATE` from `home`'s own `session-agent.env`, reduced through
    `session_key` — `None` when it is unset, so the caller can log naming the key rather than
    falling back to a board nobody reads."""
    raw = _configured_raw(session_agent_env_path(home), HOST_HEALTH_SLATE_KEY)
    if raw is None:
        return None
    return session_key(raw)


# -- importing agent-platform's own slate module, from this account's own checkout ---------------

def _agent_platform_lib_candidates(home: Path) -> list[Path]:
    """Where this account's own `agent-platform` checkout keeps its importable library, by the
    same `{deploy}` convention `jobs/run-register-api.toml` and `jobs/session-follow-watchdog.toml`
    already resolve against this account's own home. `BUILDER_DEPLOY_ROOT` overrides it the same
    way `library_export_inputs`'s own `default_library_deploy` reads it for the Library's own
    deploy area, for a test or a non-default install."""
    from_env = os.environ.get("BUILDER_DEPLOY_ROOT")
    deploy = Path(from_env).expanduser() if from_env else home / ".local" / "deploy"
    return [deploy / "agent-platform" / "lib" / "agent-platform"]


def _import_slate(home: Path):
    """The `slate` module, or `None` when it cannot be found. Tries a plain `import slate`
    first — satisfied at once by whatever a test already put in `sys.modules`, with no real
    agent-platform checkout needed — and only then searches `_agent_platform_lib_candidates`."""
    try:
        import slate
        return slate
    except ImportError:
        pass
    for candidate in _agent_platform_lib_candidates(home):
        if not candidate.is_dir():
            continue
        if str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
        try:
            import slate
            return slate
        except ImportError:
            continue
    return None


# -- reading one account's own report, dropped to that account, never opened as root -------------

# Bounds on what this reads from an account's own report: a real one for every set of one
# account is a few kilobytes, and an id, a result or a timestamp is short — the same ceiling
# `requests.py`'s own `_read_status_fields` applies to this exact file, for the same reason.
REPORT_MAX_BYTES = 1024 * 1024
_FIELD_MAX_CHARS = 200


def _bounded_read(path: Path) -> bytes | None:
    """`path`'s bytes, or `None` when it is not a regular file of at most `REPORT_MAX_BYTES`.
    Never blocks on a FIFO and never follows a symlink — the same safety `requests.py`'s own
    `_read_status_fields` applies to an account's report. Both files this module reads as an
    account, its report and its `session-agent.env`, are that account's own to rewrite, and
    root waits on the child that reads them."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > REPORT_MAX_BYTES:
            return None
        return os.read(fd, REPORT_MAX_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)


def _bounded_json_read(path: Path) -> object | None:
    """The JSON value at `path`, or `None` when it cannot be read as one, read through
    `_bounded_read`."""
    data = _bounded_read(path)
    if data is None:
        return None
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _str_field(value: object) -> str | None:
    return value if isinstance(value, str) and len(value) <= _FIELD_MAX_CHARS else None


def read_set_reports(status_path: Path) -> dict[str, dict]:
    """`{set_id: {"result": str | None, "last_success_at": str | None}}` for every set named
    in the report at `status_path` — never the whole object, so nothing else a compromised or
    buggy account wrote into its own report can reach this module's own decisions, the same
    narrowing rule `requests.py`'s own `_read_status_fields` applies to this exact file. `{}`
    for a report that is missing, unreadable, or not the contract's own shape."""
    raw = _bounded_json_read(status_path)
    out: dict[str, dict] = {}
    if not isinstance(raw, dict) or not isinstance(raw.get("sets"), list):
        return out
    for entry in raw["sets"]:
        if not isinstance(entry, dict):
            continue
        set_id = _str_field(entry.get("id"))
        if set_id is None:
            continue
        out[set_id] = {"result": _str_field(entry.get("result")),
                       "last_success_at": _str_field(entry.get("last_success_at"))}
    return out


# -- the pure decision: host_health_evaluate.decide's own shape, for builder-backup's own two
# conditions per set ------------------------------------------------------------------------------

AGE_LIMIT_HOURS = engine_mod.DEFAULT_AGE_LIMIT_HOURS

OVER_LIMIT_FIX = ("Raise the bucket's limit (`builder-backup set bucket <id> --limit-bytes N`) "
                 "or free space in it; the next run resolves this once it succeeds.")
AGE_FIX = "Check that this set's off-site job is running; the next successful run resolves this."


def over_limit_condition(set_id: str) -> str:
    return f"backup-over-limit:{set_id}"


def age_condition(set_id: str) -> str:
    return f"backup-age:{set_id}"


def _parse(stamp) -> datetime | None:
    """`stamp` as a UTC time, or None when it is not one. Each account writes its own report,
    and on two and three accounts root reads every account's in one pass, so one account's
    unreadable `last_success_at` must not stop the pass for the others: it reads as no
    successful run, which raises the age card rather than hiding it."""
    try:
        return datetime.strptime(stamp, engine_mod.TIME_FORMAT).replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def follow_shipwright_main_enabled(prefix: Path,
                                   single_account_home: Path | None = None) -> bool:
    """Whether this install turns on following shipwright's `main`: only the JSON value `true`
    does, and a missing or unreadable record leaves it off. A single-account install passes
    the operator's own home, whose `{home}/.config/convivy/install.json` is the file
    `install-jobs --single-account` reads; two and three accounts leave it unset and read
    `<prefix>/install.json`."""
    record = (Path(prefix) / "install.json" if single_account_home is None
              else settings_mod.single_account_install_json(single_account_home))
    data = _bounded_json_read(record)
    return isinstance(data, dict) and data.get("follow_shipwright_main") is True


def read_follow_heartbeat(path: Path) -> datetime | None:
    """When the follow-shipwright-main job last completed a check, from its own heartbeat file, or
    `None` when the file is missing, unreadable or names no valid timestamp. Read through the same
    bounded, no-symlink reader as an account's report, because the job account owns it."""
    data = _bounded_json_read(path)
    if not isinstance(data, dict):
        return None
    stamp = data.get("checked_at")
    if not isinstance(stamp, str) or len(stamp) > 64:
        return None
    try:
        return datetime.strptime(stamp, engine_mod.TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def follow_heartbeat_stale(checked_at: datetime | None, now: datetime, *,
                           age_limit_hours: int = FOLLOW_HEARTBEAT_AGE_LIMIT_HOURS) -> bool:
    """Whether a heartbeat is missing, or was last written more than `age_limit_hours` before
    `now`. A missing heartbeat counts as stale: the job was installed with the opt-in, so no
    heartbeat means it has never completed a check."""
    if checked_at is None:
        return True
    return now - checked_at > timedelta(hours=age_limit_hours)


def follow_heartbeat_fields(account: str, checked_at: datetime | None, now: datetime, *,
                            age_limit_hours: int = FOLLOW_HEARTBEAT_AGE_LIMIT_HOURS) -> dict:
    if checked_at is None:
        value, error = None, "no heartbeat recorded"
    else:
        value, error = round((now - checked_at).total_seconds() / 3600, 1), None
    return {
        "host": account, "measurement": "follow_shipwright_main.heartbeat_age_hours",
        "subject": "follow-shipwright-main", "value": value, "unit": "hours",
        "limit": age_limit_hours, "comparator": ">", "error": error, "contributors": [],
        "fix": FOLLOW_HEARTBEAT_FIX,
    }


def _over_limit_fields(account: str, set_id: str, bucket_cfg: dict) -> dict:
    return {
        "host": account, "measurement": "backup.over_limit", "subject": set_id,
        "value": None, "unit": "bytes", "limit": bucket_cfg.get("limit_bytes"),
        "comparator": ">=", "error": None, "contributors": [], "fix": OVER_LIMIT_FIX,
    }


def _age_fields(account: str, set_id: str, last_success_at: str | None, age_limit_hours: int,
                now: datetime) -> dict:
    last = _parse(last_success_at) if last_success_at is not None else None
    if last_success_at is None:
        value, error = None, "no successful run yet"
    elif last is None:
        value, error = None, "the last report's success time could not be read"
    else:
        value = round((now - last).total_seconds() / 3600, 1)
        error = None
    return {
        "host": account, "measurement": "backup.last_success_age_hours", "subject": set_id,
        "value": value, "unit": "hours", "limit": age_limit_hours, "comparator": ">",
        "error": error, "contributors": [], "fix": AGE_FIX,
    }


def decide(account: str, owned_ids: list[str], settings: dict, report_fields: dict[str, dict],
          open_conditions: set[str], now: datetime, *,
          age_limit_hours: int = AGE_LIMIT_HOURS) -> tuple[list[dict], list[tuple[str, str]]]:
    """From `account`'s own settings entries for the sets it owns (`owned_ids`), its own last
    report's fields for each (`report_fields`, from `read_set_reports`) and the conditions
    already open on the board, the conditions to open (or refresh) and to resolve this pass —
    `host_health_evaluate.decide`'s own shape, for builder-backup's own two conditions.

    A set with no settings entry at all, or one that is off or has no bucket, is never
    configured: nothing opens for it, and anything of its own already open resolves. Every
    other owned set reads over its bucket's limit from its own report's `result` alone, and
    over its age limit from `now` against its own report's `last_success_at` — never the
    report's own `over_age`, which is fixed to the run that wrote it (see the module
    docstring).
    """
    opens: list[dict] = []
    resolves: list[tuple[str, str]] = []
    for set_id in owned_ids:
        entry = settings.get("sets", {}).get(set_id)
        over_cond, age_cond = over_limit_condition(set_id), age_condition(set_id)
        bucket_id = entry.get("bucket") if entry else None
        configured = bool(entry and entry.get("enabled")) and bucket_id is not None
        if not configured:
            if over_cond in open_conditions:
                resolves.append((over_cond, "the set is off or has no bucket"))
            if age_cond in open_conditions:
                resolves.append((age_cond, "the set is off or has no bucket"))
            continue

        fields = report_fields.get(set_id) or {}
        if fields.get("result") == "over_limit":
            bucket_cfg = settings.get("buckets", {}).get(bucket_id) or {}
            opens.append({"condition": over_cond,
                          "fields": _over_limit_fields(account, set_id, bucket_cfg)})
        elif over_cond in open_conditions:
            resolves.append((over_cond, "a run uploaded under the limit"))

        last_success_at = fields.get("last_success_at")
        last = _parse(last_success_at) if last_success_at is not None else None
        over_age = last is None or now - last > timedelta(hours=age_limit_hours)
        if over_age:
            opens.append({"condition": age_cond,
                          "fields": _age_fields(account, set_id, last_success_at,
                                                age_limit_hours, now)})
        elif age_cond in open_conditions:
            resolves.append((age_cond, "a run succeeded within the age limit"))
    return opens, resolves


# -- the driver: one watch pass --------------------------------------------------------------------

def board_account(entities: list[str], system: str | None, current_account: str) -> str:
    """The account whose Slate board every alert card opens on this pass, whatever set raised
    it: the operator on a single account, who already is the one account there is, or the
    first entity's own `agents` account on a root-administered install (see the module
    docstring's "WHICH BOARD, AND WHY ONE")."""
    if system is None:
        return current_account
    return settings_mod.account_pairs(entities)[0][0]


def _owned_ids_by_account(entities: list[str], system: str | None, current_account: str,
                          settings: dict) -> dict[str, list[str]]:
    """Every set id this install has, grouped by the account that owns its data: every set
    under `current_account` on a single account, which owns them all, or each set under
    `settings_mod.set_owning_account`'s own answer on a root-administered install. The accepted
    `project-db` sets recorded in `settings` are included, each owned through its cluster, as
    `engine.run` owns them."""
    ids = settings_mod.all_set_ids(entities) + [
        set_id for set_id in settings.get("sets", {})
        if settings_mod.parse_project_db_set_id(set_id) is not None]
    if system is None:
        return {current_account: ids}
    grouped: dict[str, list[str]] = {}
    for set_id in ids:
        account = settings_mod.set_owning_account(settings, set_id, entities, system=system)
        grouped.setdefault(account, []).append(set_id)
    return grouped


def _resolve_key(home: Path) -> str | None:
    """Runs dropped to the board account: the board's own key, or `None` when
    `HOST_HEALTH_SLATE` is unset — checked before any report is read, so an install that never
    sets it pays for exactly one fork and nothing else."""
    return slate_session_key(home)


def _apply_board(home: Path, key: str, settings: dict, reports: dict[str, dict],
                 owned: dict[str, list[str]], now: datetime, *,
                 follow_heartbeat_path: Path | None = None,
                 heartbeat_account: str | None = None) -> dict:
    """Runs dropped to the board account: decide every owning account's own conditions against
    the board's own currently-open ones, and open or resolve each. Returns a small JSON-able
    summary, never a card object — `run_as_account`'s own pipe is for a result, not for
    carrying a mutable board back out. When `follow_heartbeat_path` is given, the
    follow-shipwright-main heartbeat is checked in the same pass and against the same board."""
    slate = _import_slate(home)
    if slate is None:
        return {"skipped": "agent-platform's own slate module could not be found"}
    open_conditions = {c["condition"] for c in slate.open_alerts(key)}
    opened = resolved = 0
    for account, owned_ids in owned.items():
        opens, resolves = decide(account, owned_ids, settings, reports.get(account, {}),
                                 open_conditions, now)
        for action in opens:
            slate.open_alert(key, action["condition"], action["fields"], source=SOURCE)
            opened += 1
        for condition, outcome in resolves:
            slate.resolve_alert(key, condition, outcome)
            resolved += 1
    if follow_heartbeat_path is not None:
        checked_at = read_follow_heartbeat(follow_heartbeat_path)
        if follow_heartbeat_stale(checked_at, now):
            slate.open_alert(key, FOLLOW_HEARTBEAT_CONDITION,
                             follow_heartbeat_fields(heartbeat_account or "", checked_at, now),
                             source=SOURCE)
            opened += 1
        elif FOLLOW_HEARTBEAT_CONDITION in open_conditions:
            slate.resolve_alert(key, FOLLOW_HEARTBEAT_CONDITION,
                                "the follow-shipwright-main job checked in within the last hour")
            resolved += 1
    return {"key": key, "opened": opened, "resolved": resolved}


def run_watch(*, entities: list[str], system: str | None, settings_dir: Path, prefix: Path,
             offsite_state: Path, current_account: str,
             clock: Callable[[], datetime] | None = None,
             log: Callable[[str], None] | None = None) -> int:
    """`watch`: what `jobs/backup-watch.toml` runs. On a single account, this first applies any
    pending off-site backup requests itself, moved here from `offsite_wake`'s own old place
    (see that function's own docstring) — there is no root to run `jobs/backup-control.toml`
    separately, and this account already is the one every action would apply to. It then opens
    or resolves one alert card per set over its bucket's limit or past its age limit. With no
    off-site settings at all, or none that have ever named a set, this does nothing and writes
    nothing — not even the board file. Always exits 0: a settings file this cannot read, or a
    board this cannot reach, is logged and treated as nothing to watch this pass, the same way
    `offsite_wake` treats either as a failed wake rather than a crash."""
    log = log or (lambda line: print(f"{PROG}: {line}"))
    clock = clock or (lambda: datetime.now(timezone.utc))

    if system is None:
        from . import project_db as pd
        from . import requests as requests_mod
        requests_mod.apply_requests(
            entities=entities, system=system, settings_dir=settings_dir,
            settings_file_mode=0o600, prefix=prefix, offsite_state=offsite_state,
            token_path=offsite_state / requests_mod.ORIENT_TOKEN_FILENAME,
            address=requests_mod.orient_address(system, prefix), current_account=current_account,
            registry_fetch=pd.make_registry_fetch(pd.registry_token_path(system, prefix, None)),
            project_db_status_path=settings_dir / "project-db-waiting.json")

    board = board_account(entities, system, current_account)
    try:
        board_uid, board_gid, board_home = settings_mod.account_ids(board)
    except settings_mod.SettingsError as exc:
        log(f"could not resolve the board account {board!r}; nothing to watch: {exc}")
        return 0
    settings_path = settings_dir / settings_mod.SETTINGS_FILENAME
    follow_enabled = follow_shipwright_main_enabled(
        prefix, single_account_home=Path(board_home) if system is None else None)
    settings = None
    if not settings_path.is_file():
        if not follow_enabled:
            log("no off-site settings configured; nothing to watch")
            return 0
    else:
        try:
            settings = settings_mod.load_settings(settings_path)
        except settings_mod.SettingsError as exc:
            log(f"could not read the off-site settings; nothing to watch: {exc}")
            settings = None
            if not follow_enabled:
                return 0
        if settings is not None and not settings.get("sets"):
            if not follow_enabled:
                log("no set has ever been configured; nothing to watch")
                return 0
    has_sets = bool(settings and settings.get("sets"))

    key = settings_mod.run_as_account(board_uid, board_gid,
                                      lambda: _resolve_key(Path(board_home)))
    if key is None:
        log(f"{HOST_HEALTH_SLATE_KEY} is unset; opening no card")
        return 0

    owned: dict[str, list[str]] = {}
    reports: dict[str, dict] = {}
    if has_sets:
        owned = _owned_ids_by_account(entities, system, current_account, settings)
        for account in owned:
            if account == current_account and system is None:
                reports[account] = read_set_reports(offsite_state / "status.json")
                continue
            uid, gid, home = settings_mod.account_ids(account)
            status_path = settings_mod.account_offsite_dir(Path(home)) / "status.json"
            reports[account] = settings_mod.run_as_account(
                uid, gid, lambda p=status_path: read_set_reports(p))

    now = clock()
    follow_heartbeat_path = (
        Path(board_home) / ".local" / "state" / FOLLOW_STATE_NAME / FOLLOW_HEARTBEAT_FILENAME
        if follow_enabled else None
    )
    summary = settings_mod.run_as_account(
        board_uid, board_gid,
        lambda: _apply_board(Path(board_home), key, settings or {"sets": {}}, reports, owned, now,
                             follow_heartbeat_path=follow_heartbeat_path,
                             heartbeat_account=board))
    if summary.get("skipped"):
        log(summary["skipped"])
        return 0
    log(f"board {summary['key']!r}: opened {summary['opened']}, resolved {summary['resolved']}")
    return 0
