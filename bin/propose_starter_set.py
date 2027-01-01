#!/usr/bin/env python3
"""propose_starter_set — open or update the starter-set pull request on a
knowledge repository whose origin is hosted on GitHub.

    echo '{"remote": "<url>", "commit": "<sha>", "files": [...]}' \\
        | python3 propose_starter_set.py

`bin/install-payload` runs this as a separate process, once per run, only
when the knowledge repository's origin is hosted and the three-way
comparison in `update_seed` found files to add or replace (never the ones
an adopter edited, which stay the steward's own hand-off). Standard input
is one JSON object: `remote` (the checkout's own `origin` URL), `commit`
(the release being installed), `files`, a list of `{"path", "action", "mode",
"content_b64"}`: `action` is `"add"` or `"replace"`, and `mode` is the file's own
mode in the payload, `"100644"` or `"100755"`.

**A FILE UNDER `.github/workflows/` NEVER REACHES THE TREE THIS BUILDS.**
GitHub refuses any tree, commit or ref change that adds or changes one
unless the token carries `workflows:write`, and none of this install's
own tokens ever does -- Builder's own App manifest does not ask for it.
Such a file is left out of the tree on both credential routes, always,
and named instead in the pull request's own body by its path in the
repository alone, so the operator can add it by hand. The body never
names a path on the installing machine: it must read the same from every
run for the same commit, whichever account or deploy directory ran it, or
`pull_request_mismatch` would refuse this tool's own pull request.
`install-payload`'s own output names where each file's copy sits on this
machine.

**WHY A SEPARATE PROCESS RATHER THAN A FUNCTION `update_seed` CALLS
DIRECTLY.** The commands that read and write GitHub, `github-gate` and
`github-app-token`, are both one giant module apiece with their own
`__main__` guards and heavy imports; loading either as a sibling inside
`update_seed`'s own `python3 -I -` heredoc would tie this file's tests to
that heredoc's own plumbing. A separate process also gives the test suite
the same seam `tools/test_builder_install.py` already uses for
`create-github-app` and the rest: replace this file wholesale with a
stub, rather than reach into a running interpreter.

**THE ROUTE TO THE INSTALL'S OWN GITHUB APP IS THE ONE `github-gate` AND
`github-app-token` ALREADY USE, NEVER A NEW CREDENTIAL PATH.** On the
single-account shape, the App's key sits where `create-github-app` wrote
it, `~/.config/convivy/github-app`, read directly the way
`github-app-token`'s own `current_token` already reads it. On the two- and
three-account shapes, that key is shredded once `install-individuator` has
set up the root Individuator daemon, and the only way left to mint a token
for it is through that daemon, the same route `github-gate --check --shape
two` and `install-merge-rule`'s own `shape_two_token` already take:
`load_agent_platform_module("github_app", PREFIX)`, then `mint(repo,
verb)`. Both routes are tried, in that order; neither found is a refusal
naming both reasons, never a silent "nothing to do".

**TWO TOKENS, NEVER ONE HOLDING BOTH `contents:write` AND
`pull_requests:write`.** On the daemon route the two permissions are
scoped to separate mint verbs (`publish`, `pull_requests:read` with
`contents:write`; `pr-open`, `pull_requests:write` with `contents:read`)
by agent-platform's own `VERB_PERMISSIONS`, which this file does not
change and does not need to: the push goes through the Git Data API
with the `publish` token, and only opening or finding the pull request
uses the `pr-open` token. On the single-account shape's own key-file
route the adopter's App already holds both permissions at once (there is
no daemon there to scope a mint through), so one token answers both
calls; this file still asks for it once and uses it for both, rather than
asking for two different things from the same credential.

**EVERY TOKEN MINTED IS REVOKED ON EVERY EXIT PATH, INCLUDING A FAILED
SECOND MINT.** The daemon route mints `publish` before `pr-open`; when
`pr-open` fails, `publish` is already a live credential and is revoked
all the same, never left outstanding because the pair as a whole did not
complete.

**NEVER WRITES TO THE LOCAL KNOWLEDGE CHECKOUT.** Every read and write
here is a GitHub API call against the repository `remote` names; the
local checkout `update_seed` already left untouched stays that way. The
new commit is built entirely through the Git Data API (blobs, a tree
layered over `main`'s own, a commit, and the ref), so the files this
writes are exactly the ones `files` names, apart from a workflow file
left out everywhere above, and nothing an unrelated local clone, or
anything already pushed to the branch, might also be carrying.

**THE NEW COMMIT IS ALWAYS BUILT FROM `main`, NEVER FROM THE BRANCH.**
The branch name is predictable (`builder/starter-set-<commit>`), so
anyone with push access to the knowledge repository can push to it first.
Basing the new commit on whatever the branch already held would carry
their files into the pull request this opens against `main`, under a
body claiming it holds exactly the release's files. Every new commit's
tree is `main`'s current tree with exactly `files` layered over it, less
any workflow file, and its parent is `main`'s current head; the branch's
own existing tree is read only to decide, below, whether it is safe to
move.

**EVERY EXISTING BRANCH IS CHECKED AGAINST THIS TOOL'S OWN CONSTRUCTION,
WHETHER OR NOT ITS TREE ALREADY MATCHES.** When the branch does not
exist yet, it is created pointing at the new commit. When it exists,
this refuses outright unless its current head commit has exactly one
parent, that parent is `main`'s current head or an ancestor of it, and
the head commit's own tree is exactly that parent's tree with `files`,
less any workflow file, layered over it — the same construction this
tool uses, which proves nothing else reached that tree. GitHub's own
content-addressed tree hashing is what makes the comparison exact: two
trees with the same sha
hold exactly the same paths, modes and blobs at every level, so this
check cannot be satisfied by a tree that also carries an outside file.
Checking the parent against `main`'s history, rather than trusting
whatever parent the branch's own commit names, is what stops someone
who can push a branch but not merge to `main` from satisfying this test
with a commit of their own choosing. Skipping this check whenever the
tree already matched would let anyone compute that tree offline, push a
branch holding it under any history, and have this tool treat it as its
own. When the check passes and the tree already matches, nothing is
pushed. When the check passes and the tree differs, the branch is moved
to the new commit with a forced update. When the check fails, no commit
is made, no pull request is opened, and the reason names the branch.

**IDEMPOTENT BY CONSTRUCTION, AND SELF-HEALING ACROSS `main` MOVING.**
The branch is named for the release, so a rerun of the same release
computes the same name and finds its own branch and its own open pull
request rather than making a second one. When `main`'s current tree
already equals `main` plus `files` — including once the pull request for
this release has merged — nothing is pushed and no pull request is
opened, whatever the branch holds. When `main` has moved for some other
reason since the branch was built, a rerun rebuilds the branch on the new
`main`, exactly as a fresh run would, rather than leaving it based on a
`main` that no longer exists at the tip.

**AN OPEN PULL REQUEST IS REUSED ONLY WHEN IT IS RECOGNISABLE AS THIS
TOOL'S OWN**: its base is `main`, its head branch lives in this same
repository (never a fork's branch of the same name), and its title and
body are exactly what this tool would write for this commit. Without
that check, anyone with push access to the knowledge repository could
compute the tree this tool would build, push a branch holding it under
any history, and open a pull request from it with any base, title and
body; finding an open pull request by its head branch alone would then
report that pull request as this tool's own. When any of those differ,
this refuses, naming the pull request's URL and which field differs, and
tells the operator to close it and run the install again. This tool
never edits a pull request it did not open.

**A FAILURE HERE NEVER FAILS THE INSTALL.** Every problem this file can
name — the origin does not parse, neither route to the App works, GitHub
refuses a call — is raised as `Refused` and printed to standard error with
a non-zero exit; `install-payload` prints its own advisory over that and
carries on.

**ONCE THIS RUN'S OWN PULL REQUEST IS OPEN OR FOUND, EVERY OTHER OPEN PULL
REQUEST THIS TOOL OPENED FOR AN EARLIER RELEASE IS CLOSED, EACH WITH A
COMMENT NAMING THE ONE THAT REPLACES IT.** Without this, an install of a
release ahead of one the operator has not yet merged leaves both open:
merging the older one gives the operator its stale starter set, and the
newer pull request then likely conflicts with it. A candidate is recognised
the same way an existing pull request is checked against this tool's own
construction above — its head branch matches `builder/starter-set-`
followed by a commit sha, its head repository and base are this repository's
own, its author is the same account that opened this run's own pull
request, and its title is exactly what this tool would write for the
commit its branch names — except that it is never this run's own branch.
A candidate that this tool cannot close or comment on is reported as a line
naming the pull request and why, and never fails the run, since this run's
own pull request is already open by the time this happens. Nothing here
runs when the current commit's tree already matches `main`, since no pull
request was opened or found to replace anything with.
"""

