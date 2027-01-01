"""`builder-backup apply-requests`: poll Orient for pending off-site backup requests, apply each
behind a second check of its own (the one `jobs/backup-control.toml` names "the second wall"),
hand a `run_now` to the set's own account, and report every result.

**ROOT DOES NOT TRUST ORIENT'S OWN GATE.** Orient already refuses a request it judges wrong, but
this module re-applies the same agent rule from the settings it holds, never from a report, so a
bug or a stale read in Orient's own check can never let an agent's request through here. See
`_refusal`, which is where every refusal in the status-and-requests contract's "second wall"
section is checked, each with its own one-line reason.

**A `run_now` IS NEVER APPLIED DIRECTLY.** The set's own account holds the bucket credential and
the encryption key; root holds neither. Root instead writes the request's id into a root-owned
file the account's own `offsite-wake` can read and cannot write (`_run_now_hand_off_path`), and
learns the outcome only once that account's own status file reports a finished run naming the
same request — read as that account, by dropping privileges, never by opening the file as root
(`_read_status_fields`). Every other action is applied directly, through `settings.py`'s own
writers, which already raise `SettingsError` on the one thing the second wall also independently
checks: the cross-account bucket-sharing refusal (`assign_bucket`).

**NOTHING IS RETRIED THAT THE CONTRACT SAYS NOT TO.** A 404 or 409 answer to a result report
means another token already owns that request or it no longer exists; this module logs it and
moves on, never reporting it again. Any other failure to report — a 5xx, a refused or dropped
connection — leaves the request exactly where it was: Orient still lists it pending, and the next
poll tries again. An unreachable Orient (the GET itself fails) is logged and this call returns,
so launchd or systemd never sees a failing exit and throttles the job for it.

**EACH POLL ALSO RECONCILES EVERY `project-db` SET AGAINST THE REGISTRY'S CURRENT STATE, AND
REPORTS WHAT IS STILL ONLY WAITING.** See `apply_requests`'s own `registry_fetch` parameter and
`payload/lib/builder_backup/project_db.py`.
"""

from __future__ import annotations

import copy
import http.client
import json
import os
import socket
import stat
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import project_db, settings as settings_mod

PROG = "builder-backup"

# Where Orient's own backup token (the one Bearer token this install reaches it with) is placed,
# mode 0600: under the operator's own off-site state on a single account, under the privileged
# prefix's root-owned `etc/` on two and three accounts — see the off-site status contract's own
# "Credentials" section and `bin/deliver-backup-token`, which places it there.
ORIENT_TOKEN_FILENAME = "builder-backup-orient-token"

# The root-owned, world-readable directory a `run_now` hand-off file lives under, on a
# root-administered install: `{prefix}/run-now/<account>.json`, never under the account's own
# home, where the account's own write access to the directory would let it replace the file root
# just wrote (see the module docstring, "A run_now IS NEVER APPLIED DIRECTLY").
RUN_NOW_DIRNAME = "run-now"
RUN_NOW_MODE = 0o644
RUN_NOW_DIR_MODE = 0o755

# On a single account there is no root/account split at all — the same process applies the
# request and runs the set — so the hand-off file is just a plain marker beside the rest of this
# account's own off-site state, read back by the very same `offsite-wake` invocation that just
# wrote it (see `jobs/offsite-backup.toml`'s own single-account ordering).
SINGLE_ACCOUNT_RUN_NOW_FILENAME = "run-now.json"

# Orient's listener, addressed exactly as `jobs/orient.toml` makes Orient listen: a Unix socket
# on two and three accounts (`ORIENT_LISTEN_SOCKET`), a loopback port on a single account.
ORIENT_SOCKET_PATH = ("run", "orient", "orient.sock")
ORIENT_LOOPBACK_URL = "http://127.0.0.1:8099"

TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"

# Bounds on what root accepts from an account's own status file (see `_read_status_fields`). A
# real report for every set of one account is a few kilobytes; ids and times are short.
STATUS_MAX_BYTES = 1024 * 1024
STATUS_FIELD_MAX_CHARS = 200


