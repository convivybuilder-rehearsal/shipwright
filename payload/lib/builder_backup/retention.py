"""`builder-backup retention <bucket>`: apply retention to one bucket's lifecycle rules and
default object lock.

**WHY THIS NEEDS A SEPARATE, UNSTORED CREDENTIAL.** `settings.credential_policy` denies the
stored bucket credential `s3:PutLifecycleConfiguration` and `s3:PutBucketObjectLockConfiguration`
on purpose, so a credential that sits on disk for every ordinary backup run can never change
either. Applying retention needs a more privileged credential, which the operator types in for
this one command and which this module never stores — see `payload/bin/builder-backup`'s own
`retention` command, which reads it from the terminal the same way `credential add` does.

**ONE SET OF RULES PER DAILY/ MONTHLY/ PREFIX, NAMED SO A RERUN CAN TELL ITS OWN RULES FROM THE
OPERATOR'S.** Every rule this module writes has an `ID` starting with `RULE_PREFIX`; reading the
bucket's current lifecycle configuration and keeping every rule whose `ID` does not start with it
is what lets `plan_retention` replace only its own rules and leave every other rule — the
operator's own, or a provider default — exactly as it was. Two rules per prefix: one `Expiration`
that hides a current object once it reaches that set's own retention, and one
`NoncurrentVersionExpiration` that removes the hidden version a day later, once Object Lock's own
retention period (the bucket's default, set below) has had time to pass. Neither rule is ever
built for `archives/blobs/` or `agent-runs/`: both are left out of `sets.all_set_specs` entirely
(agent-runs never expires; blobs live under `archives`'s own prefix, never under
`archives/daily/` or `archives/monthly/`, which is all the prefixes below ever name).

**THE DEFAULT OBJECT LOCK IS THE SHORTEST DAILY RETENTION AMONG THE BUCKET'S OWN SETS.** A longer
lock would hold a hidden version past the `NoncurrentVersionExpiration` rule meant to remove it,
so the lock can never be looser than the shortest daily rule trying to clean up after it.
"""

from __future__ import annotations

import dataclasses
import xml.etree.ElementTree as ET

from . import engine, s3, sets, settings as settings_mod

RULE_PREFIX = "builder-backup-"

# How long a hidden (expired, delete-marked) object is kept before the rule that actually removes
# it runs: see the module docstring, "ONE SET OF RULES PER...". Fixed at a day, not a value the
# operator sets, since it exists only to outlast Object Lock's own retention period, set below.
REMOVE_HIDDEN_AFTER_DAYS = 1

# S3 lifecycle rules take a whole number of days, never months; a month is approximated as this
# many days; `set retention`'s own --monthly-months already asks the operator for a number of
# months, not an exact day count.
DAYS_PER_MONTH = 30


class RetentionError(Exception):
    """A retention operation could not be completed, in words."""


@dataclasses.dataclass(frozen=True)
class SetRetention:
    """One set assigned to the bucket `plan_retention` was asked about, at the retention it will
    apply: its own recorded values, or the defaults, when none were recorded."""

    set_id: str
    prefix: str
    daily_days: int
    monthly_months: int


@dataclasses.dataclass(frozen=True)
class Plan:
    """What `write_plan` would write for one bucket: its full rule list (this command's own rules
    plus every rule it is leaving alone), the default lock it would set (`None` when the bucket
    has no expiring set assigned to it, so there is no daily retention to take the shortest of),
    and the per-set retention each of this command's own rules was built from."""

    bucket_id: str
    rules: list[ET.Element]
    lock_days: int | None
    retentions: list[SetRetention]


def _is_own_rule(rule: ET.Element) -> bool:
    return (rule.findtext("{*}ID") or "").startswith(RULE_PREFIX)


def _rule_id(prefix: str, period: str, kind: str) -> str:
    return f"{RULE_PREFIX}{prefix}/{period}-{kind}"


def _expire_rule(prefix: str, period: str, days: int) -> ET.Element:
    rule = ET.Element("Rule")
    ET.SubElement(rule, "ID").text = _rule_id(prefix, period, "expire")
    ET.SubElement(rule, "Status").text = "Enabled"
    filt = ET.SubElement(rule, "Filter")
    ET.SubElement(filt, "Prefix").text = f"{prefix}/{period}/"
    expiration = ET.SubElement(rule, "Expiration")
    ET.SubElement(expiration, "Days").text = str(days)
    return rule


def _remove_hidden_rule(prefix: str, period: str) -> ET.Element:
    rule = ET.Element("Rule")
    ET.SubElement(rule, "ID").text = _rule_id(prefix, period, "remove-hidden")
    ET.SubElement(rule, "Status").text = "Enabled"
    filt = ET.SubElement(rule, "Filter")
    ET.SubElement(filt, "Prefix").text = f"{prefix}/{period}/"
    expiration = ET.SubElement(rule, "NoncurrentVersionExpiration")
    ET.SubElement(expiration, "NoncurrentDays").text = str(REMOVE_HIDDEN_AFTER_DAYS)
    return rule