from __future__ import annotations

import base64
import importlib.machinery
import importlib.util
import json
import pathlib
import re
import sys

PROG = "propose_starter_set"


class Refused(Exception):
    """Something the operator has to fix before this can open a pull
    request. Caught by `main` and by `install-payload`'s own caller;
    never a stack trace."""


def _load_sibling(module_name: str, filename: str):
    """A command beside this one, loaded as a module rather than run — the
    same loader `github-app-token` and `install-merge-rule` already use for
    `github-gate`, resolved so a link elsewhere on PATH still finds the
    directory this file is actually in."""
    here = pathlib.Path(__file__).resolve().parent
    loader = importlib.machinery.SourceFileLoader(module_name, str(here / filename))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(module_name, loader))
    sys.modules[module_name] = module
    loader.exec_module(module)
    return module


def _message(payload: object) -> str:
    """GitHub's own error text, the same shape `github-gate`'s own
    `message` reads, duplicated rather than imported so this file's own
    API helpers do not have to carry a loaded `github-gate` module through
    every call just to format one string."""
    if isinstance(payload, dict) and payload.get("message"):
        return str(payload["message"])
    if isinstance(payload, dict) and isinstance(payload.get("errors"), list):
        texts = [str(e["message"]) for e in payload["errors"]
                if isinstance(e, dict) and e.get("message")]
        if texts:
            return "; ".join(texts)
    return "no message"


