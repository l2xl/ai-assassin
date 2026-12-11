# Agents

Work that needs no item context — commit the changes, run the tests, search the files, judge a
text — is an **off-context agent**, *agent* for short here: a prompt of the library with
`kind: agent`, beside the skills and the tools.

```
---
kind: agent
description: Commit the uncommitted changes
examples: [commit the changes, commit the changes with message, commit all the changes related to]
tools: [git]
skills: [call_tool, call_tool_structured, call_tool_text]
---
```

- **The prompt is the whole system prompt**, with nothing of a seed context above it.
- **`tools` and `skills`** are the agent's fixed lists: the tools and the skills it has, and no
  others. The chat that starts it never adds to them or takes from them. Tools and skills follow
  the same two steps:
  1. *list* — the names of the key, in its order and each once; an agent without the key has
     none;
  2. *entry* — the prompts of the lists, skills then tools, are added to the system prompt after
     the agent's own text, then the default tools of the offered library the tool list lacks — the
     read-only grep tool. No other prompt enters, a default skill included.

  A call of a tool outside the tool list is refused. A listed skill naming a `delivery` enters
  only on a connection of it, as the prompt library states.
- **`prefill`** selects read-only data for the first request, not a command to execute or a tool the agent can call. `git-status` supplies the guarded `git status --short` result (or its failure) to a new detached session, never again on a follow-up. `model-inventory` supplies the rank verdict's `connections` from the same listing the harness checks its answer against. Neither changes the system prompt.
- **The starting chat covers the lists.** An agent names no `modes` and never runs with less than
  its lists: what the chat that starts it must have, and what happens where it lacks it, is the
  cover of the run in [subagents.md](subagents.md).
- **Connection and model** are not the prompt's: without an explicit setup on the agent call, the
  orchestrator's model ranking gives the agent its model locators, best first, among the models of
  every configured connection, so the same agent is served locally or by a provider.
- **`examples`** are the phrasings the orchestrator's agent match shortlists the agent by; an agent without them is never matched from a message.

The agents shipped (least but not last):

- **commit** — reads `git status` and `git diff` and commits what belongs together under a one-line
  subject in the style of the log, without a body; the guard of the git tool is its limit.
- **test** — `tools: [syngate_api]`: its start message names the item UIDs, and it runs the
  routines bound under each through the tree's `test` call and reports the failed ones with
  their output. Its `tools` list gives it the tree calls and nothing else — no file change, no
  shell.
- **explore** — searches the project files for what the start message asks and reports the places
  found; it changes nothing. It stands in for the search subagents a connector would launch itself.
- **history** — `tools: [log]`: searches the record of every item's chat by words, UIDs and time
  for what the start message asks and reports a summary over the exact turns it rests on, each
  named `@UID turn N, step M`, so the asking chat reads further only where it needs to.

## Verdict agents

An agent whose front matter declares an answer `schema` — and then neither `tools` nor `skills` —
is a **verdict agent**: it is offered no tools, its answer is the JSON of that schema, and the harness reads it — it is never a reply of the
chat. What it is given to judge goes in as fenced data. The orchestrator's judgements are these
agents, each served by the model locators the ranking gives it:

- **match** — which of the shortlisted agents a message asks for, or none;
- **prune** — for every AI text of an ended turn, whether it states something the session lacks;
- **scan** — the findings in external text: each a span, a category and a reason;
- **rank** — for every role of the model services, its model locators best first among the configured connections.

An agent's item states what its prompt holds — its tools, its skills, its schema, what it is told — since
that is what a test can assert; what a model then does with it is not a statement of the tree.