def _stamp(dt: datetime) -> str:
    return dt.strftime(TIME_FORMAT)


# -- addressing Orient, over a socket or a loopback port, with the same client code either way --

class UnixHTTPConnection(http.client.HTTPConnection):
    """An `http.client.HTTPConnection` whose transport is a Unix-domain socket rather than TCP —
    the one thing `http.client` does not offer on its own. The host name in a request line is
    cosmetic to Orient's own router, which reads the path alone; this uses `localhost`."""

    def __init__(self, path: str, timeout: float = 10):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._path)
        self.sock = sock


def orient_address(system: str | None, prefix: Path) -> tuple[str, str]:
    """`(kind, value)`: `("socket", <path>)` on a root-administered install, where Orient
    listens on a Unix socket at this exact path (`jobs/orient.toml`'s own `ORIENT_LISTEN_SOCKET`,
    never invented here); `("loopback", <url>)` on a single account, where Orient listens on
    127.0.0.1:8099 (`jobs/orient.toml`'s own comment naming that address for `--single-account`)."""
    if system is None:
        return ("loopback", ORIENT_LOOPBACK_URL)
    return ("socket", str(prefix.joinpath(*ORIENT_SOCKET_PATH)))


def _connection_factory(address: tuple[str, str]) -> Callable[[], http.client.HTTPConnection]:
    kind, value = address
    if kind == "socket":
        return lambda: UnixHTTPConnection(value, timeout=10)
    parsed = urllib.parse.urlsplit(value)
    host, port = parsed.hostname, parsed.port
    return lambda: http.client.HTTPConnection(host, port, timeout=10)


class OrientUnreachable(Exception):
    """Orient could not be reached, or did not answer the pending-requests poll sensibly."""


def _get_pending(connect: Callable[[], http.client.HTTPConnection], token: str) -> list[dict]:
    try:
        conn = connect()
        try:
            conn.request("GET", "/api/backups/requests?state=pending",
                        headers={"Authorization": f"Bearer {token}"})
            response = conn.getresponse()
            body = response.read()
        finally:
            conn.close()
    except (OSError, http.client.HTTPException) as exc:
        raise OrientUnreachable(str(exc)) from exc
    if response.status != 200:
        raise OrientUnreachable(f"Orient answered {response.status} to the pending-requests poll")
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise OrientUnreachable(f"Orient's pending-requests answer could not be parsed: {exc}") from exc
    requests_list = parsed.get("requests") if isinstance(parsed, dict) else None
    if not isinstance(requests_list, list):
        raise OrientUnreachable("Orient's pending-requests answer named no requests list")
    return requests_list


# Outcomes of reporting one request's own result, per the contract's own rules: a 404 or 409 is
# never retried; anything else that is not success leaves the request for the next poll.
REPORTED = "reported"
NOT_OURS = "not_ours"
ALREADY_REPORTED = "already_reported"
RETRY_LATER = "retry_later"


def _post_result(connect: Callable[[], http.client.HTTPConnection], token: str, request_id: str,
                 body: dict) -> str:
    try:
        conn = connect()
        try:
            data = json.dumps(body).encode("utf-8")
            conn.request("POST", f"/api/backups/requests/{request_id}/result", body=data,
                        headers={"Authorization": f"Bearer {token}",
                                "Content-Type": "application/json"})
            response = conn.getresponse()
            response.read()
        finally:
            conn.close()
    except (OSError, http.client.HTTPException):
        return RETRY_LATER
    if response.status == 404:
        return NOT_OURS
    if response.status == 409:
        return ALREADY_REPORTED
    if 200 <= response.status < 300:
        return REPORTED
    return RETRY_LATER


# -- the second wall: every refusal the contract names, independent of Orient's own gate --------

# Which action excludes which set kind — the opposite of a whitelist, since every action applies
# to every kind except these two: retention never applies to agent-runs (which never expires),
# and include-patterns only ever applies to agent-runs (the one kind with files to filter).
_RETENTION_EXCLUDED_KIND = "agent-runs"
_INCLUDE_PATTERNS_ONLY_KIND = "agent-runs"