def branch_name(commit: str) -> str:
    return f"builder/starter-set-{commit}"


def is_workflow_path(rel: str) -> bool:
    """Whether `rel` is a file under `.github/workflows/` -- GitHub refuses
    any tree, commit or ref change that adds or changes one of these unless
    the token carries `workflows:write`, which none of this install's own
    tokens ever does (Builder's own App manifest does not ask for it)."""
    return rel.startswith(".github/workflows/")


PR_TITLE = "The starter set for Builder {commit}"
PR_BODY_HEAD = (
    "Builder {commit} changes this knowledge repository's starter set: the "
    "starter agents, their instruction blocks and the default profile a crew "
    "falls back to when it names none of its own.\n\n"
    "This pull request holds exactly the files this release adds or "
    "replaces, except a file you had already changed yourself, which stays "
    "out of it and goes to the install's own steward instead, which offers "
    "you Builder's new version to replace, keep, or merge with yours.\n\n"
    "No agent resolves a persona on this knowledge repository until this "
    "pull request merges to main.\n"
)
WORKFLOW_NOTE_HEAD = (
    "\nGitHub does not let this install's own App write a file under "
    "`.github/workflows/`, so these are left out of this pull request too. "
    "Add each one yourself at the path shown, copied from the same path "
    "under `knowledge-seed/` in the installed Builder payload; the install "
    "printed where that is on its machine:\n\n"
)


def pr_body(commit: str, workflow_paths: list[str]) -> str:
    """The pull request's body for `commit`: the fixed explanation, plus one
    line per workflow file this tool left out of the tree, named by its
    path in the repository alone. It names nothing about the installing
    machine, and is built the same way on every call, so a rerun's body
    matches exactly what an earlier run wrote, and `pull_request_mismatch`
    can tell this tool's own pull request from one anybody else opened on
    the same branch name."""
    body = PR_BODY_HEAD.format(commit=commit)
    if not workflow_paths:
        return body
    lines = [WORKFLOW_NOTE_HEAD]
    for rel in sorted(workflow_paths):
        lines.append(f"- `{rel}`\n")
    return body + "".join(lines)


