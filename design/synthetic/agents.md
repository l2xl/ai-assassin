# Agents

An **agent** manages one conversation for one purpose. Its user is whoever sends the first
message to the model — a person, a tool, the harness or another model.

A **context-bound agent** starts with a seed context drawn from the project DAG and focused
on one item, its **anchor**. An **off-context agent** runs an ordinary chat from a named
library prompt and a request, without a DAG seed or the caller’s transcript.

Either becomes a **subagent** when another chat delegates work to it. The `agent` tool takes
an item `uid` for a context-bound agent or a `name` such as `commit` or `test` for an
off-context agent. Both report back to the caller.

## Off-context agents

The prompt’s file stem supplies the name. The call’s `prompt` supplies the full request.

```yaml
---
kind: agent
description: Commit the uncommitted changes
examples: [commit, commit the changes]
prefill: git-status
tools: [git]
skills: [call_tool, call_tool_structured, call_tool_text]
---
```

- **System prompt.** The agent’s text comes first, then its `skills`, its `tools` and any
  available default tools it did not list, such as read-only grep. Each list keeps the first
  occurrence of each name in order. An omitted list is empty. Only listed skills enter, even
  for default skills, and any `delivery` must match the connection. The harness refuses calls
  outside the resulting tool set.
- **Permissions.** The prompt declares no `modes`. The starting chat must cover both lists
  and can neither extend nor trim them.
- **Startup.** `prefill` selects read-only data for the first request of a new detached session.
  `git-status` supplies the guarded `git status --short` result or its failure, once only.
  It grants no tool, accepts no command and leaves the system prompt unchanged.
- **Routing.** The harness refuses an explicit connection and model unless the pair is listed.
  Without an override, the orchestrator uses the first chat locator for the role that resolves
  in the current inventory. If none resolves, launch is refused.
- **Matching.** The orchestrator uses `examples` to shortlist agents for a message. An agent
  without examples remains callable by name but never enters the shortlist.

The shipped **`commit`** agent uses the guarded Git tool to check status, read staged and
unstaged diffs and commit related changes together. It follows the log’s style with one-line
subjects and no bodies, then checks final status and explains any remaining changes.

The **`test`** agent lists only `syngate_api`. It runs the tree’s `test` call for the item UIDs
in the request and reports failed routines with their output. It has no file edit or shell tool.

## Orchestrator agents

Only the harness invokes an **orchestrator agent** and reads its result to guide a chat.
The exchange stays out of chat history. The `agent` tool never offers these agents to the
chat model or accepts their names.

The shipped `kind: agent` prompts for this role declare a JSON answer `schema` and use no
tools or skills. Both receive fenced data on the originating chat’s connection, model and effort.

- **`match`** sets `agent` to the name of one shortlisted off-context agent that covers the
  whole request, or to `null` for questions and unmatched requests. The harness can use this
  private result to open a visible `commit` chat.
- **`scan`** checks external text and returns the exact span, category and reason for each finding.

An agent’s item specifies what a test can check in its prompt — the tools, skills, schema and
instructions. How a model follows those instructions is outside the item’s scope.