ACTIONS = ("run_now", "set_enabled", "set_limit", "set_bucket", "set_retention", "set_price",
          "set_include_patterns")

# An agent's own request may only be one of these three — a person's may be any action in
# ACTIONS. `set_enabled` and `set_limit` are checked further in `_check_agent_request`.
_AGENT_ALLOWED_ACTIONS = ("run_now", "set_enabled", "set_limit")


def _kind_of(set_id: str) -> str:
    return set_id.split(":", 1)[0]


def _entity_of(set_id: str) -> str | None:
    kind, _, entity = set_id.partition(":")
    return entity or None


def _entity_of_set(data: dict, set_id: str) -> str | None:
    """The entity a set belongs to, for the agent-reach checks below: a `project-db` set's own
    entity is whatever `project-db accept` recorded in settings — never derivable from the id
    itself, which names a project and a database, not an entity (the plan's own rule: "the
    set's entity is the one recorded in settings by project-db accept, never the set id, a
    report or the request"). Every other kind's entity is the one its own id names."""
    if _kind_of(set_id) == settings_mod.PROJECT_DB_KIND:
        return data["sets"].get(set_id, {}).get("entity")
    return _entity_of(set_id)


def _check_bucket_descriptor(bucket) -> str | None:
    if not isinstance(bucket, dict) or set(bucket) != {"provider", "name", "region", "endpoint"}:
        return "a bucket descriptor needs exactly provider, name, region and endpoint"
    if bucket.get("provider") != "aws":
        return "a bucket descriptor's provider must be \"aws\""
    if not isinstance(bucket.get("name"), str) or not bucket["name"]:
        return "a bucket descriptor needs a non-empty name"
    if not isinstance(bucket.get("region"), str) or not bucket["region"]:
        return "a bucket descriptor needs a non-empty region"
    if bucket.get("endpoint") is not None and not isinstance(bucket["endpoint"], str):
        return "a bucket descriptor's endpoint must be a string or null"
    return None


def _check_args_shape(action: str, args: dict) -> str | None:
    if action == "run_now":
        return None
    if action == "set_enabled":
        if set(args) != {"enabled"} or not isinstance(args["enabled"], bool):
            return "set_enabled needs exactly one boolean argument, enabled"
        return None
    if action == "set_bucket":
        if set(args) != {"bucket"}:
            return "set_bucket needs exactly one argument, bucket"
        return _check_bucket_descriptor(args["bucket"])
    if action == "set_limit":
        if set(args) != {"limit_bytes", "bucket"}:
            return "set_limit needs exactly limit_bytes and bucket"
        limit_bytes = args["limit_bytes"]
        if limit_bytes is not None and (isinstance(limit_bytes, bool) or not isinstance(limit_bytes, int)):
            return "limit_bytes must be an integer or null"
        return _check_bucket_descriptor(args["bucket"])
    if action == "set_retention":
        if (set(args) != {"daily_days", "monthly_months"}
                or isinstance(args["daily_days"], bool) or not isinstance(args["daily_days"], int)
                or isinstance(args["monthly_months"], bool) or not isinstance(args["monthly_months"], int)):
            return "set_retention needs integer daily_days and monthly_months"
        return None
    if action == "set_price":
        per_gb_month = args.get("per_gb_month")
        if (set(args) != {"per_gb_month", "currency"}
                or isinstance(per_gb_month, bool) or not isinstance(per_gb_month, (int, float))
                or not isinstance(args.get("currency"), str)):
            return "set_price needs a numeric per_gb_month and a currency"
        return None
    if action == "set_include_patterns":
        patterns = args.get("patterns")
        if (set(args) != {"patterns"} or not isinstance(patterns, list)
                or not all(isinstance(p, str) for p in patterns)):
            return "set_include_patterns needs a list of string patterns"
        return None
    return "arguments of the wrong shape"


def _find_bucket_id(data: dict, descriptor: dict) -> str | None:
    for bucket_id, cfg in data["buckets"].items():
        if (cfg.get("name") == descriptor.get("name") and cfg.get("region") == descriptor.get("region")
                and cfg.get("endpoint") == descriptor.get("endpoint")):
            return bucket_id
    return None