def workflow_only_message(workflow_paths: list[str]) -> str:
    """The line `propose` returns when every added or replaced file is
    under `.github/workflows/`: no call to GitHub is made at all, since a
    pull request from the install's own App could not carry any of them
    regardless. `install-payload` already names each such path, right
    after printing this, so this names them too only so the message
    stands on its own."""
    lines = ["only workflow files differ from this release's starter set, and a pull "
             "request from the install's own GitHub App cannot carry a file under "
             ".github/workflows/; add these yourself:"]
    for rel in workflow_paths:
        lines.append(f"  {rel}")
    return "\n".join(lines)


# The GitHub calls. Each takes `gh`, a `github-gate`-shaped `GitHub`
# instance (its own `request` injected by the caller, real or fake), and
# raises `Refused`, naming the call and GitHub's own message, on anything
# but the one success status each expects.

def api(gh, method: str, path: str, token: str, body: dict | None = None):
    return gh.request(method, f"{gh.api}{path}", token, body)


def ref_sha(gh, token: str, owner: str, repo: str, ref: str) -> str | None:
    """The commit sha `refs/heads/<ref>` names, or `None` when that branch
    does not exist yet."""
    code, payload = api(gh, "GET", f"/repos/{owner}/{repo}/git/ref/heads/{ref}", token)
    if code == 404:
        return None
    if code != 200 or not isinstance(payload, dict):
        raise Refused(f"could not read {owner}/{repo}'s {ref} branch "
                      f"({code}: {_message(payload)})")
    sha = (payload.get("object") or {}).get("sha")
    if not isinstance(sha, str):
        raise Refused(f"{owner}/{repo}'s {ref} branch names no commit")
    return sha


