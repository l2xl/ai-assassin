---
kind: tool
description: Delegate work to a context-bound or off-context subagent and follow its session
calls:
  agent:
    description: "Use exactly one of `uid` for a new context-bound chat, `name` for a listed off-context agent, or `session` to follow a delegation you started."
    describe:
      uid: "Item whose statement and DAG seed brief the child. Use another item for ordinary delegation or `@` for media generation."
      name: "An available off-context agent. Supply its full request in `prompt`."
      session: "A child you started (`UID/s` or `agent/s`). Check status, wait or send a follow-up."
      prompt: "An extra detail for an item (up to 300 characters), the named agent's full request, a media brief or a follow-up"
      connection: "Connection from the models listing, paired with `model`"
      model: "Model on the selected connection"
      effort: "An effort the model lists"
      media: "Requested output MIME type, e.g. `image/png`"
      modes: "Call modes for the child"
      background: "Return the session address immediately and let the child report later"
      wait: "With `session`, wait for the current turn's report"
    optional:
      uid: {type: string}
      name: {type: string}
      session: {type: string}
      prompt: {type: string}
      connection: {type: string}
      model: {type: string}
      effort: {type: string}
      media: {type: string}
      modes: {type: array, items: {type: string}}
      background: {type: boolean}
      wait: {type: boolean}
---
# Agent
Use exactly one of `uid`, `name` or `session`. Delegating by `uid` or `name` starts a subagent in a fresh chat, even if another session is busy.

- **Context-bound** — `{"tool": "agent", "uid": "AREA-010"}` asks the child to carry out that item's statement and report. Its seed context already contains the DAG view focused on that item. Use `edit` first for missing requirements. An optional `prompt` adds only request-specific details, up to 300 characters. Longer prompts are refused. Never repeat statements, designs or sources. Ordinary delegation to your own anchor (`@`) is refused.
- **Off-context** — `{"tool": "agent", "name": "general", "prompt": "Read the release notes and report any changes to the API. Leave files unchanged."}` starts `general/s`. Give the full brief in `prompt`, without the item length limit. The child receives neither a DAG seed nor your transcript. Choose `general` for self-contained work, or a listed specialist such as `commit` or `test` for its specific task.

`general` can use the project's offered tools, skills and callable agents, including another `general`, within your permissions. Passive WebSurf needs no interactive permission. Enable Interactive WebSurf in the calling chat before delegating `fill` or `mouse`.

An item or `general` inherits the calling chat's current connection, model and effort. A specialist uses the first available chat model on its route. To override, supply a listed `connection` and `model` pair, optionally with a listed `effort`. Unlisted pairs are refused. You can specify `modes` for an item.

For model-generated media use `{"tool":"agent","uid":"@","connection":"…","model":"…","media":"image/png","prompt":"…"}`. The model must declare the requested output MIME type. Model changes follow the chat's recommendation controls. Denial starts no substitute. You receive the reply media without the child's transcript.

Agent calls run in parallel after the batch's other calls. By default (`background: false`) each returns `- agent UID (session UID/s): report`. Answer newer user input without waiting. The pending report arrives automatically after any request in flight. Treat it as a result. The latest user instructions govern.

With `background: true` you get `- agent UID: started in the background (session UID/s)` immediately. You may end your turn. The report joins the log on completion and reaches you with the next message.

Reuse a child's context by giving its returned `session` address (`UID/s` or `agent/s`). Only sessions you started are accepted.
- `{"tool": "agent", "session": "AREA-010/4"}` returns the state (`working`, `waiting`, `failed`, `stopped`, `blocked`), turn count and last completed reply. Add `"wait": true` to await the running turn's report, yielding to newer input.
- `{"tool": "agent", "session": "AREA-010/4", "prompt": "…"}` sends a follow-up to the running turn or starts the next. It returns the receiving turn's report unless `background: true`. The 300 character limit still applies to item sessions.
