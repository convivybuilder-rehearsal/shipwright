# One account vs. multiple accounts on the server

Builder installs in one of three shapes on the machine that runs your sessions, and you name the
shape when you install. A shape's name counts every account on that machine, your own included. The
shape decides which user account on that machine Builder runs as, and that decides what an agent can
reach. A session is a conversation with Claude, an AI model, in a terminal, and an agent is a model a
session puts to work on a task. How many machines you install Builder on is a separate choice, which
[How many machines Builder runs on](where-everything-runs.md) covers.

The install never moves you from one shape to another by itself: when the three-account install
cannot complete, it stops and says what it lacked. This release installs all three shapes;
[What does not work yet](install-status.md) lists what each has and has not been seen doing.

**Most people should run the single-account install.** The two-account and three-account installs
also need the adopter organisation on GitHub Team or higher, because both set up their merge rule as
a ruleset across the whole organisation, and GitHub restricts an organisation-level ruleset to a
paid plan. If you do not use GitHub heavily enough to justify that plan, start with the
single-account install. It runs on GitHub's free plan, where GitHub holds its rule only on public
repositories; on a private one, nothing on GitHub stops an agent pushing to `main` or merging, and
the agents' instruction is what keeps them from it. It runs on either layout, one Mac or a server
and your laptop, and starting there does not rule out moving to a two-account or three-account
install later.

## The single-account install

Some machines give you no administrator password, such as a work computer on which you cannot create
accounts. There Builder runs as your own account. The install creates no account and asks for no
password, and Builder's background jobs run as you. There is no `reviewers` account and no approver,
which is the identity that signs review checks on the three-account install. This shape can also
start without a GitHub account, for work that is not software, and adding GitHub later turns on
reviews without a reinstall.

**It gives up the boundary the three-account install draws.** Every session can read everything your
account holds. The reviewers still run and post their findings on each pull request, and the rule
on `main`, the project's current version, that you set on GitHub can require a pull request and the
repository's own automated checks. The reviewers' findings are not among those checks.

**A crew's read scope is a default here, and it does not keep one crew's documents from another.**
The installer gives each crew a read scope, the list of projects in the Reference Room its sessions
can read: its own project and the shared ones. On this install every session runs as your account,
so any of them can read the credential that changes a scope. On the two-account and three-account
installs, only an administrator can change one.

**That includes the credentials that can act as a person.** Orient's server holds a credential that
lets it do what Builder reserves for a person, such as approving an epic, and on this shape that
file sits in your account. An agent dispatched for one task runs in a sandbox that denies it the
folder holding that file. A session runs outside that sandbox, so it could read the file, and what
stops it using the credential is the instructions it follows, which is a convention. Nothing in the
operating system separates an agent from you on this shape.

