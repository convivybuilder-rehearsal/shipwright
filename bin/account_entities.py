#!/usr/bin/env python3
"""Which entities an install's record names, and the account pairs each gets.

Read in one place and reused by `provision-accounts`, `install-privileged`,
`uninstall-builder` and `stand-up-backend`, so they cannot disagree about
where the entities list comes from, what makes a name valid, or what an
entity's accounts are called.

`read_entities` applies the exact rule `payload/skills/new-crew/SKILL.md`
documents under "Register the crew in the projects registry": a missing file
or a missing `entities` key means a single entity named `default`; anything
else that is not a non-empty list of distinct lower-case names is refused,
naming the file.
"""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

DEFAULT_INSTALL_JSON = "/opt/builder/install.json"
ENTITY_NAME = re.compile(r"[a-z][a-z0-9-]*")
# A macOS account short name: lowercase letters, digits, underscore and
# hyphen, starting with a lowercase letter or underscore, at most 31
# characters. Used for the steward's own account, which `render_sudoers`
# substitutes into the sudoers template by plain string replacement and so
# must never hold whitespace, a comma, a newline or sudoers syntax.
ACCOUNT_NAME = re.compile(r"[a-z_][a-z0-9_-]{0,30}")
# The characters `render_sudoers` accepts in any account name it substitutes:
# ACCOUNT_NAME's character set with no length cap. An agents name is derived
# from an entity name, which ENTITY_NAME does not cap, so a cap here would
# refuse an install that already exists, including partway through an
# uninstall that has already removed other parts of it.
SUDOERS_ACCOUNT = re.compile(r"[a-z_][a-z0-9_-]*")
# install.json's key naming the operator account whose own off-site backup job
# is on. Written by `stand-up-backend --operator-offsite-backup <account>` and
# carried forward by `install-privileged` on every later install or update, so
# the job renders for the same account whoever runs the update. Absent on every
# install until the operator asks, and an install without it renders no such
# job.
OPERATOR_OFFSITE_BACKUP_KEY = "operator_offsite_backup"


def read_operator_offsite_account(path: str = DEFAULT_INSTALL_JSON) -> str | None:
    """The operator account `install.json` records for the operator off-site
    backup job, or `None` when the file is absent, unreadable, not an object,
    or names no usable account.

    Never raises: every caller treats an absent or malformed entry as the job
    being off, the same way `read_entities` treats a missing file as the
    default single entity. A value that is not a plain account name — empty,
    containing a path separator or control character — is treated as absent
    rather than handed to the directory service or a renderer.
    """
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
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


# The crew registry's entity value for the steward's own crew, which belongs
# to no entity (platform decision 0121). `stand-up-backend --migrate-from`
# routes it to the steward's own account, so an entity of this name would
# have its files moved there; `read_entities` refuses it.
STEWARD_ENTITY = "steward"
REMOTE_RUN_REGISTERS_KEY = "remote_run_registers"
REMOTE_RUN_REGISTER_FIELDS = ("host", "machine", "port")
SERVED_RUN_REGISTERS_KEY = "served_run_registers"
SERVED_RUN_REGISTER_FIELDS = ("bind", "port", "client_machines", "library_url")
# A hostname for the machine whose run register the Library dials, and a
# certificate machine name: letters, digits, dots and hyphens, starting and
# ending with a letter or digit.
HOSTNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?")
# A certificate machine name: lowercase letters, digits and hyphens, at most
# 64 characters, starting with a letter or digit — the rule agent-platform's
# run-register-api enforces on its accepted client list.
MACHINE_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")


class EntitiesInvalid(Exception):
    """The install's record has no readable, valid entities list."""


class RemoteRunRegistersInvalid(Exception):
    """The install's record has no readable, valid remote_run_registers map."""


class ServedRunRegistersInvalid(Exception):
    """The install's record has no readable, valid served_run_registers map."""


def entities_from_doc(doc, path: str = DEFAULT_INSTALL_JSON) -> list[str]:
    """The entities list in an already-parsed install.json object, with the
    same rule `read_entities` applies, including its refusal of the reserved
    `STEWARD_ENTITY`."""
    if not isinstance(doc, dict):
        raise EntitiesInvalid(f"{path} does not hold a JSON object")
    entities = doc.get("entities", ["default"])
    if not (isinstance(entities, list) and entities
            and all(isinstance(e, str) and ENTITY_NAME.fullmatch(e) for e in entities)
            and len(set(entities)) == len(entities)):
        raise EntitiesInvalid(f"{path} lists entities as {entities!r}, not as distinct lower-case names")
    if STEWARD_ENTITY in entities:
        raise EntitiesInvalid(f"{path} lists an entity named {STEWARD_ENTITY!r}, a name reserved for "
                              f"the steward's own crew, which belongs to no entity. Rename that entity.")
    return entities