def _owning_account(entities: list[str], system: str | None, set_id: str, data: dict, *,
                    current_account: str) -> str:
    if system is None:
        return current_account
    if _kind_of(set_id) == settings_mod.PROJECT_DB_KIND:
        return settings_mod.project_db_owning_account(data, set_id)
    return settings_mod.owning_account(set_id, entities, system=system)


def _account_holds_credential(entities: list[str], system: str | None, offsite_state: Path,
                              set_id: str, bucket_id: str, data: dict, *,
                              current_account: str) -> bool:
    if system is None:
        credential_dir = settings_mod.credential_dir_under(offsite_state)
    else:
        account = _owning_account(entities, system, set_id, data, current_account=current_account)
        _uid, _gid, home = settings_mod.account_ids(account)
        credential_dir = settings_mod.credential_dir_under(settings_mod.account_offsite_dir(Path(home)))
    return bucket_id in settings_mod.list_credentials(credential_dir)


def _check_agent_limit(data: dict, set_id: str, entity: str, args: dict) -> str | None:
    limit_bytes = args["limit_bytes"]
    if limit_bytes is None:
        return "an agent's set_limit must name an integer limit, never null"
    bucket_id = data["sets"].get(set_id, {}).get("bucket")
    if bucket_id is None:
        return "the set has no bucket for an agent to limit"
    current = data["buckets"].get(bucket_id, {}).get("limit_bytes")
    if current is None:
        return "the bucket's own limit is not set; an agent cannot lower nothing"
    if not limit_bytes < current:
        return "an agent's set_limit must be strictly lower than the bucket's current limit"
    for other_set in settings_mod.bucket_users(data, bucket_id):
        if (_kind_of(other_set) in ("library", "archives", "orient", "gateway-spend")
                or _entity_of_set(data, other_set) != entity):
            return "an agent's set_limit must share its bucket with no other entity"
    return None


def _check_agent_request(data: dict, set_id: str, action: str, args: dict,
                         entity: str | None) -> str | None:
    # A project-db set's own entity is recorded in settings, and the set must actually be
    # recorded there at all for an agent to act on it (the plan's own rule); every other kind's
    # entity is the one its own id names, and it is never missing from `data["sets"]` the way a
    # not-yet-accepted project-db set id can be — that case is already refused by `_refusal`'s
    # own "no such set" check before this is ever called, so it is not re-checked here.
    if (_kind_of(set_id) in ("library", "archives", "orient", "gateway-spend")
            or _entity_of_set(data, set_id) != entity):
        return "an agent may only act on its own entity's own sets"
    if action not in _AGENT_ALLOWED_ACTIONS:
        return "an agent may only run_now, enable a set, or lower a limit it shares with no other entity"
    if action == "set_enabled" and not args["enabled"]:
        return "an agent may only enable a set, never disable one"
    if action == "set_limit":
        return _check_agent_limit(data, set_id, entity, args)
    return None