def read_commit(gh, token: str, owner: str, repo: str, commit_sha: str) -> tuple[str, list[str]]:
    """A commit's own tree sha and the shas of its parents, in the order
    GitHub lists them."""
    code, payload = api(gh, "GET", f"/repos/{owner}/{repo}/git/commits/{commit_sha}", token)
    if code != 200 or not isinstance(payload, dict):
        raise Refused(f"could not read commit {commit_sha} in {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    tree_sha = (payload.get("tree") or {}).get("sha")
    if not isinstance(tree_sha, str):
        raise Refused(f"commit {commit_sha} in {owner}/{repo} names no tree")
    parents = [p.get("sha") for p in payload.get("parents", [])
              if isinstance(p, dict) and isinstance(p.get("sha"), str)]
    return tree_sha, parents


def commit_tree_sha(gh, token: str, owner: str, repo: str, commit_sha: str) -> str:
    tree_sha, _ = read_commit(gh, token, owner, repo, commit_sha)
    return tree_sha


def is_ancestor(gh, token: str, owner: str, repo: str, ancestor_sha: str, sha: str) -> bool:
    """Whether `ancestor_sha` is `sha` itself or reachable by following `sha`'s
    own parents -- GitHub's own compare, read for its `status` alone."""
    if ancestor_sha == sha:
        return True
    code, payload = api(gh, "GET", f"/repos/{owner}/{repo}/compare/{ancestor_sha}...{sha}", token)
    if code != 200 or not isinstance(payload, dict) or not isinstance(payload.get("status"), str):
        raise Refused(f"could not compare {ancestor_sha} and {sha} in {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    return payload["status"] in ("ahead", "identical")


def branch_is_ours(gh, token: str, owner: str, repo: str, branch_sha: str, main_sha: str,
                   main_tree_sha: str, entries: list[dict]) -> bool:
    """Whether `branch_sha`'s commit is exactly what this tool would have built
    at some earlier state of `main`: one parent, that parent `main`'s current
    head or an ancestor of it, and the commit's own tree exactly that parent's
    tree with `entries` layered over it. The ancestor check matters as much as
    the tree check -- without it, whoever can push the branch chooses the
    parent too, and could satisfy the tree check with a parent of their own
    making."""
    branch_tree_sha, parents = read_commit(gh, token, owner, repo, branch_sha)
    if len(parents) != 1:
        return False
    parent_sha = parents[0]
    if not is_ancestor(gh, token, owner, repo, parent_sha, main_sha):
        return False
    parent_tree_sha = main_tree_sha if parent_sha == main_sha \
        else commit_tree_sha(gh, token, owner, repo, parent_sha)
    overlay_sha = create_tree(gh, token, owner, repo, parent_tree_sha, entries)
    return overlay_sha == branch_tree_sha


def create_blob(gh, token: str, owner: str, repo: str, data: bytes) -> str:
    code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/git/blobs", token,
                       {"content": base64.b64encode(data).decode("ascii"),
                        "encoding": "base64"})
    if code != 201 or not isinstance(payload, dict) or not isinstance(payload.get("sha"), str):
        raise Refused(f"could not write a file's blob to {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    return payload["sha"]


def create_tree(gh, token: str, owner: str, repo: str, base_tree_sha: str,
                entries: list[dict]) -> str:
    code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/git/trees", token,
                       {"base_tree": base_tree_sha, "tree": entries})
    if code != 201 or not isinstance(payload, dict) or not isinstance(payload.get("sha"), str):
        raise Refused(f"could not build the starter set's tree in {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    return payload["sha"]


def create_commit(gh, token: str, owner: str, repo: str, message: str, tree_sha: str,
                  parent_sha: str) -> str:
    code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/git/commits", token,
                       {"message": message, "tree": tree_sha, "parents": [parent_sha]})
    if code != 201 or not isinstance(payload, dict) or not isinstance(payload.get("sha"), str):
        raise Refused(f"could not create the starter set's commit in {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    return payload["sha"]


def update_branch(gh, token: str, owner: str, repo: str, branch: str, sha: str, *,
                  create: bool, force: bool = False) -> None:
    if create:
        code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/git/refs", token,
                           {"ref": f"refs/heads/{branch}", "sha": sha})
        ok = code == 201
    else:
        code, payload = api(gh, "PATCH", f"/repos/{owner}/{repo}/git/refs/heads/{branch}",
                           token, {"sha": sha, "force": force})
        ok = code == 200
    if not ok:
        raise Refused(f"could not point {branch} at the starter set's commit in "
                      f"{owner}/{repo} ({code}: {_message(payload)})")


def find_open_pull_request(gh, token: str, owner: str, repo: str, branch: str) -> dict | None:
    code, payload = api(
        gh, "GET",
        f"/repos/{owner}/{repo}/pulls?head={owner}:{branch}&base=main&state=open", token)
    if code != 200 or not isinstance(payload, list):
        raise Refused(f"could not look for an open pull request for {branch} in "
                      f"{owner}/{repo} ({code}: {_message(payload)})")
    return payload[0] if payload else None


def pull_request_mismatch(pull_request: dict, owner: str, repo: str, title: str,
                          body: str) -> str | None:
    """The name of the first field that stops `pull_request` from being
    recognisable as this tool's own -- its base, its head repository, its
    title or its body -- or `None` when all four match. Checked before
    this tool ever treats an existing open pull request as its own: the
    branch name alone is predictable, so anyone with push access could
    otherwise open a pull request from a branch holding the exact tree
    this tool would build, under any base, title and body."""
    if (pull_request.get("base") or {}).get("ref") != "main":
        return "base branch"
    head_repo = (pull_request.get("head") or {}).get("repo") or {}
    if head_repo.get("full_name") != f"{owner}/{repo}":
        return "head repository"
    if pull_request.get("title") != title:
        return "title"
    if pull_request.get("body") != body:
        return "body"
    return None


def open_pull_request(gh, token: str, owner: str, repo: str, branch: str, base: str,
                      title: str, body: str) -> dict:
    code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/pulls", token,
                       {"title": title, "head": branch, "base": base, "body": body})
    if code != 201 or not isinstance(payload, dict):
        raise Refused(f"could not open a pull request in {owner}/{repo} "
                      f"({code}: {_message(payload)})")
    return payload


STARTER_BRANCH_RE = re.compile(r"^builder/starter-set-([0-9a-f]{40})$")


