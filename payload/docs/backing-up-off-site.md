# Backing up off-site

[After the install](after-installing.md#backups) covers the local backup every install takes every
six hours, on its own, with nothing for you to set up. This page covers a second, optional backup:
sending that same material, encrypted, to cloud storage you control, so a copy survives even if this
machine is lost, stolen or wiped. The local backup stays exactly as it is; this page adds to it and
replaces nothing.

Everything here runs through `builder-backup`, the same command the local backup uses, under a
second group of subcommands. On the single-account install you run these as yourself. On an install
with an administrator (the two- and three-account shapes), most of them need the root-owned copy,
with `sudo`:

```
sudo /opt/builder/libexec/builder-backup <command>
```

The page says which commands need `sudo` as it reaches them. Two do not: `run`, which always runs as
the account that owns the set being backed up, and `--status --json`, for the same reason. Both run
automatically, on a schedule; you rarely need to run either by hand.

## What is backed up, and what is not

Off-site backup sends six kinds of thing, each its own "set":

- **The Library**: its database, which holds the work queue, the Courses, the signals and the
  Library's own record of every document; its cold store, where older signals move after six hours;
  its vector index; and the credential and marker files a restore needs to put the Library's account
  back exactly as it was.
- **The Archives**: their own database, cold store and vector index, any other file they keep
  outside that database, and the blobs the Archives' records point at.
- **Orient's database**, with its web-push subscriptions removed first, the same way the local
  backup removes them: a restored install makes its own notification key, so an old subscription
  could never receive a push anyway.
- **The model gateway's own spend record**: one database, belonging to no entity and no project,
  holding what every entity has spent through the single gateway Builder installs. Like every
  set, it is off by default; unlike the rest, turning it on before the gateway has written that
  record at all fails outright, naming exactly that — there is nothing yet to back up. See
  "Turning a set on" below for when the gateway starts writing it.
- **Each entity's own knowledge repository**, as a verified git bundle. An entity is a company,
  household or person whose crews you keep together; each one's crews share one `agents` account.
  An install that names none has a single entity, called `default`.
- **Each entity's own agent runs**: every finished run's transcript, records, brief and tool-call
  log, and every session's handoff and drafts, from that entity's own agents account.

Left out, on purpose:

- **A run under the `reviewers` account**, on the three-account install. No off-site job runs as
  that account, so its runs never leave this machine.
- **A crew running under an account this install never registered as an entity.** Off-site backup
  only knows the entities named in the install's own record.
- **A duplicate log.** A run's `detach.out.log` is dropped when it holds the same bytes as
  `transcript.jsonl` already does.
- **A file over the size cap.** An agent run's own files over 20 MiB are left out unless an include
  pattern names them; see "Limits, patterns and a separate bucket for the Archives" below.
- **Bucket credentials.** The access key and secret key you type in are never themselves backed up,
  which is why a restore ends by asking you to add them again.

## A registered project's own database

A registered project may declare a database for off-site backup: a PostgreSQL database on a
cluster you have told `builder-backup` about, or a SQLite file. Declaring one is not enough on its
own; accept it to start backing it up:

```
builder-backup project-db accept my-project my-database
```

This reads the project registry fresh and refuses when the project does not declare that database,
declares it more than once, is archived, or names a cluster you have not configured with
`pg-cluster add` or `sqlite-db add`. Once accepted, the database becomes a set of its own, turned on
and pointed at a bucket the same way as any other set (see "Turning a set on" above). A PostgreSQL
backup is a `pg_dump` taken against a held-open snapshot, so the database stays usable while it is
copied; a SQLite backup is a copy of the file. `builder-backup project-db remove <set>` stops
backing up an accepted set; the project's own declaration stands until the project removes it.

`builder-backup restore --project-db <set>` restores one such set on its own, never the whole
install, into wherever you name: a PostgreSQL target by `--into`, `--port`, `--role`, `--database`
and `--bin-dir`, or a SQLite file by `--into-file`.

On an install with an administrator, run all three of these commands with `sudo`, as
`sudo /opt/builder/libexec/builder-backup <command>`. An accepted set's settings belong to root
there, and without `sudo` the command looks in your own account's settings instead, finds no such
set and changes nothing. A restore never drops into another account: the copy it writes belongs to
the account that ran it.

## The key

Every backup is encrypted to one OpenPGP key before it leaves this machine, so the storage provider
never sees your data in the clear, only object names and sizes (see "What the provider can still
see" below). Make one:

```
builder-backup key new
```

This prints the public key, the private key and a passphrase, in that order, followed by a warning
on a separate line. **This is the only time the private key and passphrase are shown.** Nothing on
this machine keeps a copy of either. Save both somewhere off this machine, such as a password
manager: without them, a backup can be made but never read back.

If you already have a key, made on another machine or with a hardware token, hand builder-backup its
public half instead:

```
builder-backup key use path/to/public-key.asc
```

This refuses a file that holds a private key, no key, more than one key, or a key that cannot
encrypt, is expired or is revoked, and otherwise prints the fingerprint it accepted.

On an install with an administrator, run `key new` or `key use` with `sudo`; the public key ends up
world-readable under the root-owned settings so every account's own off-site job can encrypt to it,
while the private key is never written to disk at all.

## The buckets

A bucket is the storage you point backups at: an Amazon S3 bucket, or a compatible service from
another provider. Each bucket needs versioning and Object Lock turned on, and Object Lock can only be
turned on when a bucket is created, never added to one afterward, so set this up before the first
backup rather than after.

**Which account needs a credential for which bucket depends on the install's shape.** An account may
hold a credential only for its own buckets, never another account's:

- **Single account.** You hold every credential; one bucket, or several, all under your own account.
- **An install with an administrator (the two- and three-account shapes).** Both create the same
  four accounts for this purpose, whatever else separates them: each registered entity's own
  `agents` account (named `agents`, or `<entity>-agents` with more than one entity) owns that
  entity's own `knowledge:<entity>` and `agent-runs:<entity>` sets; the Library's own no-login
  account owns `library` and `archives`; Orient's own no-login account owns `orient`; the
  gateway's own shared-service account owns `gateway-spend`. Each of those accounts holds only
  its own buckets' credentials, so on these shapes the gateway-spend set needs a bucket no other
  set writes to.

Declare a bucket's connection:

```
builder-backup set bucket my-bucket --region us-east-1 --name my-backup-bucket
```

`--name` is the bucket's own name at the provider; `my-bucket` is a short id you choose for
builder-backup's own commands, and need not match it. Add `--endpoint` for a non-Amazon,
S3-compatible provider, and `--address-style path` if that provider expects the bucket name in the
request path rather than the hostname. `--limit-bytes` sets a ceiling this bucket's sets refuse to
upload past; leave it off for no ceiling, or run `set bucket` again with the same id to change it
later.

Once the bucket is declared, print the settings and the two policy documents to apply at the
provider's own console:

```
builder-backup bucket-setup my-bucket
```

This prints a numbered list of steps (create the bucket with versioning and Object Lock on, set the
default lock to governance mode rather than compliance, apply the bucket policy, create a
limited-access user, mint its access key), then two JSON documents:

- **The credential policy**, attached to the limited user builder-backup's own stored credential
  signs in as. It allows putting, getting and listing objects, and explicitly denies deleting a
  version, changing the lifecycle configuration and changing the lock configuration — so a credential
  that sits on disk for every ordinary run can never weaken retention or erase a backup.
- **The bucket policy**, applied to the bucket itself. It refuses any upload that does not carry an
  `If-None-Match` header, so a backup can never silently overwrite an earlier one.

Mint the access key the steps describe, then add it:

```
builder-backup credential add my-bucket --access-key AKIA...
```

The access key id goes on the command line. The secret key is asked for at the terminal, so it never
appears in your shell's history. On an install with an administrator, add `--set <set-id>` naming one
set this credential is for (for example `--set knowledge:acme`), so builder-backup can resolve, and drop into, the
account that owns it; the single-account install ignores `--set` since there is only one account.
`builder-backup credential list` and `credential remove <bucket-id>` take the same `--set` on that
shape.

Governance mode, not compliance, is deliberate: nothing on this machine ever needs to delete a backup
early, but the bucket's own administrator (never anything on this machine) might, and compliance
mode would stop even them.

## Turning a set on, and its limits, patterns and a separate bucket for the Archives

A set exists before it is ever turned on; `library`, `archives`, `orient` and `gateway-spend`
always exist, and `knowledge:<entity>` and `agent-runs:<entity>` exist for each registered
entity. Point one at a bucket and turn it on:

```
builder-backup set on knowledge:acme --bucket my-bucket
```

This refuses a bucket already assigned to a set a different account owns, since an account may hold
a credential for no bucket but its own. Turn a set back off with `builder-backup set off
knowledge:acme`; a set that is off, or has no bucket yet, is skipped on every run and raises no
alert.

**Turn `gateway-spend` on only after the gateway has written its own record.** The gateway writes
nothing until an operator turns that writing on; a run against a set that is on with no record
yet to copy reports `failed`, naming exactly that, rather than `ok` with nothing in it. Once the
gateway is writing, turn the set on the same way:

```
builder-backup set on gateway-spend --bucket my-bucket
```

**Give the Archives their own bucket.** `library` and `archives` share one owning account, so nothing
stops you pointing both at the same bucket, but they grow differently: the Library's database stays
small, while Archives blobs are added and never deleted until you run `prune` (below). A bucket's own
`--limit-bytes` ceiling and its retention lifecycle apply per bucket, so a separate bucket for
`archives` lets you size and watch its growth without that same ceiling also covering the Library's
own, much smaller, backup:

```
builder-backup set bucket archives-bucket --region us-east-1 --name my-archives-bucket
builder-backup credential add archives-bucket --access-key AKIA...
builder-backup set on archives --bucket archives-bucket
```

**An agent run's own files over a size cap are left out, unless an include pattern says otherwise.**
The cap defaults to 20 MiB:

```
builder-backup set size-cap agent-runs:acme --bytes 52428800
```

An include pattern adds back a file either rule — the cap, or an unfinished run's own curated list of
carried files — would otherwise leave out, matched against the file's path relative to its run or
session directory:

```
builder-backup set include-patterns agent-runs:acme --pattern "*.png" --pattern "logs/*.txt"
```

This replaces the whole list; repeat every pattern you want kept each time you run it.

**Price per gigabyte is not a builder-backup setting.** Each set's status reports a monthly cost,
estimated at $0.023 per GiB-month unless you record a different price, and the only way to record
one is a request from Orient's Backups page — see "What Orient's Backups page can ask for" below.

**Age limits are fixed, for now.** Every set is judged against the same 48-hour age limit; there is
no command yet to change it.

## Retention, and pruning the Archives' own blobs

**Nothing expires until you run `retention`, including the first time.** `set retention` only
records what you want; it changes nothing on the bucket by itself:

```
builder-backup set retention knowledge:acme --daily-days 30 --monthly-months 12
```

This is refused on an `agent-runs` set, which never expires. Applying it needs a second, more
privileged credential than the one `credential add` stored, because that stored credential is denied
the permissions this needs:

```
builder-backup retention my-bucket --access-key AKIA...
```

This prompts for the secret key, then writes two lifecycle rules per daily and monthly prefix (one
that hides an object once it reaches its own retention, one that removes the hidden version a day
later) for every set assigned to this bucket, leaving every other rule on the bucket, the provider's
own defaults and anything you set by hand, untouched. It also sets the bucket's default Object Lock
retention to the shortest of those daily values, since a longer lock would hold a hidden version past
the rule meant to remove it. Add `--dry-run` to print the lifecycle document and the lock this would
set, writing nothing. Run it again whenever you change a set's retention, or add a set to the bucket.

**Archives blobs are not covered by retention**, since a blob's own content can be named by more than
one dated backup. Instead, `prune` deletes a blob that no retained backup still names, and that is
older than the newest retained backup — so a blob a backup running right now has just uploaded but
not yet named in a manifest is never caught by an ordinary prune:

```
builder-backup prune archives-bucket --access-key AKIA... --private-key ~/private-key.asc
```

This needs both the elevated credential and the private key, since the list of blobs each backup
still names is itself encrypted; both the secret key and the key's passphrase are prompted at the
terminal. Add `--dry-run` to see what it would delete without deleting anything. **Run `prune` only
when no backup is running against that bucket.**

## Running a backup, and reading its status

**On the single-account install**, a backup runs under its own schedule, waking every five minutes
and actually sending this account's own sets once a day has passed since the last attempt. Take one
right now instead of waiting:

```
builder-backup run
```

This prints the off-site report as JSON (below) and uploads nothing for a set that is off, has no
bucket, or whose bucket it cannot list.

**On an install with an administrator**, each account's own sets run under their own schedule the
same way, as their own account; there is no single command you run by hand across every account.
Ask for one instead, from Orient's Backups page (see "Requests" below): the owning account's own
schedule notices the request within five minutes and runs right away, skipping its own once-a-day
wait.

Read the last local backup's own freshness with the command [After the
install](after-installing.md#backups) already covers, `builder-backup --status`. For the off-site
report specifically, add `--json`:

```
builder-backup --status --json
```

This prints the account's own last off-site run as JSON, with one entry per set it owns. Each entry's
`result` is one of:

| result | what it means |
| --- | --- |
| `ok` | the set uploaded successfully this run |
| `off` | the set is turned off |
| `no_bucket` | the set is on but has no bucket assigned yet |
| `skipped` | another run already held this set's own lock |
| `over_limit` | uploading would have taken the bucket past its own `--limit-bytes`; nothing was uploaded |
| `failed` | something else went wrong; `error` names it in one line |

On an install with an administrator, `--status --json` reports only the account you run it as; run it
as each account in turn to see all of them, for example for the Library and Archives:

```
sudo -u _library /opt/builder/libexec/builder-backup --status --json
```

### Alert cards

**builder-backup opens an alert card only once `HOST_HEALTH_SLATE` is set**, in
`~/.config/convivy/session-agent.env`, naming the Slate board every card opens on. With it unset,
nothing here raises a card at all, whatever a set's own status says.

With it set, a job every five minutes opens or resolves one card per set that is over its bucket's
limit, and one per set that has gone past its 48-hour age limit without a successful run. Each pass
reads the account's last report, so after you free space in a bucket or raise its limit, the card
resolves once the next backup run succeeds. Turning a set off resolves its cards on the next pass.

### Requests

**Orient's Backups page is the one place to ask for an action on a set without typing a command on
this machine.** It supports seven: `run_now`, `set_enabled`, `set_limit`, `set_bucket`,
`set_retention`, `set_price` and `set_include_patterns`. A person may make any of the seven, on any
set. **An agent may only ask for three, and only on its own entity's own sets, never on `library`,
`archives`, `orient` or `gateway-spend`:**

- `run_now`.
- `set_enabled`, and only to turn a set on, never off.
- `set_limit`, and only to lower a bucket's own limit below what it already is, never to raise or
  remove one, and only on a bucket that shares no other entity's own set.

Every other request an agent could make — disabling a set, raising or removing a limit, pointing a
set at a bucket, setting retention, setting a price, or touching another entity's own set — is
refused before it is ever applied, the same way a malformed one is.

## Restoring from an off-site backup

Use this when the machine the local backup lived on is gone, wiped, or was never there to begin with,
and you are restoring onto a different one.

First, see what the bucket holds, which needs only the bucket credential, never the private key:

```
builder-backup restore my-bucket archives-bucket --list
```

**Name every bucket the backup is in.** On the single-account install that is one bucket, plus any you
gave a set of its own, as the Archives have above. The command asks for each bucket's credential in
turn, and lists each backup found, by set, cadence and folder, with the release it was taken at read
from the folder's own name. The sets of one backup upload one after another, so their times differ a
little.

**On an install with an administrator, name each bucket with the account it belongs to**, and run the
command with `sudo`. That is at least one bucket for each account whose sets you turned on; leave out an
account that backed nothing up, such as `_bosun` when `gateway-spend` was never on:

```
sudo /opt/builder/libexec/builder-backup restore _library=library-bucket _library=archives-bucket \
  _orient=orient-bucket _bosun=gateway-spend-bucket agents=my-bucket --list
```

With more than one entity, write `<entity>-agents` in place of `agents`, once for each. A set is read
only from the buckets of the account that owns it. An account can write anything it likes to its own
bucket, so without this rule one account could leave a false copy of another's backup there for a
restore to pick up. Name the account correctly: the command cannot tell whose a bucket is.

**Install Builder on the new machine first, at the same release, the same shape, and the same
registered entities the backup names**, following [Installing Builder](installing.md). `restore`
checks all three before it downloads anything beyond the backup's own small, encrypted manifests, and
refuses, naming what differs, on a release, shape or entity mismatch.

Then restore:

```
builder-backup restore my-bucket archives-bucket --private-key ~/private-key.asc
```

On an install with an administrator, run this with `sudo` and name each bucket's account, as for
`--list` above; it places every account's own sets in turn, dropping into each one as it goes. Either
way, it asks at the terminal for each bucket's access key and secret key, and for the private key's
passphrase.

It restores the `library` set's newest backup. For an older one, add `--at <folder>`, naming a
`library` backup that `--list` printed. Every other set then comes from its own backup nearest to that
one in time, taken at the same release. Add `--without archives` to restore everything else now and
bring the Archives in later.

**Leave enough free disk for the Archives**, if you back those up: a restore downloads every file they
hold, plus a working copy while the Library takes them in.

**It downloads, verifies and decrypts everything but the agent runs into a staging area nothing else
reads before it touches a single file on this machine**, and refuses, changing nothing, if any of the
following holds:

- a downloaded part's bytes do not match the backup's own recorded size or SHA-256;
- an Archives blob decrypts to content whose hash does not match its own name;
- a backup names a file, or an object key, this restore does not recognise;
- an entity's knowledge repository has an `origin` remote that is not a folder on this machine:
  restoring would force-push over whatever that remote serves right now, which only you can decide
  to do, so it stops and leaves you to push the restored repository yourself.

Agent runs are the exception: each is downloaded and unpacked one at a time near the end, after
everything else is back in place, so a damaged one stops the restore with Builder's jobs stopped. The
error says so, and gives the command that starts them again.

Once every check passes, it stops Builder's jobs, places the Library's and Orient's own databases
and the gateway's own spend record, starts the Library back up, imports the Archives (unless you
asked to skip them), force-pushes each
restored knowledge repository to its own local remote, unpacks every agent run and session, starts
everything else, and finishes by checking that the Library answers for the restored install. It
prints the restore's own report as JSON. **Read the line that says `not restored`, if there is one.**
It names each set the buckets held no backup of from that release, which usually means a bucket was
left off the command. It then names what is still left to do:

- **Add each bucket's credential again**, with `builder-backup credential add my-bucket`: a restore
  never stores the ones you typed in.
- **Reconnect GitHub**, the way [Connecting GitHub](connecting-github.md) describes for a fresh
  install: a restore brings back your crews and your Reference Room, never that connection.
- **Update to the newest release**, with `builder-update`, now that everything is back and running.

## What the storage provider can still see

Every file's own contents are encrypted before they leave this machine, to your own key alone. The
provider, and anyone who later reaches your bucket, still sees what is not encrypted: every object's
own name, which carries the set, the date and, for an agent run or session, its own run id or session
name; and, for an Archives blob, its own content hash, since a blob's name is that hash. None of this
is the content itself, but a run id, a session name or a hash is still something about your work,
worth knowing it is there.

## Uninstalling leaves the bucket untouched

Removing Builder removes your public key and every bucket credential from this machine, since the
uninstaller holds no credential able to administer a bucket. The bucket, its versions, its lifecycle
rules and everything already uploaded to it stay exactly as they were; only your own access to them,
from this machine, is gone until you set it up again, here or on a new one.