def read_entities(path: str = DEFAULT_INSTALL_JSON) -> list[str]:
    """The install's entities, read from `path` (the install's own record).

    A missing file, or one whose object has no `entities` key, means a
    single entity named `default`. Anything else that is not a non-empty
    list of distinct lower-case names (`[a-z][a-z0-9-]*`), or a list naming
    the reserved `STEWARD_ENTITY`, raises `EntitiesInvalid`, naming `path`.
    """
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        doc = {}
    except (OSError, ValueError) as exc:
        raise EntitiesInvalid(f"{path} cannot be read: {exc}") from exc
    return entities_from_doc(doc, path)


def validate_remote_run_registers(value, entities: list[str],
                                  *, source: str = "install.json",
                                  collapsed_from: list[str] | None = None) -> dict:
    """`value` as a valid `remote_run_registers` map, or
    `RemoteRunRegistersInvalid` naming the offending field.

    Every key must be an entity `entities` names; every entry must be an
    object holding `host` and `machine` (non-empty hostname-shaped strings)
    and optionally `port` (an integer from 1 to 65535). Any other field is
    refused. The returned map holds only those fields, with `port` absent
    when it was not given.

    `collapsed_from`, when given, is the raw entity list the two-account
    shape collapsed to `entities`; a key that named one of those raw
    entities is refused naming the entity the map must use instead.
    """
    if not isinstance(value, dict):
        raise RemoteRunRegistersInvalid(
            f"{source}: remote_run_registers must be an object mapping each entity to its "
            f"run register, not {value!r}")
    out: dict = {}
    for entity, spec in value.items():
        if not isinstance(entity, str):
            raise RemoteRunRegistersInvalid(
                f"{source}: remote_run_registers entity name {entity!r} is not a string")
        if entity not in entities:
            if collapsed_from is not None:
                instead = ", ".join(repr(e) for e in entities)
                raise RemoteRunRegistersInvalid(
                    f"{source}: remote_run_registers.{entity} names an entity {entity!r} that "
                    f"the two-account shape collapses to {instead} from "
                    f"({', '.join(collapsed_from)}); use {instead} instead")
            raise RemoteRunRegistersInvalid(
                f"{source}: remote_run_registers.{entity} names an entity {entity!r} that "
                f"install.json does not name in entities ({', '.join(entities)})")
        if not isinstance(spec, dict):
            raise RemoteRunRegistersInvalid(
                f"{source}: remote_run_registers.{entity} must be an object holding host, "
                f"machine and optionally port")
        unknown = sorted(set(spec) - set(REMOTE_RUN_REGISTER_FIELDS))
        if unknown:
            raise RemoteRunRegistersInvalid(
                f"{source}: remote_run_registers.{entity}.{unknown[0]} is not a field a "
                f"remote run register takes (host, machine, port)")
        entry: dict = {}
        for field in ("host", "machine"):
            if field not in spec:
                raise RemoteRunRegistersInvalid(
                    f"{source}: remote_run_registers.{entity}.{field} is missing")
            val = spec[field]
            if not isinstance(val, str) or not HOSTNAME.fullmatch(val):
                raise RemoteRunRegistersInvalid(
                    f"{source}: remote_run_registers.{entity}.{field} is {val!r}, not a "
                    f"hostname of letters, digits, dots and hyphens")
            entry[field] = val
        if "port" in spec:
            port = spec["port"]
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise RemoteRunRegistersInvalid(
                    f"{source}: remote_run_registers.{entity}.port is {port!r}, not an "
                    f"integer from 1 to 65535")
            entry["port"] = port
        out[entity] = entry
    return out


def read_remote_run_registers(path: str = DEFAULT_INSTALL_JSON,
                              entities: list[str] | None = None,
                              *, collapsed_from: list[str] | None = None) -> dict:
    """`install.json`'s `remote_run_registers` map, validated against the
    entities that same file names (or `entities`, when the caller already
    read them). `collapsed_from` is passed to `validate_remote_run_registers`.
    A missing file or key is an empty map; anything invalid raises
    `RemoteRunRegistersInvalid`, naming the field."""
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise RemoteRunRegistersInvalid(f"{path} cannot be read: {exc}") from exc
    if not isinstance(doc, dict):
        raise RemoteRunRegistersInvalid(f"{path} does not hold a JSON object")
    if entities is None:
        try:
            entities = entities_from_doc(doc, path)
        except EntitiesInvalid as exc:
            raise RemoteRunRegistersInvalid(str(exc)) from exc
    if REMOTE_RUN_REGISTERS_KEY not in doc:
        return {}
    return validate_remote_run_registers(
        doc[REMOTE_RUN_REGISTERS_KEY], entities, source=path, collapsed_from=collapsed_from)


