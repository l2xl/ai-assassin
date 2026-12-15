# OpenAI-compatible API connections

An OpenAI-compatible API connection (`api_connection.api_connection`, module
`src/ai_scratcher/api_connection.py`) is an AI connection of AI Assassin to any server speaking the
OpenAI chat completions API: a gateway such as [MixRoute](https://mixroute.ai/docs/en/introduction),
giving one key to the models of many providers, or a self-hosted [llama.cpp](https://github.com/ggml-org/llama.cpp)
`llama-server`. The server settings configure as many connections as wanted, each by an id of its
own, and the page offers them side by side next to the Claude Code connector. Where the Claude Code
connector drives a local agent with its own file and shell tools, an API connection answers with the
model's text, its declared media parts (images, PDF, audio or video), or both: its turn works the project only through the harness's tool calls — the tree
calls, queries, test runs, delegations, git, patch, WebSurf and the shell — and never edits a file or
runs a command itself. Its one call mode is the advanced Raw command, off by default, which lets the
shell calls of its answers run; besides it the page shows the harness's Tree edit, Edit files and
Interactive WebSurf switches.

Structured completion content normally carries one answer envelope. If the entire content is a sequence of valid envelopes, the envelopes may touch or be separated by whitespace. Their calls form one ordered batch and go through the same whole-batch validation as a single envelope: an invalid later call prevents earlier calls from running. When there are calls, all envelope text is commentary, even text in the last envelope; the next round receives the call results. With no calls, the texts form the reply. A malformed tail or a competing call block does not make a valid prefix executable. Progress prose can still precede a single trailing envelope.

**Function calling.** An OpenAI model is trained to call functions, so the library is declared the way it learned
them: each call of every tool is a function of the request's `tools` (the prompt library states how)
and the request carries no response format. The calls of the response — `tool_calls`, streamed by index, a name once and
arguments in pieces — are one batch of the answer, in order; the content beside them is the text said on the way, and a
response without any is the reply, written as plain prose. A call whose arguments are no JSON object is refused with its reason, the whole
batch unrun, and a field set to `null` counts as unset. The text-answer skill's `## Functions` section tells the model so in
place of the answer object and the fenced block. The session keeps a response that called functions as one assistant message of its text alone, a neutral line
naming no call where it had none, so the model never reads a written form of a call in its own history: the calls and their results
come back in the next user message, as they do on every connection, so no tool message answers a call id. Where the server refuses `tools` — naming
them, or a template they need, `tools param requires --jinja` of an older llama.cpp — the request goes again in the
schema forms, and the form that served is kept per model. With `tools: false`, chats start there.

Only the harness calls the orchestrator agents `match` and `scan`. Each private request carries
the agent's prompt and the harness's input without chat history or functions. With `structured`
on, `response_format` carries the agent's own JSON schema.

The module depends on `synthetic` for the connection error, the prompt library and the answer
schema; `synthetic` does not import it, and the AI Assassin server builds the connections from the
settings next to the connectors `synthetic.CONNECTORS` names.
