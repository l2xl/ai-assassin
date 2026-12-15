# Claude Code connector

The Claude Code connector runs the local `claude` CLI. In context-bound chats, Internet allows
`WebSearch` and `WebFetch` by default. Raw command (`Bash`) and Workflows (`Workflow`) are
off by default. Its models are the unversioned aliases `fable`, `opus`, `sonnet` and `haiku`, passed
as `--model` so the installed CLI resolves the current version unless a gateway override is configured, a model's display name
being its id without a `claude-` prefix, and the chosen effort goes as `--effort`, a turn without
one leaving the CLI's default. Its default setup is `sonnet` at `high`.

The model never opens the files under `syngate/`: the connector denies `Read`, `Edit` and `Write`
under `syngate/**` in every mode, a shell command reading there refused the same way.

**Closed tool set.** For a context-bound chat, `--tools` lists `Read`, the tools of enabled
modes and `Skill` when the connector delivers skills on request. Off-context chats (`commit`,
`test`) and private orchestrator requests (`match`, `scan`) get an empty `--tools` list and
no skill plugin. The CLI always keeps the schema's answer tool and `EndConversation`.

**Configuration isolation.** Nothing of the machine's Claude Code configuration enters a call:
`--setting-sources ""` leaves out the user, project and local settings with their `CLAUDE.md` files,
rules, skills, commands, subagents, hooks and permission rules, `--strict-mcp-config` every MCP
server, and the environment turns off the auto memory (`CLAUDE_CODE_DISABLE_AUTO_MEMORY`) and the
bundled skills (`CLAUDE_CODE_DISABLE_BUNDLED_SKILLS`). Only a context-bound chat gets the item's
seed context, which can include `CLAUDE.md` when an item links it as a design file. The managed
policy of the host and the login are read by the CLI regardless, and its own plugins still list
their skills (`design`, `doctor`, `plugin-authoring`) while `Skill` is in the tool set.

For this connector every model offers the effort levels, Haiku included, yet whether the model
exposes its reasoning still depends on the model and the effort — so `reasoning` steps are
optional in every transcript, never promised. It closes the turn with a `usage` step — `seconds`,
`cost_usd`, `input_tokens`, `output_tokens` as the CLI's `result` event reports them.

## Delegation

The connector denies `Agent` and `Task` in every mode. A chat delegates through the harness's
`agent` call. The subagent runs in its own session, context-bound when addressed by item and
off-context when addressed by name.

With `--output-format stream-json --verbose`, every message, tool call and result arrives as
an event. If the CLI still reports a delegation, the connector records the prompt and report
in an `agent` step and attaches the delegated turns from the transcript. An `@UID` on the
prompt's first line identifies the item whose chat receives the report and transcript, except
for the anchor and children already delegated to through the harness.

The connector takes no record of the project's files: its own edit tools are denied, so the files a turn changes are those
its patch calls name, and what its shell or a workflow writes is left to the project's git.

## Workflows

**Workflows are monolithic.** A `Workflow` tool call is one `workflow` step holding its input and
result; nothing is mirrored to children.

## Interruption

Interrupting is cooperative first, so that the model's engine stops spending tokens on an answer
nobody will read and the session stays resumable: the connector runs `claude` with
`--input-format stream-json`, the prompt going in as a user message, and sends the
`{"type": "control_request", "request": {"subtype": "interrupt"}}` message on its stdin — the CLI
aborts the API stream at once, records `[Request interrupted by user]` in the session and answers
with an error `result`. A process that has not ended within a grace period
(`claude_code_connector.grace` seconds) is killed with its whole process group, so the shell
commands and subagents it started die with it.

## Mid-round input

The same open stdin takes the user's messages while the round works (`claude_code_connector.deliver`):
a message sent during the round is written as one more stream-json user message, and the CLI,
run with `--replay-user-messages`, echoes every user message as it takes it. The CLI folds a message
taken while it works into the running turn — after the next tool result, as *The user sent a new
message while you were working* — so one `result` answers both; a message written as the model was
already closing its answer starts a turn of its own with its own `result`. Either way the stdin is
closed only at a result once every message written was echoed back, at once once the round is
being stopped, and no message is written once the model called the answer tool: what comes later
waits in the chat's queue for the next round.
