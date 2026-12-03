# Subagents

Every chat session the harness runs is a **subagent**: the session a user's message begins, the
one a turn delegates, the commit the status popup asks for. There is one way to run a session —
through the harness — and two kinds of session, told apart by their seed context:

| kind | seed context | start message | its session |
|---|---|---|---|
| **context-bound** | the seed context of an item | only what the tree does not hold | a session of that item, `<UID>/<s>` |
| **off-context** | an agent of the prompt library, alone | the request | a session of its own, `<agent>/<s>` |

A **verdict agent** — the judgements the harness runs by itself: match, scan, prune — is called
through the same means as an agent and is no subagent: it has no session and is never shown as a
chat.

## Context-bound subagents

The task of a context-bound subagent is its item's statement and the briefing is the item's seed
context, so its start message stays as short as the tree allows — none at all for a delegation, the
standing instruction to carry out the statement standing in, and bounded where one is given. Work
that no item states yet gets its item first: the delegation skill adds it, with a semantic UID and
the request condensed into its statement, and the subagent is started there — the request thus
enters the session as part of the seed context rather than as a prompt, and stays in the tree
after the session. A delegation always begins a new session of the item and never continues an
open one.

## What a delegation reports

The session that starts a subagent receives its **delegation report** and nothing else
of it: the subagent's closing text — or the error its turn ended with — and its cumulative change,
one line `Changed items: …` and one `Changed files: …`. Every item and project file the turn
changed is named once, as it stands at the turn's end — `added`, `changed` or `removed`: an item
edited five times is one entry, one renamed goes by its new UID with the old one beside it, one
added and removed again leaves nothing — and what a turn the subagent delegated in its own right
changed is part of its change. The files are those its patch and replace calls changed; what a
shell command wrote is not followed. None of the subagent's calls, their results or its
intermediate texts reach the starting session: they stay in the subagent's own session, which the
log tool reads. A background subagent's report, reaching the starting session when it ends, is the
same.

This is what makes delegation the way to keep reading out of a session. The delegation skill tells
a turn to prefer it for work needing wide reading or many rounds: the task is stated as an item —
an existing child, or a new one under the anchored item holding the exact instructions — and run
there by the agent call, so the starting session holds the report alone while everything read on
the way stays in the delegated session.

## Start points

An off-context subagent starts from any of three places, the run being the same:

- **the page** — `⎇ Commit with AI` of the status popup starts the commit agent;
- **the orchestrator** — a message matched to an agent begins that agent's session in place of a
  turn of the session it was typed in;
- **an answer** — `{"tool": "agent", "name": "explore", "prompt": "…"}`, the agent call naming an
  agent instead of an item; its report comes back as an item-bound call's does, `background`
  included.

## Cover of an off-context run

An off-context agent never runs with less than its lists, and its prompt names no `modes`: before
its run the session it is started from must offer every tool and skill the lists name — `git` is not
offered while no work tree is at hand — and have on every permission its tools need: `tree` for
`syngate_api`, `patch` for `patch`, `bash` for `shell`, `websurf` for `websurf`; the other tools
need none. Both starts that run a named agent — the agent call and the orchestrator's match — make
this check before the run; the lists themselves are never cut to what the session has.

- **What the session does not offer forbids the run:** a tool or skill the library at hand lacks, or a
  permission the connection the agent is routed to does not list.
- **A permission the session has off is asked** in that session as the recommendation to switch it
  on: applied at once under the behaviour `auto`, else the starting turn is held until the user
  answers, and a granted one is on for the session from then on.
- **A denial forbids the whole run**, and so does a permission denied before in the conversation:
  it stops before any turn of the agent starts. Once running, a listed tool does what the
  permissions of the starting session let it do.

## Where a subagent shows

A subagent shows as what it is, a session: a context-bound one among the sessions of its item, an
off-context one in a chat tab of its own. The session that started it shows the link alone — an
agent step with its run indicator while it runs and its report once it ends, each opening the
subagent's session — never its messages, steps or transcript. A verdict agent shows as a step of
the harness in the session it serves — what it was asked and what it answered — never as a
message.

## No sessions outside the harness

A connector that could launch sessions of its own is denied the means: the Claude Code connector
runs with its `Agent` and `Task` tools denied in every mode, as it runs with its edit tools denied. The
delegation skill accordingly tells a turn to hand work on through the agent call alone — by item
for work an item states, by name for an agent — and the transcript attachment of observed
subagents has nothing left to attach.