def _refusal(data: dict, entities: list[str], system: str | None, offsite_state: Path,
            request: dict, *, current_account: str) -> str | None:
    """One line naming why `request` is refused, or `None` when every check in the off-site
    status contract's own "second wall" passes."""
    set_id = request.get("set")
    action = request.get("action")
    args = request.get("args") if isinstance(request.get("args"), dict) else {}
    requested_by = request.get("requested_by") if isinstance(request.get("requested_by"), dict) else {}

    # A `project-db` set is never one of `entities`' own fixed ids (`all_set_ids`): it is known
    # only once `project-db accept` has recorded it in settings — the plan's own rule, for a
    # person's request as much as an agent's, since there is nothing yet to act on otherwise.
    is_project_db = settings_mod.parse_project_db_set_id(set_id) is not None
    if set_id not in settings_mod.all_set_ids(entities) and not (is_project_db and set_id in data["sets"]):
        return f"no such set {set_id!r}"
    if action not in ACTIONS:
        return f"no such action {action!r}"
    kind = _kind_of(set_id)
    if action == "set_retention" and kind == _RETENTION_EXCLUDED_KIND:
        return "set_retention cannot be applied to an agent-runs set, which never expires"
    if action == "set_include_patterns" and kind != _INCLUDE_PATTERNS_ONLY_KIND:
        return "set_include_patterns can only be applied to an agent-runs set"

    shape_error = _check_args_shape(action, args)
    if shape_error is not None:
        return shape_error
    if action == "set_price" and args["currency"] != "USD":
        return 'price currency must be "USD"'

    # The contract names exactly two kinds. Only "person" carries a person's full reach; anything
    # else, a missing or malformed requested_by included, is refused rather than trusted.
    requester_kind = requested_by.get("kind")
    if requester_kind not in ("person", "agent"):
        return "requested_by names neither a person nor an agent"
    if requester_kind == "agent":
        agent_reason = _check_agent_request(data, set_id, action, args, requested_by.get("entity"))
        if agent_reason is not None:
            return agent_reason

    if action in ("set_bucket", "set_limit"):
        bucket_id = _find_bucket_id(data, args["bucket"])
        if bucket_id is None:
            return f"no bucket matches {args['bucket'].get('name')!r}; the set's own account holds no credential for it"
        if not _account_holds_credential(entities, system, offsite_state, set_id, bucket_id, data,
                                         current_account=current_account):
            return f"the set's own account holds no credential for bucket {args['bucket'].get('name')!r}"
        if action == "set_limit" and data["sets"].get(set_id, {}).get("bucket") != bucket_id:
            return "the set does not write to that bucket right now"
    return None


def _apply_action(data: dict, entities: list[str], system: str | None, set_id: str, action: str,
                  args: dict) -> str | None:
    """Apply `action` to `data` in memory, returning the fixed reason `set_retention` always
    carries, or `None` for every action that carries none. Never called for `run_now`, which is
    never applied directly — see the module docstring."""
    if action == "set_enabled":
        settings_mod.enable_set(data, set_id, args["enabled"])
        return None
    if action == "set_bucket":
        bucket_id = _find_bucket_id(data, args["bucket"])
        settings_mod.assign_bucket(data, set_id, bucket_id, entities, system=system)
        return None
    if action == "set_limit":
        bucket_id = _find_bucket_id(data, args["bucket"])
        settings_mod.record_bucket_limit(data, bucket_id, args["limit_bytes"])
        return None
    if action == "set_retention":
        settings_mod.record_retention(data, set_id, daily_days=args["daily_days"],
                                      monthly_months=args["monthly_months"])
        return "recorded; run builder-backup retention to apply it"
    if action == "set_price":
        settings_mod.record_price(data, set_id, per_gb_month=args["per_gb_month"], currency=args["currency"])
        return None
    settings_mod.record_include_patterns(data, set_id, args["patterns"])
    return None


# -- the run_now hand-off: a root-owned file the account can read and cannot write ---------------

def run_now_hand_off_path(system: str | None, prefix: Path, offsite_state: Path, account: str) -> Path:
    """Where root (on a root-administered install) or this same process (on a single account)
    leaves a `run_now` for `account` to find: see the module docstring. The directory is never
    under the account's own home, so the account's own write access to it can never replace what
    root just wrote."""
    if system is None:
        return offsite_state / SINGLE_ACCOUNT_RUN_NOW_FILENAME
    return prefix / RUN_NOW_DIRNAME / f"{account}.json"


def _write_hand_off(path: Path, request_id: str) -> None:
    settings_mod.ensure_dir(path.parent, RUN_NOW_DIR_MODE)
    settings_mod.write_private(path, (request_id + "\n").encode("utf-8"), RUN_NOW_MODE)


def read_hand_off(path: Path) -> str | None:
    """The request id a hand-off file names, or `None` when there is none — read by the
    account's own `offsite-wake`, which never writes this file itself."""
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _account_status_path(system: str | None, offsite_state: Path, account: str) -> tuple[Path, int | None, int | None]:
    """`(status_path, uid, gid)` for `account`'s own report: `uid`/`gid` are `None` on a single
    account, where this process already is that account, so no privilege drop is needed to read
    it (`_read_status_fields`)."""
    if system is None:
        return offsite_state / "status.json", None, None
    uid, gid, home = settings_mod.account_ids(account)
    return settings_mod.account_offsite_dir(Path(home)) / "status.json", uid, gid


