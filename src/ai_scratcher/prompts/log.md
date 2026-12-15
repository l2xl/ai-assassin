---
kind: tool
description: Read back the record of every chat session -- turns, their user messages, steps and replies -- list, read in full or search them by words and time
calls:
  log:
    description: "Read back the record of chat sessions: list their turns, read a turn or one step of it in full, or search them by words and time"
    describe:
      session: "A session address, `UID/s` or `agent/s`"
      uid: "An item UID or glob whose sessions to read, `@` for the anchored item"
      turn: "A turn number of the session"
      step: "A step number of the turn, or `user` or `reply` for those parts"
      offset: "Where to go on reading a long step cut short"
      search: "Words every one of which a part must hold; a quoted phrase counts as one word"
      since: "Only turns answered since a date, a date-time or a span back from now (`3d`, `12h`)"
      until: "Only turns answered until a date, a date-time or a span back from now"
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
Use `UID/s` for a context-bound chat or `agent/s` for an off-context chat (`commit/7`). Turns start at 1 in each session, as in `@UID/s turn N`.
`{"tool": "log"}` lists the turns of this session, newest first, one line each with its address, the time it was answered, its step count and the first lines of the user's message and the reply; `{"tool": "log", "session": "AREA-010/4"}` lists those of the session addressed, and `{"tool": "log", "uid": "AREA-*"}` those of every session of the items a UID or glob names, `@` standing for the anchored item.
`{"tool": "log", "turn": 7}` lists the parts of turn 7 of this session — its user messages, its steps under their numbers, its reply — one line each; `{"tool": "log", "turn": 7, "step": 3}` returns step 3 in full, `"step": "user"` or `"step": "reply"` that part, a long one cut with the `offset` to go on from (`{"tool": "log", "turn": 7, "step": 3, "offset": 20000}`). With `session` the turn is read in that session; a `uid` beside `turn` is refused, the refusal naming the item's sessions to pick from.
`{"tool": "log", "search": "queue \"stop button\""}` matches every word or quoted phrase, ignoring case, across all sessions or those selected by `session` or `uid`. Matches come newest turn first, with their addresses and snippets.
`since` and `until` bound a turn listing or search by answer time. Use an ISO date or date-time, or a span back from now such as `3d`, `12h` or `30m`. Dates use local time, a date in `until` includes the full day, and turns without an answer time fall outside the range.
- Read only and always allowed. Use the session address in an agent step to read the child's transcript. Steps pruned from a model's context are still in the log.
- Reads and searches show markers in place of folded text and dropped results. A dropped step keeps its call.
- For a history summary, search across sessions, then read and cite the turns or steps that support it.
