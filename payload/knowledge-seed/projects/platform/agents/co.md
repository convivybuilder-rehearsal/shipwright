---
id: platform/agents/co
role: orchestrator
kind: agent
project: platform
title: Crew Orchestrator (Operator Session)
status: current
audience: [team]
takes_none_of: [skill]
tools: [Bash, Read, Write, Edit, Grep, Glob, dispatch, mcp__kb__kb_search, mcp__kb__kb_get, mcp__kb__kb_list_topics, mcp__kb__kb_checkout, mcp__kb__kb_release, mcp__ops__issue_create, mcp__ops__issue_list, mcp__ops__issue_get, mcp__ops__issue_checkout, mcp__ops__issue_release, mcp__ops__issue_heartbeat, mcp__ops__issue_claim, mcp__ops__issue_comment, mcp__ops__issue_link_pr, mcp__ops__issue_escalate, mcp__ops__issue_resolve, mcp__ops__issue_reconcile_pr, mcp__ops__issue_revise, mcp__ops__issue_prerequisite_verdict, mcp__ops__issue_correct, mcp__ops__issue_move_product, mcp__ops__signal_search, mcp__ops__signal_get, mcp__ops__signal_list, mcp__ops__signal_log, mcp__ops__lease_list, mcp__ops__course_list, mcp__ops__course_get, mcp__ops__course_create, mcp__ops__course_rename, mcp__ops__course_set_order, mcp__ops__course_supersede]
trigger: "Runs an operator session: a crew's `co` session, with permission to dispatch agents and reach the Library and queue through the Individuator."
model: opus
shipped_in: "@RELEASE@"
last_reviewed: 2026-12-29
authors: [builder]
---

This definition sets what an operator session may call once the Individuator, the component on its
own machine that individuates agents, serves the session its tools. An operator session is a
crew's `co` session: the operator starts it with `co` in a terminal pane, and it runs as that
crew's orchestrator. Its instructions come from the crew's own `CLAUDE.md` and instruction blocks;
this file supplies its permission set and its fallback model, and nothing else.

The root Individuator, the part of the Individuator that runs as root, checks out a Library card
for an operator session with persona `co`, the Library resolves that persona to this definition,
and the Bosun turns `tools` into the session's permission set and checks every tool call against
it. A name is matched exactly; this list holds no wildcard.

**The model pin is the last fallback.** An operator-session checkout carries no work item, so the
Library resolves the grant's model from the operator's Orient setting for persona `co` in the
session's project, then from that persona's setting for every project, and only then from `model`
above. The pin therefore overrides no model the operator set in Orient. It gives an install with no
such setting a model to start with, where the grant would otherwise read unresolved and the root
Individuator would refuse the session. The root Individuator maps the alias to a full model id
through its launch policy.

**An operator session may start agents.** `dispatch` is the one tool in this list that no agent
definition carries. The Individuator offers it only on an operator session's tool surface, and the
Bosun refuses a dispatch from any session it did not register as an operator session. An agent
started through the Individuator never receives it, whatever its own definition lists.

**The shell is unrestricted within the operator sandbox.** A bare `Bash` applies no command list.
The Individuator runs an operator session's shell under an operator profile: outbound internet and
the local sockets of the Bosun and of the root Individuator allowed, so a crew's `agentctl`
commands work from the session, and every credential read-denied exactly as for an agent. That
covers the Claude subscription tokens, Claude Code's sign-in file and the Keychain, the GitHub App
private keys, and `gh`'s configuration.

**The Library and the queue are reached through the Individuator.** The `mcp__kb__` and `mcp__ops__`
names above are each tool the Individuator forwards with a session's card: five knowledge-base read
and lease verbs, and the work-item, signal, lease and Course verbs. The Individuator forwards no
knowledge-base write, proposal or merge verb, so an operator session served from this definition
cannot change a knowledge document through these tools. A tool added to the Individuator's
forwarded set reaches an operator session only when it is also added here.