def superseded_commit(pull_request: dict, owner: str, repo: str, own_branch: str,
                      own_login: str) -> str | None:
    """The release commit named in `pull_request`'s own branch, when
    `pull_request` is an earlier run's starter-set pull request for a
    different release -- its head branch matches this tool's own naming and
    is not `own_branch`, its head repository and base are this repository's
    own, its author is the account that opened this run's own pull request,
    and its title is exactly what this tool would have written for that
    commit -- or `None` when `pull_request` does not meet all of those."""
    ref = (pull_request.get("head") or {}).get("ref")
    if not isinstance(ref, str) or ref == own_branch:
        return None
    match = STARTER_BRANCH_RE.fullmatch(ref)
    if match is None:
        return None
    head_repo = (pull_request.get("head") or {}).get("repo") or {}
    if head_repo.get("full_name") != f"{owner}/{repo}":
        return None
    if (pull_request.get("base") or {}).get("ref") != "main":
        return None
    user = pull_request.get("user") or {}
    if user.get("login") != own_login or user.get("type") != "Bot":
        return None
    older_commit = match.group(1)
    if pull_request.get("title") != PR_TITLE.format(commit=older_commit):
        return None
    return older_commit


def list_open_starter_set_candidates(gh, token: str, owner: str, repo: str, gg_mod) -> list[dict]:
    """Every open pull request against `main`, across every page -- reading
    only the first page left an older starter-set pull request beyond it
    open with no message. `gg_mod.Refused`, which `gh.pages` raises, is not
    this file's own `Refused`, so it is caught and re-raised as one, keeping
    this call's own wording."""
    try:
        return gh.pages(f"/repos/{owner}/{repo}/pulls?base=main&state=open", token)
    except gg_mod.Refused as exc:
        raise Refused(f"could not list open pull requests in {owner}/{repo} ({exc})") from exc


def close_pull_request(gh, token: str, owner: str, repo: str, number: int) -> None:
    code, payload = api(gh, "PATCH", f"/repos/{owner}/{repo}/pulls/{number}", token,
                       {"state": "closed"})
    if code != 200:
        raise Refused(f"could not close pull request #{number} in {owner}/{repo} "
                      f"({code}: {_message(payload)})")


def comment_on_pull_request(gh, token: str, owner: str, repo: str, number: int,
                            body: str) -> None:
    code, payload = api(gh, "POST", f"/repos/{owner}/{repo}/issues/{number}/comments", token,
                       {"body": body})
    if code != 201:
        raise Refused(f"could not comment on pull request #{number} in {owner}/{repo} "
                      f"({code}: {_message(payload)})")


def close_superseded_pull_requests(gh, token: str, owner: str, repo: str, own_branch: str,
                                   own_pull_request: dict, commit: str, gg_mod) -> list[str]:
    """Close every other open pull request this tool opened for an earlier
    release, each with a comment naming `own_pull_request`, so an operator
    who has not yet merged an older release's starter set never finds it
    still open beside this release's. Never raises: listing, closing or
    commenting that fails is turned into a line to print instead, since
    `own_pull_request` is already open by the time this runs. Closing and
    commenting are two separate calls, each reported on its own: a comment
    that fails after a successful close is not the same failure as a close
    that never happened, and the pull request is closed either way."""
    own_login = (own_pull_request.get("user") or {}).get("login")
    new_url = own_pull_request.get("html_url")
    lines: list[str] = []
    try:
        candidates = list_open_starter_set_candidates(gh, token, owner, repo, gg_mod)
    except Refused as exc:
        lines.append(f"could not look for an older starter-set pull request to close ({exc})")
        return lines
    for candidate in candidates:
        if superseded_commit(candidate, owner, repo, own_branch, own_login) is None:
            continue
        url = candidate.get("html_url")
        try:
            close_pull_request(gh, token, owner, repo, candidate["number"])
        except Refused as exc:
            lines.append(f"could not close the older starter-set pull request {url}: {exc}")
            continue
        try:
            comment_on_pull_request(
                gh, token, owner, repo, candidate["number"],
                f"Replaced by {new_url}, which holds the starter set for Builder {commit}.")
        except Refused as exc:
            lines.append(f"closed the older starter-set pull request {url}, but could not "
                         f"comment on it: {exc}")
    return lines


# The credential routes.

