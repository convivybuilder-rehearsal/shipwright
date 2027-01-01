# Supported setups

This page lists the setups Builder 1.0 supports. A setup is supported when a newcomer holding only
these pages can go from an empty machine to a crew whose session produces working code, and when the
updater and the uninstaller have both been run on it. Builder 1.0 does not ship until that is true of
every setup below. [What does not work yet](install-status.md) lists what has not
yet been run on each.

## The machines

Builder supports two layouts: one Mac running everything, or a server that runs the sessions paired
with a laptop you work from.
[Installing Builder](installing.md#one-mac-or-a-server-and-a-laptop-to-work-from) covers both and
says why Builder recommends the second.

**The Mac that runs the sessions, whether it is the only Mac or the server in a two-Mac layout,
runs macOS 26 on Apple silicon.**

**A separate laptop is any Mac running macOS 14 or later.** It runs Deck, the app you work from,
and reaches the server over SSH, a standard way to open a terminal on another machine. On one Mac,
Deck runs on that same Mac instead and reaches it over SSH the same way.

## The four setups

Builder installs on the server in one of three shapes, and the shape is the number of accounts on
the server that Builder uses, your own included. An account is a user on the machine, with its own
home folder and its own files. [One account vs. multiple accounts on the
server](accounts-on-the-server.md) explains what each shape keeps apart.

- **The single-account install** runs Builder as your own account.
- **The two-account install** runs Builder as an `agents` account beside yours, so the agents cannot
  read what your account holds.
- **The three-account install** adds a `reviewers` account, so the agents that review a change run
  apart from the agents that wrote it.

Creating an account takes the machine's administrator password, so which shapes you can install
depends on whether you have it:

| Your access on the server | Shapes supported |
|---|---|
| No administrator password | single-account |
| The administrator password | single-account, two-account, three-account |

That makes four setups in all, and each works on either layout: from Deck on the same Mac, or from
Deck on a separate laptop.

**The two-account and three-account installs also need the adopter organisation on GitHub Team or
higher.** Both set up their merge rule as a ruleset across the whole organisation, and GitHub
restricts an organisation-level ruleset to a paid plan. [What you
need](what-you-need.md#a-github-account) says why, and the single-account install is the one to run
if you do not use GitHub heavily enough to justify a Team plan.

**More than one company or household sharing a server needs its knowledge repository on GitHub.**
A local knowledge repository, the install's own default, works for one; sharing a server with a
second company or household needs its origin pointed at a repository on GitHub first, and the
install refuses to add one otherwise.

**On the two-account and three-account installs, a person cannot save a document from Orient yet
while the knowledge repository is local.** Orient runs in its own account there, and its save route
needs the Library's GitHub App, which a local knowledge repository has no use for. [One account vs.
multiple accounts on the server](accounts-on-the-server.md) says more about both limits.

## Anything else

Builder's installer accepts other versions of macOS, and they may work. They are
not on this list because nobody has rehearsed them, so a problem found there is one nobody has seen
before.

## Where to go next

- **[What you need](what-you-need.md)** lists what has to exist before you begin.
- **[Installing Builder](installing.md)** walks through the install.
- **[What does not work yet](install-status.md)** lists what the current release
  cannot do yet on these setups.
