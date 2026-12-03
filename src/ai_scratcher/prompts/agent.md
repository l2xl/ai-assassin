---
kind: tool
description: Delegate a task to a new chat session of an item, or run an agent of the library, and follow the sessions you began
calls:
  agent:
    optional:
      uid: {type: string}
      name: {type: string}
      session: {type: string}
      prompt: {type: string}
      connection: {type: string}
      model: {type: string}
      effort: {type: string}
      modes: {type: array, items: {type: string}}
      background: {type: boolean}
      wait: {type: boolean}
---
# Agent
`{"tool": "agent", "uid": "AREA-010"}` begins a new chat session of the named item, anchored at that item with its own seed context, and runs its first turn; "@" stands for the anchored item. The item's statement and that seed context are the whole briefing: without a `prompt` the session starts with the standing instruction to carry out the statement and report. A `prompt` adds only what the tree does not hold and should not — a detail of this one request — in at most 300 characters; a longer one is refused as restating the task, so put what the statement lacks into it with `edit` first. Never repeat statements, design files or sources in a prompt: the subagent already reads them.
`{"tool": "agent", "uid": "AREA-010", "prompt": "…", "model": "…", "effort": "…", "modes": ["edit"], "background": true}` shows every field of a delegation. `model`, `effort`, `modes` and `background` are optional, the setup of this turn applying where they are left out. Every agent call of a batch runs in parallel after the batch's other calls; this turn awaits them all and their final reports come back as your next prompt, one line `- agent UID (session UID/s): report` each, `UID/s` being the address of the session the call began. A call always begins a session of its own — it never continues the item's open chat nor an earlier delegation — so an item busy with other sessions refuses nothing; only the anchored item is refused, since it runs this turn.
`connection` and `model`, a pair of the models listing, set the model the subagent runs on; a pair the listing does not hold is refused.
`{"tool": "agent", "name": "explore", "prompt": "…"}` names an agent of the prompt library instead of an item: that off-context subagent runs as a session of its own, `explore/s`, above its own prompt alone, the `prompt` its whole request, on the model the server settings route it to, its report coming back the same way.
With `background: true` the call is not awaited: it is answered at once with `- agent UID: started in the background (session UID/s)`, and you may answer and end your turn while the subagent runs, the user being free to write meanwhile. Its report then reaches you ahead of the user's next message.
A session you began is addressed by `session` — the address its report or its start line named — in place of `uid` and `name`; a session you did not begin is refused.
- `{"tool": "agent", "session": "AREA-010/4"}` tells its status at once: its state (`working`, `waiting`, `failed`, `stopped`, `blocked`), its turn count and the reply of its last ended turn. With `"wait": true` the call is awaited until the turn the session runs ends and is answered with that turn's report — the way to collect a background subagent within your turn.
- `{"tool": "agent", "session": "AREA-010/4", "prompt": "…"}` sends the prompt as the session's next message — its next turn, or a message queued into the turn it runs — and is awaited and answered with the report of the turn that took it, or at once with `background: true`. Use it to delegate more work to a subagent that already holds the context, in place of a new session; the 300 character bound holds for a session of an item.
