# Installing Builder

_Last checked against Builder 0.8.2, on 2026-11-29._

These pages install Builder's current release; the first public release was 0.6.0, and [the release
notes](release-notes.md) say what each release changed. Builder ships from five public
repositories, each cloned at its `stable` branch: `shipwright`, `agent-platform`, `library`,
`convivy-orient` and `convivy-deck`. A sixth, `write-better`, ships no release of its own; each
release's signed manifest names the commit it is installed at. [Before you start](#before-you-start)
shows how to clone all six.

Every command and message on these pages was run and seen on a test machine, except where a page
says it was not.

The [install checklist](install-checklist.md) lists every step on these pages as a single page of
checkboxes, if you would rather tick each one off than read the pages in order.

## The one command

Sign in to the machine that will run your sessions, as the account Builder will run in, and run:

```
curl -fsSL https://convivybuilder.org/install.sh | sh
```

Builder needs `git`, Python 3.11, Claude Code, `tmux` and `gpg`. The install installs what it
can of these, depending on your account:

| Your account | What the install does |
|---|---|
| A Mac with Homebrew | It installs `git`, Python 3.11, `tmux` and `gnupg`, which provides `gpg`, with `brew`, as your own account. |
| A Mac with no Homebrew, an administrator account | It runs Homebrew's own installer, which also brings Apple's Command Line Tools, then installs Python 3.11, `tmux` and `gnupg` with `brew`. Homebrew asks for your password and a confirmation at the terminal. With no terminal to ask at, as over `ssh` without `-t`, it stops and says to install Homebrew from https://brew.sh first. |
| A Mac with no Homebrew, a standard account | It stops and names `git`, Python 3.11, `tmux` and `gpg` and how to get each. |

On any machine, if Claude Code is missing, the install installs it into your own account with
Anthropic's script. Once the install finishes, run `claude` once to sign in; only you can do that.

Then it clones Builder's six repositories into `~/src` and installs Builder as your own account.
Running it again finishes or repairs an install and changes nothing already there.

Before any installer runs, the install checks that the release is one Convivy signed. It fetches the
release's signed manifest and checks the signature against the release keys this copy trusts: those
built into the one-line install script, or, for the Homebrew copy, those the formula built into it
from the release archive the formula pins. It then checks the commit of each of the six
repositories and the sha256 of the release archive against what the manifest names, and it runs no
installer unless every check passes. No option, environment variable or prompt skips the check.
The install also clones
`write-better` at the commit the manifest names, rather than at its `main`, so a later change to
`write-better` does not stop an older release installing.

A copy of the installer run from a git checkout refuses with `could not check`, because the trusted
keys in a checkout cannot vouch for the checkout they sit in. Use the one-line install from the
site instead, or check clones you made by hand with the site's script:
`curl -fsSL https://convivybuilder.org/install.sh | sh -s -- --verify vX.Y.Z`, naming the release
you want checked.

A failed check ends the install before any installer runs, leaving the machine as it was. The
message says which check failed, and the exit status says what kind. **1** means the release is not
one Convivy signed: the signature did not verify, or a repository or archive on disk is not what the
manifest names. Do not run Builder from those clones. **3** means the check could not run at all:
the manifest could not be fetched, `ssh-keygen` is missing, or a repository is absent. Fix that and
run the command again.

On the server role, it also asks two questions once, right before it creates the GitHub App:
which permission mode crew sessions run in, and whether they start with remote control. It
recommends `auto` for the permission mode and offers `bypassPermissions`, which runs every tool
call without asking; remote control defaults to off. Pass `--permission-mode` (`auto`, `default`,
`acceptEdits` or `bypassPermissions`) or `--remote-control` (`on` or `off`) to answer either one
without a terminal, or to script the install. Both answers land in `co-launch.env`, in
`/usr/local/etc/convivy`, the root-owned file `co` reads; a fresh install kept at
the defaults writes nothing, since an absent file already means `auto` and off. Rerunning the
install shows each current value as its own default. An account with no `sudo` changes nothing:
with no file yet, the defaults stay in effect and it prints the commands that create the file; with a
file already there, its values stay in effect and it prints the two lines to set in it as root.