def _https_url(value) -> bool:
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    return parsed.scheme == "https" and bool(parsed.hostname)


def validate_served_run_registers(value, entities: list[str],
                                  *, source: str = "install.json",
                                  collapsed_from: list[str] | None = None,
                                  remote_run_registers: dict | None = None) -> dict:
    """`value` as a valid `served_run_registers` map, or
    `ServedRunRegistersInvalid` naming the offending field.

    Every key must be an entity `entities` names and must not also appear in
    `remote_run_registers`. Every entry must be an object holding `bind` (a
    non-empty address), `library_url` (an https URL) and `client_machines`
    (a non-empty list of distinct certificate machine names), and optionally
    `port` (an integer from 1 to 65535). Any other field is refused. The
    returned map holds only those fields, with `port` absent when it was not
    given.

    `collapsed_from`, when given, is the raw entity list the two-account
    shape collapsed to `entities`; a key that named one of those raw
    entities is refused naming the entity the map must use instead.
    """
    if not isinstance(value, dict):
        raise ServedRunRegistersInvalid(
            f"{source}: served_run_registers must be an object mapping each entity to its "
            f"served run register, not {value!r}")
    remote = remote_run_registers or {}
    out: dict = {}
    for entity, spec in value.items():
        if not isinstance(entity, str):
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers entity name {entity!r} is not a string")
        if entity not in entities:
            if collapsed_from is not None:
                instead = ", ".join(repr(e) for e in entities)
                raise ServedRunRegistersInvalid(
                    f"{source}: served_run_registers.{entity} names an entity {entity!r} that "
                    f"the two-account shape collapses to {instead} from "
                    f"({', '.join(collapsed_from)}); use {instead} instead")
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity} names an entity {entity!r} that "
                f"install.json does not name in entities ({', '.join(entities)})")
        if entity in remote:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity} also appears in "
                f"remote_run_registers; an entity's run register is either served here or "
                f"served from another machine, not both")
        if not isinstance(spec, dict):
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity} must be an object holding bind, "
                f"library_url, client_machines and optionally port")
        unknown = sorted(set(spec) - set(SERVED_RUN_REGISTER_FIELDS))
        if unknown:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.{unknown[0]} is not a field a "
                f"served run register takes (bind, library_url, client_machines, port)")
        entry: dict = {}
        if "bind" not in spec:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.bind is missing")
        bind = spec["bind"]
        if not isinstance(bind, str) or not bind or any(ch.isspace() or not ch.isprintable()
                                                         for ch in bind):
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.bind is {bind!r}, not a bind address")
        entry["bind"] = bind
        if "library_url" not in spec:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.library_url is missing")
        library_url = spec["library_url"]
        if not _https_url(library_url):
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.library_url is {library_url!r}, not "
                f"an https URL")
        entry["library_url"] = library_url
        if "client_machines" not in spec:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.client_machines is missing")
        machines = spec["client_machines"]
        if not isinstance(machines, list) or not machines:
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.client_machines is {machines!r}, not "
                f"a non-empty list of machine names")
        for name in machines:
            if not isinstance(name, str) or not MACHINE_NAME.fullmatch(name):
                raise ServedRunRegistersInvalid(
                    f"{source}: served_run_registers.{entity}.client_machines names {name!r}, "
                    f"not a machine name of lowercase letters, digits and hyphens, at most "
                    f"64 characters")
        if len(set(machines)) != len(machines):
            raise ServedRunRegistersInvalid(
                f"{source}: served_run_registers.{entity}.client_machines names a machine "
                f"more than once")
        entry["client_machines"] = list(machines)
        if "port" in spec:
            port = spec["port"]
            if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
                raise ServedRunRegistersInvalid(
                    f"{source}: served_run_registers.{entity}.port is {port!r}, not an "
                    f"integer from 1 to 65535")
            entry["port"] = port
        out[entity] = entry
    return out