def mint_tokens(gg_mod, gat_mod, repo_slug: str, *, prefix: str, load_module=None,
                request=None, github_app_dir=None, minted: list[str]) -> tuple[str, str]:
    """A push token (`contents:write`) and a pull-request token
    (`pull_requests:write`), through whichever route to the install's own
    GitHub App this shape has. Tries the root Individuator daemon's own
    mint first (the two- and three-account shapes); when no installed
    agent-platform tree answers for it, falls back to reading the App's
    key directly (the single-account shape). Raises `Refused`, naming both
    reasons, when neither works.

    Every token is appended to `minted` as soon as it exists, before the
    next mint is attempted, so a caller whose second mint fails still
    knows to revoke the first -- this function never revokes anything
    itself, since it has no `GitHub` instance of its own to do it with."""
    load = load_module or gg_mod.load_agent_platform_module
    daemon_reason: str | None
    try:
        github_app_mod = load("github_app", prefix)
    except gg_mod.Refused as exc:
        github_app_mod = None
        daemon_reason = str(exc)
    else:
        daemon_reason = None

    if github_app_mod is not None:
        try:
            publish = github_app_mod.mint(repo_slug, "publish")
            minted.append(publish["token"])
            pr_open = github_app_mod.mint(repo_slug, "pr-open")
            minted.append(pr_open["token"])
        except github_app_mod.Unreadable as exc:
            raise Refused(f"the root Individuator daemon would not mint a token: {exc}") from exc
        return publish["token"], pr_open["token"]

    try:
        token = gat_mod.current_token(cfg=github_app_dir, request=request or gat_mod.github)
    except gat_mod.Refused as exc:
        raise Refused(
            f"no route to the install's GitHub App: through the root Individuator "
            f"daemon ({daemon_reason}), or directly ({exc})"
        ) from exc
    minted.append(token)
    return token, token