As its last step, it creates the GitHub App your agents will act through and pauses: open the
address it prints in a browser and click **Create GitHub App**, and the install finishes once
GitHub redirects back. Over SSH, where that redirect cannot reach this machine, paste the whole
address the browser was left at (`http://127.0.0.1:<port>/callback?code=...&state=...`) at the
terminal instead. Starting with 0.7.1, `--github-app-port <n>` serves that page on port `<n>`
rather than any free one, so you can forward it first with `ssh -L <n>:127.0.0.1:<n> <server>`
and open the page on your own computer. Add `--no-github-app` to skip this and create the App
later by hand; [Connecting
GitHub](connecting-github.md) covers both the install's own step and the manual command, and the
rest of what connects the App to your repositories.

To install the two-account shape instead of the default single account, add `--shape two`. It runs
Builder as one account of its own, `agents`, with reviews also running as `agents` rather than a
separate account, so one account both writes a change and reviews it; that shape's review findings
are called advice, in those words, because a coder can steer what the reviewer sees. It needs
administrator rights and macOS 26, the only server platform [Supported setups](supported-setups.md)
lists; the install checks both before changing anything and names what is missing. It also needs the
adopter organisation on GitHub Team or higher, for the organisation-wide ruleset `github-gate --shape
two` sets up, below; the install does not check this itself, so confirm your organisation's plan
first. If you do not use GitHub heavily enough to justify that plan, run the single-account install
instead; [What you need](what-you-need.md#a-github-account) says more. It then creates the `agents`
account, the root-owned privileged half pinned to the release's commits, and the backend, and running
it again finishes or repairs the install exactly as the single-account shape does. This shape's
install has been rehearsed on macOS 26 test machines, but nobody has yet used it to write code; [What
does not work yet](install-status.md) says more. The install's last step starts the certificate
ceremony `bosun-server` and the root Individuator need before either will serve; [After the
install](after-installing.md#enrolling-this-machines-certificates) carries you through finishing
it.

This shape registers the agents' App with the GitHub account that owns it and your crews'
repositories. `create-github-app` records that account in the App's own files, whether this install
runs it or you run it yourself from [Connecting GitHub](connecting-github.md). If the App was made
any other way, or by an older release that did not record its owner, pass `--github-owner <name>`
naming that account.

`github-gate --shape two` prints and checks this shape's two rulesets on `main`: one that requires
a pull request and the checks you name, and one that refuses every update except a pull request
you merge. Near the end of the install, `install-merge-rule` prints that second one for you to
import: it offers the
organisation this install already resolved as the default, confirms once more if you type a
different one, explains what the ruleset is, then prints the ruleset JSON and the GitHub address
where an organisation owner imports it. Importing it is your own act, signed in as yourself; the
install asks for no permission, sign-in or token from you or from any account it holds. Once you
say it is imported, it reads the organisation's own copy back, using the read access its GitHub App
already has, to confirm it, and says what is missing if it does not yet match. On this shape it
first asks for one repository under the organisation that the App is installed on, and reads the
ruleset through that repository; leave it empty to skip the read, and the install says the rule is
not confirmed. The first ruleset,
naming your project's own checks, is still yours to set up by hand once you know them: [One account
vs. multiple accounts on the server](accounts-on-the-server.md#the-two-account-install) says where
to start.

The `agents` account must not be able to read your home. If your home is readable by other
accounts, the install refuses and says so. Close it first:

```
chmod 750 ~
```

```
curl -fsSL https://convivybuilder.org/install.sh | sh -s -- --shape two
```

To install the three-account shape instead, add `--shape three`. It needs the same administrator
rights, supported platform, closed home, and adopter organisation on GitHub Team or higher. It
then creates the `agents` and `reviewers` accounts, the root-owned privileged half, and the
backend, each as the account that step needs, and running it again finishes or repairs the install
exactly as the single-account shape does. This shape has been rehearsed end to end on macOS 26 test
machines; [What does not work yet](install-status.md) lists what has not been rehearsed. As on the
two-account shape, finish the certificate ceremony its last step starts before you dispatch
anything; [After the install](after-installing.md#enrolling-this-machines-certificates) says how.

Near the end of the install, this shape also prints and confirms the ruleset that refuses every
update to `main` except a pull request you merge, the same way the two-account install does, above.
The review-gate ruleset, pinned to the approver App's checks, is still yours to set up by hand,
since it needs that App's key placed first; [One account vs. multiple accounts on the
server](accounts-on-the-server.md#the-three-account-install) says where to start.

```
curl -fsSL https://convivybuilder.org/install.sh | sh -s -- --shape three
```

To install Deck, add `--role laptop`:

```
curl -fsSL https://convivybuilder.org/install.sh | sh -s -- --role laptop
```

Run it on your laptop for the two-Mac layout, or run it a second time on the server itself for the
one-Mac layout. `--role` only chooses what that run installs, so the second run adds Deck beside
the backend already there.

The machine running this role needs `git` and Python 3.11, and no longer needs a Swift toolchain:
Deck and its signing tool `root-ca` are downloaded prebuilt, Developer ID signed and notarized,
against the release's own signed manifest, rather than built there. It needs neither Claude Code
nor `tmux`. The install installs `git` and Python 3.11 the same way it does for the server role —
Homebrew when it is there, Homebrew's own installer first when it is not and an administrator is
at the keyboard.

Once Deck is placed, this role also sets up the ssh config Deck's crew sidebar reads, using a tool
from the `agent-platform` tree it fetched alongside Deck's own checkout. That tool needs three
things already set up on this machine: its own operator config naming the server's address on your
private network, an ssh host alias for the server, and a mounted share of the account that runs
your crews. On the one-Mac layout, those three name this same Mac. When any of the three is
missing, Deck is installed anyway and the install says which is missing; fixing it and running the
laptop-role install again is safe.

On a Mac with Homebrew, you can install the same installer through Homebrew instead, and then run
it. On a clean Mac, this route has installed 0.7.0 with `--no-github-app` and passed its release
check.

```
brew install convivybuilder/tap/builder
builder-install
```

For the laptop role, on your laptop or again on the server for the one-Mac layout, run
`builder-install --role laptop` instead. Homebrew installs only the installer, pinned to the
current release, along with Python 3.11 and `tmux`; `brew upgrade` moves it to each new release.

The rest of this page, and the pages under [Which install is yours](#which-install-is-yours), show
the manual route: the same steps, one at a time, for anyone who wants to see or do each one
themselves, or whose machine the one command refuses on. The manual route runs each installer
directly and does not perform the release check, so check its clones with `--verify` if you want
that assurance. [What does not work yet](install-status.md) lists the one
command's untested steps.

## One Mac, or a server and a laptop to work from

Builder supports two layouts, and recommends the second.

- **One Mac** runs the whole of Builder: the backend, every session, and Deck, the app you work
  from. Run [the one command](#the-one-command) once, then run it again on the same Mac with
  `--role laptop` to add Deck. Deck reaches your sessions over SSH even on the same Mac, so Remote
  Login must already be on for your account before you start. If you are not this Mac's
  administrator, ask whoever is to turn it on, as [Installing on a Mac](install-mac.md) describes.
- **A server and a laptop, the recommended layout,** split the two jobs. **A server runs the
  sessions.** It is a Mac that stays on and stays awake, left plugged in somewhere. Builder's
  backend, its crews and every session they start live there. These pages install Builder on it.
  **Your laptop is where you work from.** You run Deck there, the Mac app that shows each crew and
  lets you talk to its sessions, and Deck reaches the server over SSH. The laptop runs no sessions
  of its own, so you can close it, take it with you, or switch it off.

On the two-Mac layout, the two machines are joined by a private network such as Tailscale, so the
server needs no port open to the internet. [How many machines Builder runs
on](where-everything-runs.md) says more about each machine's part.

**Builder recommends two Macs because long-lived sessions build complex projects better.** A crew's
session keeps its conversation, what it has read and what it has decided, for as long as it runs. A
large project takes many hours of agent work spread over days: designing, writing code, reviewing it
and fixing what the review finds. On a server, a session keeps that work going overnight and while
your laptop is shut, and it is still there, with everything it knew, when you open Deck again. On
one Mac, a session stops whenever that Mac sleeps.

[What you need](what-you-need.md) lists both layouts and the account each needs.

[After the install](after-installing.md#meet-the-steward) gives the steps that add the Mac running
your sessions to Deck, whether Deck is on that same Mac or on a separate laptop. They have not been
rehearsed end to end yet; [What does not work yet](install-status.md) says so.

## Which install is yours

Every reader starts with [Before you start](#before-you-start), below, then follows [Installing on a
Mac](install-mac.md), whether you administer the Mac yourself or someone else does. It ends at [After
the install](after-installing.md), which shows what the install put where and takes you to the
steward and your first crew. [When something goes wrong](#when-something-goes-wrong), at the end of
this page, lists what to do when a step refuses.

## Words these pages use

The pages use two sets of words. The first set belongs to any computer.

- **A terminal** is a window where you type commands and read the answers. On a Mac it is the
  Terminal app, in Applications › Utilities. **A shell** is the program inside it that reads what
  you type. **A login shell** is a shell started by logging in, which is when it reads your
  account's settings. Logging out and back in gives you one.
- **`~`** stands for your account's home folder, so `~/src` is a folder named `src` inside it.
- **`PATH`** is the list of folders the shell searches for a command. A program is "on your `PATH`"
  when you can run it by typing its name.
- **An administrator** is an account allowed to change the whole machine, for example by
  installing programs every account can use. The all-powerful account is called **root**.
- **`sudo`** is the command an administrator types in front of another command to run that one
  command as root. `sudo python3 ~/src/shipwright/bin/uninstall-builder`, for example, runs the
  uninstaller with administrator rights.
  The first time in a while, `sudo` asks for your own account's password, and it works only if the
  machine's administrator has allowed your account to use it. To find out whether yours can, run
  `sudo -v`: if it asks for your password and then prints nothing, your account can use `sudo`; if
  it says your account `may not run sudo` or `is not in the sudoers file`, it cannot. A command run
  with `sudo` can change anything on the machine, which is why these pages use it once at most.
- **Git** is the tool that records every change to a folder of files. **A repository** is a folder
  it keeps that way, **to clone** one is to copy it onto your machine, **a commit** is one recorded
  change, and **`main`** is the repository's current version. **`stable`** is a branch that always
  points at the latest tagged release, so cloning it skips `main`'s unreleased edge.
- **A service** or **job** is a program that runs in the background without a window.
- **A credential** or **token** is a secret that proves to one program that another may use it.
- **tmux** is a background program that keeps terminal sessions running after you close the window.
- **SSH** is a standard way to open a terminal on another machine.

The second set is Builder's own.

- **Claude Code** is the program that lets you talk with Claude, an AI model, in a terminal. **A
  session** is one such conversation.
- **The steward** is the first session you meet. It asks what you want to build and sets up a crew.
- **A crew** is one project and everything working on it, and **a bead** is a crew's short
  description of where its project is going.
- **The Library** is where Builder keeps everything a project knows. **The Reference Room** is the
  part of it that holds what a project holds to be true, which many systems call a knowledge base.
  **Your knowledge repository** is the git repository that holds the Reference Room's documents.
- **Your install repository** is a git repository the install makes at `install` inside your Builder
  root, holding configuration that is not a secret and is not part of any one release — the registry
  of your crews and the projects they work on is its first file.
- **The work queue** is the list of pieces of work, which the Library serves.
- **Orient** is Builder's view of the whole system, and **Deck** is the Mac application you work
  from.

## Before you start

You need three things in place before the first install command.

- **A machine and account** that fit [Installing on a Mac](install-mac.md). Every route needs `git`
  and `python3`; the administrator's part of that page provides them, so do that part first.
- **Claude Code, installed and signed in** on that account. Run `claude` once and follow its
  sign-in. [Installing on a Mac](install-mac.md) installs it in the owner's part.
- **The six repositories, cloned side by side in one folder**, as the steps below show.

### Cloning the six repositories

All six repositories are public, in the `convivybuilder` organisation on GitHub:

```
https://github.com/convivybuilder/shipwright
https://github.com/convivybuilder/agent-platform
https://github.com/convivybuilder/library
https://github.com/convivybuilder/convivy-orient
https://github.com/convivybuilder/convivy-deck
https://github.com/convivybuilder/write-better
```

`convivy-deck` builds Deck, the Mac app for the laptop. Skip it if you are installing only the
backend, on the server.

Clone only from addresses you trust: the install reaches everything your account holds, and, on the
two- and three-account shapes, its administrator step can change the whole machine.

1. **Open a terminal** on the machine Builder will run on, as the account Builder will run in. A new
   terminal starts in your home folder.
2. **Check that git is there.** Run `git --version`. It prints a line such as `git version 2.39.5`.
   If it says `command not found`, git is missing: ask the machine's administrator, whose part of
   [Installing on a Mac](install-mac.md) installs it.
3. **Make the folder the repositories will sit in, and move into it.** These pages use `~/src`:

   ```
   mkdir -p ~/src
   cd ~/src
   ```

4. **Clone the five released repositories at their `stable` branch**, which checks out the latest
   release. Run the five lines one at a time. Each prints `Cloning into '<name>'...` and takes a few
   seconds:

   ```
   git clone --branch stable https://github.com/convivybuilder/shipwright
   git clone --branch stable https://github.com/convivybuilder/agent-platform
   git clone --branch stable https://github.com/convivybuilder/library
   git clone --branch stable https://github.com/convivybuilder/convivy-orient
   git clone --branch stable https://github.com/convivybuilder/convivy-deck
   ```

5. **Clone `write-better`**, which ships no release and has no `stable` branch:

   ```
   git clone https://github.com/convivybuilder/write-better
   ```

6. **Check the result.** Run `ls ~/src`. It lists the six folders:

   ```
   agent-platform  convivy-deck  convivy-orient  library  shipwright  write-better
   ```

7. **Go back to your home folder** with `cd`, since the install commands are written to run from
   there.

If a clone stops with `Repository not found` or `Could not resolve host`, check the address for a
typing mistake and that the machine can reach github.com, then run that one line again. If it stops
with `destination path '<name>' already exists`, that repository is already cloned and you can go
on to the next line.

### Putting the knowledge repository on GitHub

Skip this unless you already want the Reference Room on GitHub from the start. Without it, the
install creates your knowledge repository on this machine instead, and its closing message says
Builder 1.0 expects it on GitHub and names this option. This needs a GitHub App that can already
read and write repository contents; [Connecting GitHub](connecting-github.md) creates one, and so
does the one-command install itself, as its last step, so this is for a second install command, or
one made after you created the App some other way, rather than the very first command you ever run.

**On the three-account shape, this does not work yet.** Step 3 needs the root Individuator
installed, with the `agents` account admitted to read this repository, and the three-account
install does not install the Individuator; there it fails with a refusal naming the Individuator.
The two-account install sets the Individuator up itself and admits `agents` to the GitHub App, so
there it works, provided the install's GitHub App route runs (never with `--no-github-app`) and the
repository belongs to the account that owns the App, the one `--github-owner` names.

1. **Create a repository on GitHub** for your knowledge checkout, under the account or
   organisation your GitHub App belongs to, with GitHub's "Add a README file" option so it starts
   with a `main` branch. A repository with no `main` branch is refused.
2. **Install the App on it.** On GitHub, open the App's settings and add the new repository to the
   ones it can reach, the same way you would for any repository your crews work in. On the two- and
   three-account shapes, this has to happen before you run the install command: the `agents`
   account holds no GitHub credential of its own and reads the repository through the root
   Individuator instead, which needs the App installed on it first.
3. **Pass `--knowledge-repo <owner>/<name>`** to the install command, naming that repository.
   `bin/builder-install` clones it before installing Builder's backend, as the account whose
   checkout it is: your own account on the single-account install, or the `agents` account on the
   two- and three-account shapes. A repository already cloned there is left alone when it already
   names the one you passed, and refused, naming both, when it names a different one.

The starter set, the five starter agents, their instruction blocks and the default profile a crew
falls back to, still changes with each release. On a local knowledge repository the install commits
that change for you; on one hosted on GitHub it opens one pull request holding the files the release
adds or changes, and names its address in the install's closing lines. A file you had already
changed yourself never goes into that pull request; the install prints where it belongs instead and
leaves it to you and the steward. Neither does a workflow file under `.github/workflows/`, which
GitHub refuses to let the install's own App write; the install names each one in the pull
request's own body, and again in its closing lines alongside the path of its own copy already in
your installed payload, so you can copy it in and add it yourself. No agent resolves a persona on
this knowledge repository until you merge that pull request, so merge it before you put a crew to
work. Installing a later release before you merge it closes that pull request and opens a new one
for the later release, with a comment on the closed pull request naming the one that replaces it,
rather than leaving both open. When the install cannot reach
GitHub as its own App to open the pull request, it says why and prints the same per-file advice as
before, for you to add or update those files yourself, through an ordinary branch, pull request and
review on GitHub.

Now follow your install page from [Which install is yours](#which-install-is-yours).

## When something goes wrong

Each installer refuses rather than doing half a job, and says what it refused. A refusal leaves what
was already installed as it was, and you can run the step again once the cause is fixed. Each
heading is the message or symptom you will see, so find yours and read only that part.

### `install-backend: no checkout for library under ~/src`

One of the five repositories is missing from the folder beside `shipwright`. The message names it.
Clone it there and run `stand-up-backend` again. The install looks for all five in the folder that
holds `shipwright`.

### `link-commands: 1 destination(s) hold something this did not put there`

A file already exists in `~/.local/bin` under the name of one of Builder's commands, and the install
will not replace a file it did not make. The message names the file. Move it somewhere else, then
run `stand-up-backend` again. The message names a second cause as well: the files can be the
install's own earlier links, if its deploy folder is now named by a different path. The targets the
message lists say which, and moving them aside fixes that case too.

### `link-commands: ~/.local/bin is NOT on PATH`

The commands are linked but your shell does not look in that folder. Add this line to
`~/.zprofile`, then open a new terminal window:

```
export PATH="$HOME/.local/bin:$PATH"
```

The install also adds a line to `~/.bashrc` (bash) or `~/.zshenv` (zsh) so a command run over ssh,
which never reads `~/.zprofile`, finds `~/.local/bin` too.

### A skill is missing from a session

Two commands link skills. List what each one linked:

```
sh ~/src/shipwright/bin/install-payload --status
python3 ~/src/shipwright/bin/link-commands --status
```

Between them they should show nine: `install-payload` links `new-crew`, `new-subcrew`,
`take-upstream`, `write-bead`, `rollover`, `handoff-pickup` and `handoff-leave`, and `link-commands`
links `write-better` and `talk-better`. The first command's
`live paths` list shows every skill in `~/.claude/skills`, whichever command linked it. If one is
missing, run the command that links it again without `--status`, which puts it back, then start a
new session: a session already running keeps the skills it started with.

### `install-payload: refusing to install a payload with symlinks in it`

The `payload/` folder of your `shipwright` clone's `main` holds a symbolic link, a file that points
at another file. The whole payload is copied into the install, and a link there would serve
whatever it points at on this machine as if Builder had shipped it, so the install refuses and keeps
the version already installed. The lines before the message list each link. Replace each one with
the file it points at, commit, and run `install-payload` again.

### The install says jobs `were started and are not running`

The message names each job and its log. `launchctl print gui/$(id -u)/com.convivy.library` shows a
job's `state`, `pid`, `last exit code` and log path on a single-account install, and `launchctl print
system/com.convivy.library` on a three-account one.

On a three-account install the log belongs to `agents` and its group, which the install adds your account
to. A terminal session you opened before the install does not have that group yet, so `tail` there
answers `Permission denied`; log out and back in, or open a new login session, and it reads the log.

The install checks each job once, straight after starting it, so a job that runs for a moment before
stopping can be missed there. Orient's log can start with `preflight FAILED,
build.load_docs() cannot reach the Library` from its first seconds, while the Library was still
starting. A later `preflight ok` means it recovered.

### The install stops at `mint_credential.py`, saying `already has a credential`

One of the six credential files in `~/.orient-control`, or the Bosun's in `~/.local/state/library`, is gone, and the Library still has the
credential it matched. The install will not replace a
credential, so it stops and changes nothing. If you have the file, put it back. If not, replace the
credential. The commands below restart Orient with `launchctl`, so they are for a single-account
install; on a three-account install the files are in the `agents` account's home and Orient runs at
system scope. Replace `library-token` with its grant, since a replacement without `--grants` would
lose it:

```
cd ~/.local/deploy/library
LIBRARY_API_TOKENS=~/.local/state/library/api-tokens.json .venv/bin/python mint_credential.py --file agents --name orient --grants registry.read --out ~/.orient-control/library-token --replace
launchctl bootout gui/$(id -u)/com.convivy.orient
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.convivy.orient.plist
```

For `library-client-token`, use `LIBRARY_CLIENT_TOKENS=~/.local/state/library/client-tokens.json`,
`--file clients`, `--name orient` and `--out ~/.orient-control/library-client-token`. Replace
`agent-platform-token` with its grant, since a replacement without `--grants` would lose it, and
with no restart:

```
cd ~/.local/deploy/library
LIBRARY_API_TOKENS=~/.local/state/library/api-tokens.json .venv/bin/python mint_credential.py --file agents --name agent-platform --grants review_record.create --out ~/.orient-control/agent-platform-token --replace
```

Replace `agent-platform-registry-reader-token` the same way, with no restart. It holds the
registry read and the roster read and nothing else, so the command grants `registry.read` and
withholds every agent capability except `roster.read`:

```
cd ~/.local/deploy/library
LIBRARY_API_TOKENS=~/.local/state/library/api-tokens.json .venv/bin/python mint_credential.py --file agents --name agent-platform-registry-reader --kind agent --grants registry.read --withholds "$(LIBRARY_DB=/nonexistent/placeholder.db .venv/bin/python -c 'import identity; print(",".join(sorted(c for c in identity.ROLE_CAPS["agent"] if c != "roster.read")))')" --out ~/.orient-control/agent-platform-registry-reader-token --replace
```

Replace `agent-platform-registry-writer-token` the same way. It takes `--kind registrar` in place of a grant, and needs no restart:

```
cd ~/.local/deploy/library
LIBRARY_API_TOKENS=~/.local/state/library/api-tokens.json .venv/bin/python mint_credential.py --file agents --name agent-platform-registry-writer --kind registrar --out ~/.orient-control/agent-platform-registry-writer-token --replace
```

For `deck-library-token`, use the same `LIBRARY_CLIENT_TOKENS`, `--file clients`, `--name deck` and
`--out ~/.orient-control/deck-library-token`, with no restart. An install from before 0.7.0 that
holds a `deck` credential and no file stops here when it moves to 0.7.0, and its message prints this
command.

The seventh credential, the Bosun's, lives at `~/.local/state/library/bosun-client-token`; replace
it with
`--file clients --name bosun --holds-reserved= --out ~/.local/state/library/bosun-client-token`
and the same `LIBRARY_CLIENT_TOKENS`, with no restart. `--holds-reserved=` is left empty on purpose,
as the install leaves it: the Bosun acts for no person, so it holds none of the capabilities
reserved for one, such as approving. When the command finishes, the old token no longer works.

If the command is interrupted, the old token can be left in a backup beside the credential file,
such as `~/.orient-control/agent-platform-token.mint-backup`, and it still works. The next run refuses with
`a stale backup already exists`. Move the backup aside, for example by adding the date to its name,
and run the command again. Delete it only once the new credential works, since it may hold the only
copy of a working token.

**A crew's own `ops-<crew>-token`, `ops-co-<crew>-token` or `ops-run-<crew>-token` refuses the same
way, with the store already holding a credential of that name and no file to show for it.** Run
`mint-crew-ops-credentials` again rather than minting by hand: it reports each of the three this way
and prints the exact `--replace` command for each one it cannot complete, naming the crew, the file,
and the grant or the capabilities it withholds.

### A crew registered after the install has no ops credentials

This is specific to an install where the Library runs as its own account (`sudo
bin/provision-accounts --shape two` or `--shape three`). There, `new-crew`'s own `mint-crew-ops-credentials` call
fails right after registering the crew, refusing on the database not existing or not opening: that
database belongs to the Library's own account, and a crew's session, which is what runs
`mint-crew-ops-credentials` there, is a different account and cannot open it.

Run this instead, as root, from the root-owned tree `install-privileged` extracted — never the
operator's own checkout. Each commit installed is extracted into its own tree, named
`/opt/builder/src/shipwright@<that commit>`, and an update that has run `install-privileged`
again can leave more than one such tree in place, so find the one root actually runs by reading
`/opt/builder/src/installed`, which names the commit, rather than listing the directory:

```bash
grep '^shipwright ' /opt/builder/src/installed
```

It prints one line, `shipwright <commit>`. Then run `deliver-library-credentials` from the tree at
that commit, with the absolute interpreter root runs it with, `/opt/homebrew/bin/python3.11`:

```bash
sudo /opt/homebrew/bin/python3.11 -I /opt/builder/src/shipwright@<the commit named above>/bin/deliver-library-credentials
```

It mints the new crew's three ops credentials as the Library's own account — where the crew's
session cannot — and delivers it to `agents` in the same step. It then also gives the crew a
default read scope, the same way a fresh install does (see the next section) — one command
does both, so there is nothing else to remember for a newly registered crew. To confirm, as the
crew's own session, check the three files directly rather than running `mint-crew-ops-credentials`
again: its `main()` reads the Library's own database before it looks at any file, so it refuses
again for the same reason it did the first time.

```bash
for f in ops ops-co ops-run; do test -s ~/.orient-control/$f-<crew>-token && echo "$f present" || echo "$f missing"; done
```

The operator can confirm the same thing, still as root, by adding `--check` to the command
above; it reports what is still undelivered and changes nothing.

### A crew reads no documents at all until it has a read scope

The Library answers a crew's own read with nothing — not a refusal, just an empty result —
until that crew has a stored read scope. `bin/seed-read-scopes` is what gives every registered
crew its default: `library`, `steward` and `bosun` read the whole corpus; every other crew reads
its own project (read from the Reference Room) plus `platform`, `engineering-practice` and
`knowledge`. A crew that already has a scope keeps it — this only ever fills in a crew that has
none yet.

**How much a scope protects depends on the install.** On the two-account and three-account installs
only an administrator can change one, so it keeps a crew to the documents you allow it. On the
single-account install a scope is a default, and it does not keep one crew's documents from another:
every session runs as your account and can read the credential that changes it.

This runs on its own, with nothing for the operator to do: once as part of every install and
update, right after the knowledge index is rebuilt. On an install where the Library runs as its
own account, it also runs again every time `deliver-library-credentials` runs by hand, which is the single command a newly
registered crew already needs for its ops credentials (the section above).

**On the single-account shape**, `seed-read-scopes --shape single` runs the same way, as the
operator, never as root — part of every install and update, and by hand for a crew registered
since the last one, from the operator's own checkout:

```bash
python3 ~/src/shipwright/bin/seed-read-scopes --shape single
```

The operator can widen a crew's scope at any time. On an install where the Library runs as its
own account, as root:

```bash
sudo "$(command -v agentctl)" crew-scope <crew> --projects a,b
```

`"$(command -v agentctl)"` resolves the command's own path before `sudo` runs it: a bare `sudo
agentctl` fails with "command not found", because `sudo` resets `PATH` to a fixed list that
never includes where `agentctl` is actually linked. Pass `--all` for the whole corpus or
`--clear` to remove the scope entirely; either refuses the same way without root. On the
single-account shape, the same three choices are `seed-read-scopes --shape single --set <crew>`
with `--projects a,b`, `--all` or `--clear`, as the operator, never as root.

If the Library refuses a scope, the command names the crew and the project on screen and goes on to
the next crew. Correct the project in that crew's registration, then run `seed-read-scopes` again.
On an install where the Library runs as its own account, run it from the root-owned tree named in
`/opt/builder/src/installed`, as with `deliver-library-credentials` above:

```bash
sudo /opt/homebrew/bin/python3.11 -I /opt/builder/src/shipwright@<the commit named above>/bin/seed-read-scopes --shape three
```

Pass `--shape two` on a two-account install. On the single-account shape, run the command shown
above again. Either way, the next update also runs it.

### `claude mcp list` shows `kb` and `ops` as connected, and their tools fail

`Connected` means only that the two tool servers started. These are the programs that give
Claude Code its `kb` tools, for the Reference Room, and its `ops` tools, for the work queue. The
`ops` tools need a per-crew file, which `co` and `agentctl` each point at a different name for the
same crew — `ops-co-<crew>-token` in `~/.orient-control` for a crew's own session,
`ops-<crew>-token` there for a run dispatched into it. If the `ops` tools refuse to connect, run
`mint-crew-ops-credentials` to mint whichever of the two is missing; it changes nothing that is
already there.

## Where to go next

- **[After the install](after-installing.md)** shows what the install put where and takes you to the steward.
- **[Getting started](getting-started.md)** describes a first week with the steward.
- **[How Builder works](how-builder-works.md)** explains the parts the install put in place.
- **[Backing up off-site](backing-up-off-site.md)** sends your backups, encrypted, to cloud storage
  you control.
- **[The glossary](glossary.md)** explains each word Builder uses.

Last, read [What does not work yet](install-status.md), which lists what Builder cannot
do yet.