def read_served_run_registers(path: str = DEFAULT_INSTALL_JSON,
                              entities: list[str] | None = None,
                              *, collapsed_from: list[str] | None = None,
                              remote_run_registers: dict | None = None) -> dict:
    """`install.json`'s `served_run_registers` map, validated against the
    entities that same file names (or `entities`, when the caller already
    read them), and checked against `remote_run_registers` so no entity
    appears in both. `collapsed_from` is passed to
    `validate_served_run_registers`. A missing file or key is an empty map;
    anything invalid raises `ServedRunRegistersInvalid`, naming the field."""
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ServedRunRegistersInvalid(f"{path} cannot be read: {exc}") from exc
    if not isinstance(doc, dict):
        raise ServedRunRegistersInvalid(f"{path} does not hold a JSON object")
    if entities is None:
        try:
            entities = entities_from_doc(doc, path)
        except EntitiesInvalid as exc:
            raise ServedRunRegistersInvalid(str(exc)) from exc
    if SERVED_RUN_REGISTERS_KEY not in doc:
        return {}
    return validate_served_run_registers(
        doc[SERVED_RUN_REGISTERS_KEY], entities, source=path, collapsed_from=collapsed_from,
        remote_run_registers=remote_run_registers)
def read_steward(path: str = DEFAULT_INSTALL_JSON) -> dict | None:
    """install.json's `steward` key (`{"account": <login>, "share_from": <entity>}`):
    the macOS account that belongs to no entity, and the
    entity whose Claude subscription it shares. None when the install names no
    steward account at all, which is every install until an administrator names
    one. Checks only that both fields are present strings; a `share_from` that
    does not name one of this install's own `entities` is each caller's own
    refusal to raise, since only some of them (`install-privileged`, writing the
    key) need to.
    """
    try:
        doc = json.load(open(path, encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise EntitiesInvalid(f"{path} cannot be read: {exc}") from exc
    if not isinstance(doc, dict):
        raise EntitiesInvalid(f"{path} does not hold a JSON object")
    steward = doc.get("steward")
    if steward is None:
        return None
    if not (isinstance(steward, dict) and isinstance(steward.get("account"), str)
            and steward["account"] and isinstance(steward.get("share_from"), str)
            and steward["share_from"]):
        raise EntitiesInvalid(f"{path} names steward as {steward!r}, not an object with a "
                              f"non-empty string account and share_from")
    if not ACCOUNT_NAME.fullmatch(steward["account"]):
        raise EntitiesInvalid(f"{path} names the steward's account as {steward['account']!r}, "
                              f"not a valid account short name ({ACCOUNT_NAME.pattern})")
    return {"account": steward["account"], "share_from": steward["share_from"]}


def read_steward_account(path: str = DEFAULT_INSTALL_JSON) -> str | None:
    """The steward's own macOS account name alone, from `read_steward`. None when the
    install names no steward account."""
    steward = read_steward(path)
    return steward["account"] if steward is not None else None


def two_account_entities(entities: list[str]) -> list[str]:
    """The two-account shape's own collapse of an `entities` list `read_entities`
    already returned: the recorded name, unchanged, when there is exactly one;
    `["default"]` when there are several. The two-account shape never provisions
    more than the bare `agents`/`reviewers` pair, so a record naming more than
    one entity names no second account for a caller to point a directory at,
    and falls back to the single name every such install used before entities
    existed.
    """
    return entities if len(entities) == 1 else ["default"]


def account_pairs(entities: list[str]) -> list[tuple[str, str]]:
    """One (agents, reviewers) account-name pair per entity.

    With a single entity, whatever its name, the pair is the bare `agents`
    and `reviewers` names every install used before entities existed. With
    more than one, each entity's pair is `<entity>-agents`/`<entity>-reviewers`.
    """
    if len(entities) == 1:
        return [("agents", "reviewers")]
    return [(f"{entity}-agents", f"{entity}-reviewers") for entity in entities]


def render_sudoers(template: str, agents_names: list[str], launcher: str) -> str:
    """The sudoers template rendered once per agents account.

    The template's comment lines (and blank lines) are its header and are
    kept once; its remaining lines are the repeatable `Defaults`/rule block,
    rendered once per name in `agents_names` with `@ACCOUNT@` replaced by
    that name, then `@LAUNCHER@` replaced by `launcher` across the whole
    result. Each name in `agents_names` is checked against `SUDOERS_ACCOUNT`
    before it is substituted, since the substitution is plain string
    replacement: a name holding whitespace, a comma, a newline or sudoers
    syntax would change the rule's meaning instead of naming an account.
    """
    for name in agents_names:
        if not isinstance(name, str) or not SUDOERS_ACCOUNT.fullmatch(name):
            raise ValueError(f"{name!r} is not a valid account short name ({SUDOERS_ACCOUNT.pattern})")
    lines = template.splitlines(keepends=True)
    header = "".join(line for line in lines if not line.strip() or line.lstrip().startswith("#"))
    block = "".join(line for line in lines if line.strip() and not line.lstrip().startswith("#"))
    body = "".join(block.replace("@ACCOUNT@", name) for name in agents_names)
    return (header + body).replace("@LAUNCHER@", launcher)