def bucket_retentions(settings: dict, bucket_id: str, entities: list[str]) -> list[SetRetention]:
    """Every expiring set assigned to `bucket_id`, at its own recorded retention or the 30/12
    defaults, in `sets.all_set_specs`'s own fixed order followed by every accepted project-db set
    in the order it was accepted: the same specs, in the same order, that `engine.run` uploads,
    so a project's database copies expire under rules this command wrote, like Builder's own."""
    assigned = set(settings_mod.bucket_users(settings, bucket_id))
    retentions = []
    for spec in sets.all_set_specs(entities) + sets.project_db_specs(settings):
        if not spec.expires or spec.id not in assigned:
            continue
        entry = settings["sets"].get(spec.id) or settings_mod.default_set_settings()
        recorded_in = entry.get("retention") or {}
        daily = recorded_in.get("daily_days")
        monthly = recorded_in.get("monthly_months")
        retentions.append(SetRetention(
            set_id=spec.id, prefix=spec.prefix,
            daily_days=daily if daily is not None else engine.DEFAULT_DAILY_DAYS,
            monthly_months=monthly if monthly is not None else engine.DEFAULT_MONTHLY_MONTHS))
    return retentions


def own_rules(retentions: list[SetRetention]) -> list[ET.Element]:
    """The rules this command owns for `retentions`: one expiry rule and one remove-hidden rule
    per daily/ and monthly/ prefix of each set — see the module docstring."""
    rules = []
    for r in retentions:
        rules.append(_expire_rule(r.prefix, "daily", r.daily_days))
        rules.append(_remove_hidden_rule(r.prefix, "daily"))
        rules.append(_expire_rule(r.prefix, "monthly", r.monthly_months * DAYS_PER_MONTH))
        rules.append(_remove_hidden_rule(r.prefix, "monthly"))
    return rules


def planned_lifecycle(current_rules: list[ET.Element] | None,
                      retentions: list[SetRetention]) -> list[ET.Element]:
    """The bucket's full rule list after replacing only the rules this command owns: every rule
    in `current_rules` whose `ID` this command did not write, plus a fresh set of its own."""
    kept = [rule for rule in (current_rules or []) if not _is_own_rule(rule)]
    return kept + own_rules(retentions)


def plan_retention(client: s3.Client, settings: dict, bucket_id: str,
                   entities: list[str]) -> Plan:
    """What `write_plan` would write for `bucket_id`, without writing it."""
    retentions = bucket_retentions(settings, bucket_id, entities)
    try:
        current = client.get_lifecycle_rules()
    except s3.S3Error as exc:
        raise RetentionError(
            f"could not read the lifecycle configuration for {bucket_id!r}: {exc}") from exc
    rules = planned_lifecycle(current, retentions)
    lock_days = min((r.daily_days for r in retentions), default=None)
    return Plan(bucket_id=bucket_id, rules=rules, lock_days=lock_days, retentions=retentions)


def write_plan(client: s3.Client, settings: dict, plan: Plan) -> None:
    """Write `plan` to the bucket, and record each set's own applied retention into `settings`
    in place — the caller still has to save it. Never called for a `--dry-run`.

    The default object lock is written before the lifecycle configuration, so a failed lock
    write changes nothing on the bucket, and a failed lifecycle write after a successful lock
    leaves the old rules in place — neither failure ever expires anything earlier than before
    it."""
    if plan.lock_days is not None:
        try:
            client.put_default_retention(s3.DefaultRetention(mode="GOVERNANCE", days=plan.lock_days))
        except s3.S3Error as exc:
            raise RetentionError(
                f"could not set the default object lock for {plan.bucket_id!r} — this may mean "
                f"the bucket does not have Object Lock enabled; nothing was changed: {exc}"
            ) from exc
    try:
        # S3 refuses a lifecycle configuration with no rules (MalformedXML). A bucket that holds
        # only agent-runs sets, which never expire, plans none: remove the configuration instead.
        if plan.rules:
            client.put_lifecycle_rules(plan.rules)
        else:
            client.delete_lifecycle_rules()
    except s3.S3Error as exc:
        raise RetentionError(
            f"could not write the lifecycle configuration for {plan.bucket_id!r}: {exc}") from exc
    for r in plan.retentions:
        settings_mod.record_applied_retention(
            settings, r.set_id, daily_days=r.daily_days, monthly_months=r.monthly_months)


def lock_setters(plan: Plan) -> list[str]:
    """The set or sets whose daily retention sets `plan`'s default lock, named in both the dry run
    and the apply summary: one set's short retention shortens the lock on every set sharing the
    bucket. Empty when the plan sets no lock."""
    if plan.lock_days is None:
        return []
    return [r.set_id for r in plan.retentions if r.daily_days == plan.lock_days]


def describe_plan(plan: Plan) -> str:
    """`plan`'s lifecycle document and lock, as text — what `--dry-run` prints."""
    root = ET.Element("LifecycleConfiguration")
    root.extend(plan.rules)
    if plan.lock_days is not None:
        lock_line = (f"default object lock: GOVERNANCE, {plan.lock_days} day(s), the shortest daily "
                     f"retention among this bucket's sets, set by {', '.join(lock_setters(plan))}")
    else:
        lock_line = "default object lock: unchanged; no expiring set is assigned to this bucket"
    return "\n".join([
        f"lifecycle configuration for bucket {plan.bucket_id!r}:",
        ET.tostring(root, encoding="unicode"),
        lock_line,
    ])
