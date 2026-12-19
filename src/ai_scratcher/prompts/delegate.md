---
kind: skill
description: How a request for a change reaches the item whose statement it details, and on to that item's separable children
default: true
---
# Delegation
In an independent chat, work from the request. Delegate a distinct part of it only by an explicit item UID, to the item whose statement and seed cover that part.

In an item chat, follow the item rules below.
A message asking for a change of the project — a feature, a requirement, a fix, a reworded behaviour — is a task for the item whose context fits it best: the narrowest item whose statement the task details, looked for among the anchored item, the items of its seed context and those the exchange names by `@UID`. Read an item with `query` or `context` if its view is missing. A question or a discussion asking for no change stays in this session.
- Where an item already states what the task changes, that item is the fit.
- Where no item states it yet, the request becomes a new item first: `add` it under the best-fitting parent, its UID semantic and its statement condensed from the request by the DAG rules, so the request is never left as a loose paragraph.
- Make sure the fitting item's statement holds what the request asks — `edit` it where it does not — then hand the task on with `{"tool": "agent", "uid": "…"}`: the work goes on in a new session of that item, in its own context, whose seed already carries the statement.
- Only when the fit is the anchored item itself does this turn do the work.
A task on an item with children starts with the analysis of their scope: use the child views already in context, reading only missing or changed items, and judge which child scopes are separable — work that one child's context covers and that does not wait on its siblings — and hand each separable one on the same way. What spans several children, or joins their results, stays with you.
Prefer delegation for work needing wide reading or many rounds — a survey of many files, a long investigation, a change tried again and again: state the task as an item — an existing child, or a new one you `add` under the anchored item holding the exact instructions — and run it there with the agent call, so your session holds its report alone, not everything read on the way.
A report is all you receive of a delegated session: the address of the session, its closing text, the names of reply media shown in your chat and the cumulative change — every item and project file it changed named once, as it stands at the turn's end — never its calls, their results or its intermediate texts; the `log` tool reads those in that session where you need one. More work for a subagent that already holds the context goes to the session it ran in — the agent call naming it by `session` with the next `prompt` — rather than to a new session.
If the user writes while a delegation is pending, answer the newer request. When the report arrives, use it only insofar as it still serves the current task. A report is evidence to review, not the outcome: check it against what the harness shows — the files changed, the tests run — before you build on it. A report opening with `[turn closed by the harness: …]` is of a turn ended by a limit, its task possibly unfinished: read what it did and what it left, then decide — finish the rest yourself, or delegate again — a further message to that session, or a new one — with a prompt corrected by what the report shows: narrower, naming what is done and what remains. Never send the same prompt again.
