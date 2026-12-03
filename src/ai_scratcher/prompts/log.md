---
kind: tool
description: Read back the record of every chat session -- turns, their user messages, steps and replies -- list, read in full or search them by words and time
calls:
  log:
    optional:
      session: {type: string}
      uid: {type: string}
      turn: {type: integer}
      step: {anyOf: [{type: integer}, {enum: [user, reply]}]}
      offset: {type: integer}
      search: {type: string}
      since: {type: string}
      until: {type: string}
---
# Log
A chat session is addressed as `UID/s` — the session `s` of an item — or `agent/s` for an off-context run of an agent of the library (`explore/7`); its turns are numbered from 1 within it, and a turn is named `@UID/s turn N`.
`{"tool": "log"}` lists the turns of this session, newest first, one line each with its address, the time it was answered, its step count and the first lines of the user's message and the reply; `{"tool": "log", "session": "AREA-010/4"}` lists those of the session addressed, and `{"tool": "log", "uid": "AREA-*"}` those of every session of the items a UID or glob names, `@` standing for the anchored item.
`{"tool": "log", "turn": 7}` lists the parts of turn 7 of this session — its user messages, its steps under their numbers, its reply — one line each; `{"tool": "log", "turn": 7, "step": 3}` returns step 3 in full, `"step": "user"` or `"step": "reply"` that part, a long one cut with the `offset` to go on from (`{"tool": "log", "turn": 7, "step": 3, "offset": 20000}`). With `session` the turn is read in that session; a `uid` beside `turn` is refused, the refusal naming the item's sessions to pick from.
`{"tool": "log", "search": "queue \"stop button\""}` returns the parts holding every word, a quoted phrase as one, in every session or in those `session` or `uid` names, each as its address and the text around the match.
`since` and `until` keep a listing or a search to the turns answered in that range: a date (`2026-11-17`), a date-time (`2026-11-17 14:30`) or a span back from now (`3d`, `12h`, `30m`).
- Read only and always allowed. It reads the record the server keeps of every session — an item's live one, its earlier ones, the delegated and the off-context ones — so a step cut out of your connection's context, or the whole transcript of a subagent whose report is all you received, is still there: an agent step of a turn names the session to read it in.
- Text the user folded out of the chat and a result a security finding dropped are not returned: a mark stands where they were.
- A broad question over the history — what was decided about a feature, when and why — goes to the `history` agent rather than through many reads of your own: `{"tool": "agent", "name": "history", "prompt": "…"}` reports a summary over the exact turns it rests on.