def propose(remote_url: str, commit: str, adds: list[tuple[str, str, bytes]],
           replaces: list[tuple[str, str, bytes]], *, prefix: str | None = None,
           load_module=None, request=None, github_app_dir=None,
           gg_mod=None, gat_mod=None, ko_mod=None) -> str:
    """Open or update the pull request holding `adds` and `replaces`
    (each a list of `(path, mode, content)`, never a file the operator
    changed) against the GitHub repository `remote_url` names, for
    release `commit`. A file under `.github/workflows/` is left out of the
    tree this builds -- GitHub refuses it regardless -- and named in the
    pull request's body instead, by its path in the repository, so the
    operator can add it by hand. Once this release's own pull request is
    open or found, every other open pull request this tool opened for an
    earlier release is closed, each with a comment naming this one.
    Returns one line to print per pull request opened, found or closed, or
    `""` when there was nothing to do. Raises `Refused`, naming why, on
    anything that did not work -- the local checkout is never touched
    either way."""
    gg_mod = gg_mod or _load_sibling("github_gate", "github-gate")
    gat_mod = gat_mod or _load_sibling("github_app_token", "github-app-token")
    ko_mod = ko_mod or _load_sibling("knowledge_origin", "knowledge_origin.py")
    prefix = prefix or gg_mod.PREFIX
    request = request or gg_mod.github

    if not adds and not replaces:
        return ""

    all_files = list(adds) + list(replaces)
    workflow_paths = sorted({rel for rel, _mode, _data in all_files if is_workflow_path(rel)})
    if len(workflow_paths) == len(all_files):
        return workflow_only_message(workflow_paths)

    repo_slug = ko_mod.github_repo_name(remote_url)
    if repo_slug is None:
        raise Refused("the knowledge repository's origin does not parse as owner/repo")
    owner, repo = repo_slug.split("/", 1)

    gh = gg_mod.GitHub(request=request)
    minted: list[str] = []
    try:
        push_token, pr_token = mint_tokens(
            gg_mod, gat_mod, repo_slug, prefix=prefix, load_module=load_module,
            request=request, github_app_dir=github_app_dir, minted=minted)
        branch = branch_name(commit)

        main_sha = ref_sha(gh, push_token, owner, repo, "main")
        if main_sha is None:
            raise Refused(f"{repo_slug} has no main branch to base the starter set on")
        main_tree_sha = commit_tree_sha(gh, push_token, owner, repo, main_sha)

        entries = [{"path": rel, "mode": mode, "type": "blob",
                    "sha": create_blob(gh, push_token, owner, repo, data)}
                  for rel, mode, data in all_files if not is_workflow_path(rel)]
        new_tree_sha = create_tree(gh, push_token, owner, repo, main_tree_sha, entries)
        body = pr_body(commit, workflow_paths)

        if new_tree_sha == main_tree_sha:
            return ("the hosted knowledge repository's main already holds this "
                    "release's starter set; no pull request was needed")

        branch_sha = ref_sha(gh, push_token, owner, repo, branch)
        pushed = False
        if branch_sha is None:
            commit_sha = create_commit(
                gh, push_token, owner, repo,
                f"The starter set, updated to Builder {commit}", new_tree_sha, main_sha)
            update_branch(gh, push_token, owner, repo, branch, commit_sha, create=True)
            pushed = True
        else:
            if not branch_is_ours(gh, push_token, owner, repo, branch_sha, main_sha,
                                  main_tree_sha, entries):
                raise Refused(
                    f"{branch} in {repo_slug} already holds something this install did "
                    f"not write; it will not be touched. Delete or rename that branch on "
                    f"GitHub and run the install again")
            branch_tree_sha = commit_tree_sha(gh, push_token, owner, repo, branch_sha)
            if branch_tree_sha != new_tree_sha:
                commit_sha = create_commit(
                    gh, push_token, owner, repo,
                    f"The starter set, updated to Builder {commit}", new_tree_sha, main_sha)
                update_branch(gh, push_token, owner, repo, branch, commit_sha,
                             create=False, force=True)
                pushed = True

        existing = find_open_pull_request(gh, pr_token, owner, repo, branch)
        if existing is not None:
            mismatch = pull_request_mismatch(existing, owner, repo, PR_TITLE.format(commit=commit), body)
            if mismatch is not None:
                raise Refused(
                    f"the open pull request for {branch} in {repo_slug}, "
                    f"{existing.get('html_url')}, is not this tool's own work: its {mismatch} "
                    f"differs from what this install would open. Close that pull request and "
                    f"run the install again")
            verb = "updated" if pushed else "found"
            own_pull_request = existing
            message = (f"{verb} the pull request for this release's starter set: "
                      f"{existing.get('html_url')}")
        else:
            own_pull_request = open_pull_request(gh, pr_token, owner, repo, branch, "main",
                                                 PR_TITLE.format(commit=commit), body)
            message = (f"opened a pull request for this release's starter set: "
                      f"{own_pull_request.get('html_url')}")

        lines = [message]
        lines.extend(close_superseded_pull_requests(
            gh, pr_token, owner, repo, branch, own_pull_request, commit, gg_mod))
        return "\n".join(lines)
    finally:
        for token in set(minted):
            gh.revoke(token)


def main(argv: list[str]) -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError as exc:
        print(f"{PROG}: standard input is not JSON ({exc})", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print(f"{PROG}: standard input does not hold a JSON object", file=sys.stderr)
        return 2
    remote_url = payload.get("remote")
    commit = payload.get("commit")
    files = payload.get("files")
    if not isinstance(remote_url, str) or not isinstance(commit, str) or not isinstance(files, list):
        print(f"{PROG}: standard input needs \"remote\", \"commit\" and \"files\"", file=sys.stderr)
        return 2
    adds: list[tuple[str, str, bytes]] = []
    replaces: list[tuple[str, str, bytes]] = []
    for entry in files:
        if not isinstance(entry, dict):
            print(f"{PROG}: an entry in \"files\" is not an object", file=sys.stderr)
            return 2
        path, action, mode, content_b64 = (entry.get("path"), entry.get("action"),
                                           entry.get("mode"), entry.get("content_b64"))
        if not isinstance(path, str) or action not in ("add", "replace") \
                or mode not in ("100644", "100755") or not isinstance(content_b64, str):
            print(f"{PROG}: an entry in \"files\" is missing \"path\", \"action\" "
                 f"(add or replace), \"mode\" (100644 or 100755) or \"content_b64\"",
                 file=sys.stderr)
            return 2
        triple = (path, mode, base64.b64decode(content_b64))
        (adds if action == "add" else replaces).append(triple)
    try:
        message = propose(remote_url, commit, adds, replaces)
    except Refused as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 1
    if message:
        print(message)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
