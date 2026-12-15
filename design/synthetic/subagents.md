# Subagents

An agent is a **subagent** only when another chat delegates work to it through the harness.
It runs in its own session and reports back to the caller.

## Delegating work

An `agent` call with `uid` or `name` starts a new session rather than resuming an open one:

- **Context-bound** (`uid`). The session `<UID>/<s>` appears alongside the item's other sessions.
  Its seed context supplies the task: the item's statement. By default the harness asks the
  subagent to carry it out and report. For ordinary delegation, an optional `prompt` adds up to
  300 characters of detail the tree lacks.
- **Off-context** (`name`). A library agent such as `commit` opens in its own tab, `<agent>/<s>`.
  It runs from its library prompt without item seed context. The caller supplies the full request
  in `prompt`.

If no item states the task, the caller creates one with a semantic UID before delegating by item.
For work requiring wide reading or many rounds, the delegation skill recommends an existing child
or a new child under the anchor with the exact instructions. The reading stays with the child.

Only the caller can use `agent` with `session` to check the child's status, wait for its current
turn (`wait: true`) or send a follow-up `prompt` in the same context.

## Delegation reports

The caller's agent step links to the child's session and shows when it is running. The report
returns the session address, closing text and reply media (or the error), and the turn's
cumulative changes. The chat displays the media; the model gets their names. Calls, tool results
and intermediate text stay in the child's session, accessible through `log`.

`Changed items: …` and `Changed files: …` include changes from delegations the child awaited.
Each item or file appears once in its final state: `added`, `changed` or `removed`. A rename
shows both UIDs. An item added then removed drops out. File tracking covers `patch` and
`replace`, not shell writes.

By default the caller waits for the report. New user input takes priority; the harness queues
an outstanding report for a follow-up turn. With `background: true`, the caller gets the session
address immediately. The chat shows the reply or error on completion; the model gets the full
report with the next message.

## Starts without delegation

Two other starts open visible off-context chats without creating subagents:

- **Page.** `⎇ Commit with AI` in the status popup starts `commit`. The source chat keeps a link,
  not a report.
- **Match.** The orchestrator moves the user's message to the selected agent's chat, leaving a
  link instead of running a turn in the original chat. After the first turn, `Status: silent`
  sends nothing back. Success (the default) or failure returns a harness message that starts or
  queues a turn in the original chat without matching again.

The harness privately consults **orchestrator agents** such as `match` for routing and `scan`
for security checks. These exchanges open no chat and stay out of chat history. The chat model
cannot call these agents.

## Off-context permissions

For all three starts — delegation by name, page and match — the starting session must cover the
agent's entire `tools` and `skills` lists. The harness never trims them. The prompt declares no
`modes`; the tools determine the permissions required.

- The library must offer every listed tool and skill. For example, `git` needs a work tree.
- `syngate_api` requires `tree`, `patch` requires `patch`, `shell` requires `bash` and `websurf`
  requires `websurf`. Other tools need none. The agent's connection must offer `bash` if needed;
  the harness supplies the other three modes.
- For each required permission that is off, the harness recommends enabling it in the starting
  session. `auto` grants it immediately; otherwise the run waits for the user. Grants persist
  in that session. An unavailable requirement or a denial, now or earlier in the conversation,
  blocks the entire run. Tools remain subject to the starting session's permissions.

## Connector boundary

Only the harness handles delegation. The Claude Code connector denies its native `Agent` and
`Task` tools in every mode, just like its edit tools. With no native subagents to observe, the
connector has no child transcripts to attach to the caller's steps.
