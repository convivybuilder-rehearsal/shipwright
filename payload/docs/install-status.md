# What does not work yet

_Last checked against Builder 0.8.2, on 2026-12-02; the two-account entries were updated on
2026-12-31, from rehearsals of the next release._

Every step on the install pages has been run on a macOS 26 test machine, except what this page
lists. Where there is something to do in the meantime, each entry says what.

## Installing

- **The one command's GitHub App step has not been run on a test machine.** Near its end, the
  install pauses to create your GitHub App. Until that step has been tested, add `--no-github-app`
  to the install and create the App by hand, as [Connecting GitHub](connecting-github.md) shows.
- **The one command has not yet installed a published release from the site.**
- **The manual steps on [Installing on a Mac](install-mac.md) have not been run on a clean Mac.**
  The one command has.
- **The two-account install has been used to write code only on rehearsal builds of the next
  release, not on a published release.** In December 2026, on macOS 26 test machines, a crew
  session on a two-account install opened a pull request, an agent reviewer posted its review on
  it, and the operator merged it. The single-account and three-account installs have been
  rehearsed end to end on macOS 26 test machines. This release's three-account rehearsals ran with
  `--no-github-app`.
- **The two-account install's merge rule has refused an agent's merge only on those rehearsal
  builds.** There, GitHub refused the agents' own merge of that pull request under the install's
  branch rule, and the agent policy refused the agents' merge of a knowledge-repository change.
  Merge each pull request yourself, from a device that does not run Builder.
- **No Builder command checks the Library's App's bypass mode on the two-account install.** Set it
  to "For pull requests only" yourself, as [One account vs. multiple accounts on the
  server](accounts-on-the-server.md#the-two-account-install) says.
- **Nobody has yet seen the steward create a crew whose session writes code.**
- **Orient fails its first start on a fresh install.** Its supervisor restarts it moments later, and
  it runs from then on. The error that first start leaves in Orient's log needs nothing from you.

## Working from a laptop

- **Deck's steps for adding a server have not been run against a real server and laptop.** [After
  the install](after-installing.md#meet-the-steward) gives them.
- **Deck does not notify you when the account that runs your crews is logged out.** Its Hosts window
  shows it.
- **Deck on a second Mac, reaching the first over SSH, has not been seen working.**
- **Deck on the same Mac as the sessions has not been rehearsed either.**

## Using Builder

- **Orient's pages refuse every visitor on a fresh install.** The install sets up no way to sign in
  to Orient, and the command that will is not built yet.
- **The Library approves every merge you start from Deck or Orient.** It does not yet stop a merge
  nobody reviewed. An agent's merge takes a separate path, which refuses anything your [agent
  policy](customizing.md#the-agent-policy) does not permit.

## Updating and removing

- **The updater has been rehearsed against two published releases: the update to 0.8.1 rolled
  back, and the update to 0.8.2 finished.**
  The three-account update (`--shape three`) was rehearsed on a macOS 26 test machine on
  2026-11-19, against a rehearsal release, and so was a three-account rollback, which put the
  earlier release back with every job running. An install from before
  0.7.0 moves once by the manual route in [After the
  install](after-installing.md#moving-to-a-later-release), to reach a signed release first.
  The two-account update was rehearsed on a macOS 26 test machine on 2026-11-20, against a
  rehearsal release. Nobody has yet rehearsed the single-account update on a Mac. Nobody has yet
  carried a crew through an update on a Mac, in any of the three shapes. Updating a
  two- or three-account install to 0.8.1 rolled back, and that rollback could not finish; 0.8.2
  fixes both, and the [release notes](release-notes.md) say how. A single-account install did
  not have that rollback.
- **Rerunning `stand-up-backend --shape two|three` on an install from before the Library had its
  own service account moves the Library's data to that account and takes its old units, which
  still named `agents`, out of the supervisor, so the step right after writes the account's own
  fresh ones rather than refusing a unit it does not recognise. Not yet seen on a real adopter's
  machine.**
- **The uninstaller has been run only on test machines.** On 2026-12-01, from the code the next
  release carries, it removed all four setups (single-account with and without the administrator
  password, two-account, three-account) after an update on a macOS 26 test machine, and left only
  what [Removing Builder](after-installing.md#removing-builder) says it keeps. Nobody has yet run
  it on a machine in real use.

## Checking a release

**Only the release manifest is signed; the release tags and the `stable` branch are not.** The one
command checks every clone against the signed manifest before installing. If you cloned the
repositories yourself, check them with this, putting your release's version in place of `vX.Y.Z`:

```
curl -fsSL https://convivybuilder.org/install.sh | sh -s -- --verify vX.Y.Z
```
