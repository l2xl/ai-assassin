# Orchestrator

Synthetic supplies the prompt library, seed context, connections and tool execution. Its
Orchestrator decides **which agent answers each turn, what context, model and permissions it
uses, and what stays in the session**. A large project's seed context can far exceed what one
message needs, and a session can fill with text that no longer helps.

A **context-bound agent** starts with the seed context of an anchor item in the project DAG.
An **off-context agent** such as `commit` or `test` runs a visible chat from a named prompt
and a request. Either kind of chat runs as a **subagent** only when another chat delegates
work to it.

Only the harness can call the private **orchestrator agents** `match` for routing and `scan`
for prompt injection. They use the originating chat's connection, model and effort. Their
exchanges stay out of chat history.

The design assumes **a harness that owns everything**: the model is reached by plain API calls,
the session is a message list the harness writes, and every tool is the harness's own. A connector that owns part of this is an exception, stated once with that connector and nowhere else.

**Status.** Every step below is implemented and stated by items whose tests are bound and pass.
What stays open: the Claude Code connector keeps the exceptions of
[claude_code_orchestrator.md](../connections/claude_code_orchestrator.md) — its own `Bash` and web tools
unheld, its session never rewritten in place.

A **chat session** is the conversation the user can open by address. Its **connector session**
holds the system prompt and messages for one model on one connection. A reset, a manual fold
change or a model or connection switch renews the connector session. The chat keeps its address.

Measured on this repository (245 items): all statements together are about 10k tokens, the source
files about 80% of a seed context and the design files about 20%; the median item's seed context
is about 43k tokens and the root's about 194k, two files (`assassin_ui.html`, `assassin_ui.py`)
making 72k of it. The lever is therefore the files: **the graph of items is always complete** —
every item of a seed context with its whole statement — and what is cut is the content of a heavy file,
down to its reference, and a technical message out of the session.

## The path of a turn

1. **Agent match.** The harness checks a new user message at its anchor. A match opens an
   off-context chat and skips the DAG turn. Otherwise the context-bound agent answers.
2. **File measuring.** A context-bound session keeps every statement in its seed context and
   each file in full or by reference. Later messages can bring in files but never remove them.
3. **The turn** runs as Synthetic defines it. Two things may hold it: a setup recommendation that
   is asked, and a security alert.
4. **Pruning.** Nothing is cut when the turn ends: the steps and texts the user marks are cut
   out of the session with the chat's next message, the full log staying readable through the log
   tool.

A fault at any step that the chat's model cannot be told within the turn ends the turn there: the
turn failure names the phase and the diagnosis on the user's message, and nothing blocks the chat.

The gate asks `match` only when it needs confirmation. Private calls to `match` and `scan`
have no chat turn of their own.

| turn | match gate | file measuring | setup recommendation | security scan | prune switches |
|---|---|---|---|---|---|
| a user message kept at its anchor | yes | yes | yes | yes | yes |
| a user message routed to `commit` or `test` | yes, at the anchor | none | no | yes | yes |
| the editor's send (the statement is the message) | no | yes | yes | yes | yes |
| a retry | no — as the retried turn | kept | kept | yes | yes |
| a message queued into a running turn | no | promotes files if context-bound | no | yes | yes |
| a context-bound subagent (delegation by item) | no | yes, against its statement | yes — on its starting setup | yes | yes |
| other off-context turns, including delegation by name | no | none (no seed context) | no | yes | yes |

Text the harness composes itself — an agent's report header, `statement changed`, an extraction
mark — is never a message to match or estimate against.

## Stored state

**The state of a conversation is kept with its chat log** (`assassin_chats.json`), per chat, and
ends with the conversation's reset: the session's stored system prompt, its mark of unscanned
external text, the prune switches, the chat's recommendation behaviour and the recommendations it
denied.

**What the user accepted is kept for the user**, in `~/.ai-assassin/accepted_findings.json`: the
exact wording of every accepted finding of the security scan, with its category and the day it
was accepted. It belongs to no project and is the one file the Orchestrator writes outside the
chat log. The harness's wire log, a journal of the API-level exchanges the Orchestrator takes part in, is no
state of it: nothing is read back from it, and the embedding vectors it records stay counts and dimensions.

**Everything else is the server's memory** and is rebuilt by every run: the embedding vectors, the
scan verdicts and the miss records.
