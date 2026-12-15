# AI connections

An AI connection carries a request to a provider and its reply back.

- Only **context-bound chats** receive an item's seed context. An `@UID` in the message
  adds the named item's view if missing.
- **Off-context chats** such as `commit` and `test` start from a named prompt and a request.
- Only the harness calls **orchestrator agents** such as `match` and `scan`. Their private
  exchanges stay out of chat history.

A chat resumes its own connection session. Without one, the kept messages precede the new
message as a transcript. An agent is a **subagent** only when another chat delegates work
to it by item or by name.

Every connection reports in its settings its models with their efforts and, where the configuration gives them, their family and tier — the line of models a model belongs to and its place within it — and their strengths — one line telling what the model is the right choice for — its call modes — each
listed with its label, hint, default and whether it is advanced, for the page's permission
switches — and its default setup: the model and effort a chat starts with, the effort one the
model lists or none. A chat of the page without a setup of its own starts with that model and
effort and the modes marked default.