**What GitHub can still enforce depends on the identity your agents use there.** Connect GitHub as
[Connecting GitHub](connecting-github.md) describes, and the agents act as a GitHub App you create
while your own login stays off the machine. In the merge mode called Deterministic, GitHub lets
only you merge into `main` and refuses the App's merge, so you merge each pull request by hand on
github.com from another device; [Connecting GitHub](connecting-github.md#the-two-merge-modes)
describes it. In Instruction only, or with your own GitHub login still on the machine, nothing on GitHub
enforces that a person merges: an agent acting as your account could approve or merge a change
itself. What holds the line then is the machine-wide
instruction every session reads, `~/.claude/CLAUDE.md`, that an agent merges only what your agent
policy permits. The install places that file only when you have none, so if you had one already, add
the Merging section and the Library section from Builder's version to it; the install prints that
version's path when it leaves yours alone. The rest is you pressing merge after reading the change
and the reviewers' findings. The Library section tells an agent never to hand-build a branch or pull
request for a path under `projects/` in your knowledge repository, and it carries the rules for work
items and for a missing tool as well.

**For most people, this instruction is enough to keep agents from merging.** Deterministic, where
GitHub itself holds the line, is not built yet, so Instruction only is what every single-account
install runs today. If you decide to let agents merge a change themselves, edit the instruction in
`~/.claude/CLAUDE.md` to permit it for the repositories or the kind of change you choose. Letting
agents merge on chosen repositories is supported: the two-account install's bypass list, below, is
the strongest form of it, since GitHub itself enforces the choice there, and editing the instruction
works too, on any shape.

**If you can get administrator rights, the two-account install separates `agents` from your own
account, and the three-account install also keeps review separate.** Without the administrator
password, install the single-account shape.
[Installing Builder](installing.md#which-install-is-yours) says which route fits your machine. On
the two- and three-account installs, that route's first command runs Builder's checked-out code as
root, once, and [Before you start](installing.md#before-you-start) says so before you run it.

## The two-account install

**This shape also needs the adopter organisation on GitHub Team or higher**, since its merge rule
is a ruleset across the whole organisation and GitHub restricts an organisation-level ruleset to a
paid plan.

Builder runs as one account of its own, `agents`, separate from yours, and that account also runs
the agents that review a change. There is no separate `reviewers` account and no approver, so a
review is one more thing `agents` does rather than something only another account can sign: the
boundary the three-account install draws between writing a change and reviewing it does not exist
here. A root-owned half of Builder under `/opt/builder` holds the code `agents` runs, and the
install pins that half to the commits the signed release names.

The install also creates three accounts with no login of their own, one for each service:

- `_library`, for the Library, the service every session reaches for its knowledge base and its work
  queue. That account owns the Library's database, its credentials and its state; `agents` reaches it
  only over its own network listener, never by reading its files directly.
- `_orient`, for Orient, which is the view of the whole system.
- `_bosun`, for the services every crew shares. `_bosun` and the root Individuator both need a
  certificate before `_bosun`'s own server will start or a dispatch can register; the install's
  last step starts that ceremony, and [Enrolling this machine's
  certificates](enrolling-machine-certificates.md) carries you through finishing it.

A no-login account does not count toward the shape's name, so this is still called the two-account
install.

Add `--shape two` to the install command, the way [Installing
Builder](installing.md#which-install-is-yours) adds `--shape three` for the three-account install.

**The catch is that one account both writes a change and reviews it.** On this shape a review's
findings are advice. The account that writes the code also runs the review, so a coder can change
what the reviewer sees, and no review here can admit a merge. You merge every pull request in every
project repository yourself, from a device that does not run Builder, until you add your agents'
GitHub App to a repository's merge ruleset bypass list.

**The Library's own App already holds one such grant, on the knowledge repository.** It merges a
knowledge pull request once that pull request's review passes, and on this shape that review also
runs as `agents`, so it is steerable advice too. Give the Library's App the bypass in "For pull
requests only" mode, never "Always": with "Always", anything that can use its key pushes straight
to the knowledge repository's `main`, with no pull request and no review. No Builder command checks
this mode yet, so read it in the ruleset's settings on GitHub. Removing the Library's App from the
bypass list returns every knowledge merge to you.

**The install prints this shape's merge rule at its end, for an owner of your GitHub organisation
to import, and confirms it once imported.** That rule refuses every update to `main` except a pull
request an organisation owner merges. The second ruleset, which requires a pull request and the
checks you name, is printed by `github-gate --ruleset --shape two`, and `github-gate --check
--shape two` checks both. Nobody has yet run this shape end to end, writing code and merging it:
[What does not work yet](install-status.md) says more.

**A person cannot save a document from Orient yet, while your knowledge repository is local.**
Orient's save route needs the Library's GitHub App, which a local knowledge repository has no use
for.

## The three-account install

**This shape also needs the adopter organisation on GitHub Team or higher**, since its review gate
is a ruleset across the whole organisation and GitHub restricts an organisation-level ruleset to a
paid plan.

Builder runs under accounts of its own, separate from yours. The install creates two accounts that
count toward this shape on each machine that runs it, with the administrator password, and leaves
your own account to you.

- **`agents` runs everything Builder does**: the steward, which is the first session you meet,
  every crew's session, the agents they put to work and those crews' background jobs. A crew is one
  project and everything working on it. Builder's folder, `~/builder`, is in this account. The account
  holds none of your credentials and has no administrator rights.
- **`reviewers` runs the agents that review a change.** `agents` can ask for a review and cannot
  sign one. One rule lets it start a single program that the administrator account owns, and that
  program fixes which pull request and commit are reviewed, runs the reviewer as `reviewers`, and
  posts the verdict to GitHub itself. A pull request is a proposed change waiting to be accepted,
  and a commit is one recorded version of it.

The install also creates three accounts that nobody logs in to, one for each service:

- `_library`, for the Library, the service every session reaches for its knowledge base and its work
  queue. That account owns the Library's database, its credentials and its state directory; neither
  `agents` nor `reviewers` reaches any of that directly, only over the Library's own network listener.
- `_orient`, for Orient, which is the view of the whole system.
- `_bosun`, for the services every crew shares. `_bosun` and the root Individuator both need a
  certificate before `_bosun`'s own server will start or a dispatch can register; the install's
  last step starts that ceremony, and [Enrolling this machine's
  certificates](enrolling-machine-certificates.md) carries you through finishing it.

A no-login account does not count toward the shape's name, so this is still called the three-account
install.

You reach your sessions over SSH as `agents`, which is what Deck, the desktop application where you
pilot each project, does for you. SSH is a standard way to open a terminal as another account or on
another machine. You read what the sessions wrote through your membership of each account's group,
without `sudo`, the command that borrows administrator rights. Neither `agents` nor `reviewers` can
read the other's folder, your folder, or the Library's.

**More than one company or household on the same server needs its knowledge repository on GitHub.**
A local knowledge repository, the install's own default, works for one; sharing the server with a
second company or household needs its origin pointed at a repository on GitHub first, and the
install refuses to add one otherwise.

**An entity whose sessions run on another machine is named at install.** Give
`install-privileged` the option `--remote-run-register <entity>=<host>,<machine>[,<port>]`, once
per such entity. The Library then reaches that machine's run register over mutual TLS, set up at
that machine's own install, and this machine creates no local run-register socket or job for that
entity. The port is optional and defaults to 8443.

**An entity's run register can be served to a Library on another machine.** On the machine that
runs that entity's sessions, give `install-privileged` the option
`--served-run-register <entity>=<bind>,<library-url>,<client-machine>[+...][,<port>]`, once per
entity. The port is optional and defaults to 8443; list several client machines separated by `+`.
The install generates an EC P-256 server key and client key under
`/opt/builder/etc/run-register/<entity>/`, readable only by root and that entity's `agents`
account, and prints a signing request for each together with its `root-ca sign --machine ...
--custody file --csr ... --root-cert ...` command. Run those commands on the Library host, adding
any arguments that host's `root-ca` signing setup needs, sign each certificate under its own
machine name, and register both certificates under those names.

Then, also on the Library host, mint the `machine.verify` credential this register presents to the
Library when it looks up a peer's certificate, and bind it to the name the client certificate
carries. Run both commands as the account the Library runs as, in the Library's own folder, with
the Library's own interpreter, and with the database and token-file paths the Library's launchd job
sets. On a two- or three-account Library host, the Library runs as `_library` from the job
`/Library/LaunchDaemons/com.convivy.library.plist`:

```bash
umask 077
plist=/Library/LaunchDaemons/com.convivy.library.plist
dir=$(sudo plutil -extract WorkingDirectory raw "$plist")
db=$(sudo plutil -extract EnvironmentVariables.LIBRARY_DB raw "$plist")
tokens=$(sudo plutil -extract EnvironmentVariables.LIBRARY_API_TOKENS raw "$plist")
name=<machine>-run-register-<entity>-client
sudo -u _library -H env LIBRARY_DB="$db" LIBRARY_API_TOKENS="$tokens" LIBRARY_WRITES_ENABLED=1 \
    sh -c 'cd "$1" && .venv/bin/python mint_credential.py --file agents --name "$2" \
        --grants machine.verify \
        --withholds "$(LIBRARY_DB=/nonexistent/placeholder.db .venv/bin/python -c "import identity; print(\",\".join(sorted(identity.ROLE_CAPS[\"agent\"])))")"' \
    sh "$dir" "$name" > verify-token
sudo -u _library -H env LIBRARY_DB="$db" LIBRARY_API_TOKENS="$tokens" LIBRARY_WRITES_ENABLED=1 \
    sh -c 'cd "$1" && .venv/bin/python bind_credential.py "$2"' sh "$dir" "$name" < verify-token
```

The credential holds `machine.verify` and nothing else: it is minted on the `agent` role, with every
capability that role grants withheld. `mint_credential.py` prints the token alone on standard
output, so `umask 077` keeps `verify-token` readable by you alone, and `bind_credential.py` reads
it from standard input, never from an argument. On a single-account Library host, run the same two
`.venv/bin/python` commands as your own account, reading the folder and both paths from the
Library's job at `~/Library/LaunchAgents/com.convivy.library.plist` without `sudo`. The Library's
mutual-TLS listener
refuses a `machine.verify` token that is not bound this way, even a valid one, with a 401 saying
it is not bound to the presenting machine; binding it is what lets this register's own
certificate lookups get the Library's answer. Copy the two signed certificates, the Library root
certificate and that minted file, which holds the `machine.verify` bearer token, to the machine
and place them beside the keys with:

    sudo /opt/builder/src/shipwright@<sha>/bin/install-privileged \
        --shape three --place-run-register <entity> \
        --server-cert <path> --client-cert <path> \
        --library-root <path> --verify-token <path>

The placement refuses, changing nothing, when a certificate's public key does not match its key on
disk, the server certificate lacks `serverAuth`, the client certificate lacks `clientAuth`, either
does not chain to the given Library root, or the token file is empty. The run-register job starts
without its TLS listener until all four files are placed; `install-jobs` prints that the listener
waits on the placement command, and refuses if only some of the four files are present.

**A person cannot save a document from Orient yet, while your knowledge repository is local.**
Orient's save route needs the Library's GitHub App, which a local knowledge repository has no use
for.

**This is what keeps a merge yours to decide.** To merge a change is to accept it into the project.
An agent that can edit Builder's code can change what the other agents run, since they all run as
`agents`. It cannot make a change merge on its own say, because GitHub accepts only review checks
signed with a key that only the administrator account and the review program can read, and the only
way to get one is for the review program to run. The exceptions are the kinds of merge your agent
policy hands to agents, which still need a passed review. A review check is a reviewer's pass or
fail verdict, posted on the pull request.

**An update never overwrites a background job's unit file you edited by hand.** It replaces one
only when it matches what an earlier update of Builder itself wrote there; a job's unit written
before that update, or ever hand-edited, is instead left as it is, and every update names it as
skipped. To take Builder's version, remove that unit file and run the update again.

## Giving an entity or a crew its own Claude subscription

On the two- and three-account installs, an administrator can place a Claude subscription's token
once, and choose which entity or crew runs on it, with
`sudo /opt/builder/libexec/builder-claude-sub`.

An entity uses the subscription that has its own name until you choose another. Until that
subscription has a token, the entity's `agents` account signs in to Claude Code by hand, as on the
single-account install. On the three-account install, reviews need the token: the `reviewers`
account never signs in by hand. This places the token for an entity named `acme`, for its `agents`
account and, on the three-account install, its `reviewers` account:

    sudo /opt/builder/libexec/builder-claude-sub add acme

It asks for the token and does not show it as you paste. The token never goes on the command line,
so it stays out of your shell's history.

**A subscription's token reaches each run that uses it.** Until a Builder release has the
Individuator start agents, every dispatched run on a Claude model receives its crew's subscription
token in its environment, where any command the run executes can read it; runs on a model reached
through the model gateway never receive it. The release that has the Individuator start agents
removes this. Until then, add the token as above: on the three-account install, reviews do not run
without it.

To use another subscription, add its token under a name of your choice:

    sudo /opt/builder/libexec/builder-claude-sub add spare

Then point an entity, or one crew, at it:

    sudo /opt/builder/libexec/builder-claude-sub assign acme spare
    sudo /opt/builder/libexec/builder-claude-sub assign-crew website spare --entity household
    sudo /opt/builder/libexec/builder-claude-sub unassign-crew website
    sudo /opt/builder/libexec/builder-claude-sub status

`status` lists each entity's and each moved crew's subscription, and names a live session that
started before its subscription last changed, so you know which one to restart.

On the three-account install, reviews of knowledge pull requests do not follow a crew you moved with
`assign-crew`, unless the crew's entity is the one that owns the knowledge repository. They run on
the subscription of the crew's entity, so they stop when that subscription reaches its limit. To
move them, point the whole entity at another subscription with `assign`. Builder knows which account
asked for a review, but has only the caller's word for which crew did, and a caller that could name
any crew could choose whose subscription pays.

## Watching the machine's own health

Builder measures the machine it runs on every ten minutes: free space on each volume, memory
pressure, network traffic, and the size of the directories its own work fills up: run records,
agents' working copies of your code, temporary files from tests, the copies an update takes before it
changes anything, and the local backup. A number outside its limit opens an alert card for the
steward, and the card resolves when the number is back inside its limit.

Two files, under the account that runs this measurement (your own account on a single-account
install, or the first entity's `agents` account otherwise), hold what gets measured and what
counts as out of limit:

| path | what it holds |
|---|---|
| `~/.config/convivy/host-health/stores.json` | which directories are measured, and under what names |
| `~/.config/convivy/host-health/limits.json` | the threshold each measurement is checked against |

Edit either by hand. An update keeps every limit you set, and a limit set to `null` stays off. It
adds back a default you deleted, so use `null` to turn one off. In `stores.json`, an update keeps
every directory you added and rewrites the entries marked `"origin": "installer"`, which are
Builder's own. To change one of those for good, remove its `origin` line, which makes it yours.

## Watching a machine with no Builder install

Builder (the Keel host) can measure a Linux CI machine or a Mac session host that has no Builder
install of its own, the same way it measures itself: every ten minutes it connects over ssh with a
key that machine accepts only from the Keel host, and only to run one read-only probe, then records
what the probe reports.

To add a machine, run these as the account that measures the Keel host's own health (your own
account on a single-account install, or the first entity's `agents` account otherwise):

1. Add the machine to `~/.config/convivy/host-health/machines.json`: a `name`, its tailnet IPv4
   `address`, `user` (`builder-probe`), and `role` (`ci` or `session`). A `ci` machine also takes
   `ci_project`; a `session` machine also takes `session_user` and a list of `apps` to watch for.
2. `host-health-machine render <name>` prints the one line that machine's `builder-probe` account
   needs in its own `authorized_keys`. `host-health-machine bundle <name> <dir>` writes that line,
   the probe script it runs, and an `enrol.sh` into a folder you carry to the machine.
3. On the machine itself, as root: `sudo sh enrol.sh`. It creates the `builder-probe` account,
   installs the probe, and writes the line, printing each step; it changes nothing else.
4. Back on the Keel host, `host-health-machine pin <name>` reads that machine's own ssh host keys
   and shows their fingerprints. Only once you type `yes` are they trusted; until then, polling
   that machine is refused rather than connecting to whichever host answers at that address.

`enrol.sh` also writes a second, independent key and `authorized_keys` line, forcing a CI-state
probe that a different consumer, agent-platform's own CI collector, polls on its own schedule;
re-enrolling for one probe never touches the other's line. A `ci` machine's own `garm_cli` field,
an absolute path to GARM's own command-line tool, adds `--garm-cli` to that probe's forced command
and has `enrol.sh` install a sudoers rule letting `builder-probe` run `<garm_cli> runner list
--format json` as the account its `garm_account` field names (`garm` by default), checked with
`visudo` before anything is written. A Mac session host refuses a `garm_cli` field outright, since
GARM runs on Linux.

The line `enrol.sh` writes restricts `builder-probe` to one fixed command, from the Keel host's own
address alone: it cannot open a shell, forward a port, or run anything but the probe. To remove a
machine, delete its entry from `machines.json` and remove its lines from that machine's own
`authorized_keys` by hand — this install cannot reach that machine over ssh to remove them for you.
Uninstalling Builder is the same: it prints every machine's name, address and both probe keys' own
comments, so you know which lines to remove on each one.

## Where to go next

- **[How many machines Builder runs on](where-everything-runs.md)** covers putting Builder on one
  machine or several, and what a second machine buys you.
- **[Connecting GitHub](connecting-github.md)** sets up the GitHub App your agents act as.
- **[Installing Builder](installing.md)** walks through the install.
- **[The glossary](glossary.md)** explains each word Builder uses.