def _read_status_fields(engine_mod, status_path: Path, uid: int | None, gid: int | None) -> dict | None:
    """The four fields of the account's own report this module ever reads — never the whole
    object, so nothing else a compromised or buggy account wrote into its own report can reach
    this process's own decisions (the contract's own words: "accept only the contract's
    fields"). `None` for anything short of exactly these four, present and of the right type.

    `engine_mod` is accepted for the same call shape `_handle_run_now` already passes; the read
    below never calls `engine_mod.read_status`, which would reopen `status_path` by name a
    second time and so lose the one open-then-check below guards against.
    """
    # The account writes this file, and root reads it every poll while a run_now is pending. So
    # the open, the size check and the field selection all run inside the child that has dropped
    # to the account: whatever memory a huge or hostile file costs is the account's own, and only
    # three short strings ever cross the pipe back to root. The open is non-blocking and refuses
    # a symlink, and the regular-file check is against the open descriptor's own fstat, never a
    # second lookup of the path by name: an account that replaces status.json with a FIFO stats
    # at size 0 and would otherwise block this read, and root's own waitpid, forever.
    def read():
        try:
            fd = os.open(status_path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except OSError:
            return None
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size > STATUS_MAX_BYTES:
                return None
            data = os.read(fd, STATUS_MAX_BYTES + 1)
        except OSError:
            return None
        finally:
            os.close(fd)
        try:
            raw = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return None
        if not isinstance(raw, dict):
            return None
        request_id, run_id, finished_at, trigger = (raw.get("request_id"), raw.get("run_id"),
                                                    raw.get("finished_at"), raw.get("trigger"))
        if not (trigger == "request"
                and all(isinstance(v, str) and len(v) <= STATUS_FIELD_MAX_CHARS
                        for v in (request_id, run_id, finished_at))):
            return None
        return {"request_id": request_id, "run_id": run_id, "finished_at": finished_at}
    return read() if uid is None else settings_mod.run_as_account(uid, gid, read)


def _handle_run_now(engine_mod, entities: list[str], system: str | None, prefix: Path,
                    offsite_state: Path, set_id: str, request: dict, data: dict, *,
                    current_account: str) -> dict | None:
    """`None` when the account has not yet reported a finished run for this request (nothing to
    report to Orient this poll — the hand-off file is written or refreshed instead), or the
    result body to report once it has."""
    account = _owning_account(entities, system, set_id, data, current_account=current_account)
    status_path, uid, gid = _account_status_path(system, offsite_state, account)
    fields = _read_status_fields(engine_mod, status_path, uid, gid)
    if fields is not None and fields["request_id"] == request["id"]:
        hand_off = run_now_hand_off_path(system, prefix, offsite_state, account)
        # Only while it still names this request: an earlier request in this same poll may have
        # rewritten it for another run_now of the same account, which still has to run.
        if read_hand_off(hand_off) == request["id"]:
            try:
                hand_off.unlink()
            except OSError:
                pass
        return {"state": "done", "reason": None, "run_id": fields["run_id"],
               "finished_at": fields["finished_at"]}
    _write_hand_off(run_now_hand_off_path(system, prefix, offsite_state, account), request["id"])
    return None


# -- the poll: one pass over every request Orient currently lists pending -----------------------

def apply_requests(*, entities: list[str], system: str | None, settings_dir: Path,
                   settings_file_mode: int, prefix: Path, offsite_state: Path, token_path: Path,
                   address: tuple[str, str], current_account: str,
                   registry_fetch: Callable[[], list[dict]] | None = None,
                   project_db_status_path: Path | None = None,
                   clock: Callable[[], datetime] | None = None) -> None:
    """One poll. With no backup token present, or no off-site configuration at all (no
    `settings.json` — the operator has never run `set bucket` or `set on`), this makes no
    request and does nothing else. An unreachable Orient is logged to stderr and this returns;
    every other outcome is handled request by request, per the module docstring.

    When `registry_fetch` is given (a zero-argument callable returning the registry's current
    project rows, or raising `project_db.RegistryUnreachable`), this also reconciles every
    `project-db` set already recorded in settings against it (`project_db.reconcile` — turning
    a set off, or blocking/unblocking it on an entity change) and, when `project_db_status_path`
    is given too, writes the current waiting list there (`project_db.waiting_declarations`).
    `registry_fetch` is `None` on a root-administered two-account install, which has nowhere to
    read the registry's own credential from (`project_db.registry_token_path`'s own docstring);
    this then skips project-db reconciliation entirely, exactly as it already skips everything
    below when there is no backup token."""
    from . import engine as engine_mod  # local: avoids a needless import on every command this file's loaded for.

    clock = clock or (lambda: datetime.now(timezone.utc))
    settings_path = settings_dir / settings_mod.SETTINGS_FILENAME
    if not settings_path.is_file() or not token_path.is_file():
        return
    token = token_path.read_text(encoding="utf-8").strip()
    if not token:
        return

    connect = _connection_factory(address)
    try:
        pending = _get_pending(connect, token)
    except OrientUnreachable as exc:
        print(f"{PROG}: Orient could not be reached for pending backup requests: {exc}", file=sys.stderr)
        return

    data = settings_mod.load_settings(settings_path)

    if registry_fetch is not None:
        try:
            registry_rows = registry_fetch()
        except project_db.RegistryUnreachable as exc:
            print(f"{PROG}: the project registry could not be read; project-db declarations "
                 f"were not reconciled this poll: {exc}", file=sys.stderr)
        else:
            changed = project_db.reconcile(data, registry_rows)
            if changed:
                settings_mod.save_settings(settings_path, data, settings_file_mode)
            if project_db_status_path is not None:
                waiting = project_db.waiting_declarations(registry_rows, data)
                settings_mod.write_private(
                    project_db_status_path,
                    (json.dumps({"waiting": waiting}, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                    settings_file_mode)

    for request in pending:
        request_id = request.get("id")
        set_id = request.get("set")
        action = request.get("action")
        reason = _refusal(data, entities, system, offsite_state, request, current_account=current_account)
        if reason is not None:
            body = {"state": "refused", "reason": reason, "run_id": None, "finished_at": _stamp(clock())}
        elif action == "run_now":
            body = _handle_run_now(engine_mod, entities, system, prefix, offsite_state, set_id,
                                   request, data, current_account=current_account)
            if body is None:
                continue
        else:
            args = request.get("args") if isinstance(request.get("args"), dict) else {}
            # The settings writers refuse some values the second wall's shape check lets through
            # (a limit of zero or less, a negative price, a bucket another account's set already
            # uses). Apply to a copy, so a refusal leaves nothing half-written, and report it as
            # refused rather than letting it end the poll before the requests after it.
            candidate = copy.deepcopy(data)
            try:
                fixed_reason = _apply_action(candidate, entities, system, set_id, action, args)
            except settings_mod.SettingsError as exc:
                reason_line = (str(exc).splitlines() or ["refused by the settings"])[0]
                body = {"state": "refused", "reason": reason_line, "run_id": None,
                        "finished_at": _stamp(clock())}
            else:
                # Saved before Orient is told it is done, so a done result always names a change
                # that is on disk.
                settings_mod.save_settings(settings_path, candidate, settings_file_mode)
                data = candidate
                body = {"state": "done", "reason": fixed_reason, "run_id": None,
                        "finished_at": _stamp(clock())}

        outcome = _post_result(connect, token, request_id, body)
        if outcome in (NOT_OURS, ALREADY_REPORTED):
            print(f"{PROG}: request {request_id!r} reported {outcome}; not retried", file=sys.stderr)
        elif outcome == RETRY_LATER:
            print(f"{PROG}: could not report the result of request {request_id!r}; "
                 f"left for the next poll", file=sys.stderr)
