# Log tool

The log tool (`loglib.py`) reads back the record the server keeps of every chat session — an
item's live one, its filed ones, the delegated and the off-context ones — whatever was pruned from
a connector session. A turn is addressed as `@UID/s turn N` (`explore/s turn N` off-context), `N`
counting within its session, and its parts are its user messages, its steps and its reply.

- **Turns.** `{"tool": "log"}` lists the turns of the asking session; `session` — an address such
  as `AREA-010/4` or `explore/7` — those of that session; `uid` — an item's UID, `@` or a glob
  such as `AREA-*` — those of every session of the items it names; newest first, one line each:
  address, time answered, step count, the first lines of the user's message and of the reply.
- **A turn.** `turn` lists its parts one line each; `step` returns one in full — a step by its
  number, `user` or `reply` — cut past a limit with the `offset` to go on from. A turn is read in
  one session: the asking one, or the one `session` names; a `uid` is refused beside `turn`,
  naming the sessions of the item to pick from.
- **Search.** `search` returns the parts holding every word, a quoted phrase as one, case
  ignored, in every session or in those `uid` or `session` names: newest turn first, each as its
  address, time, what the part is and the text around the first word found.
- **Time range.** `since` and `until` keep a listing or a search to the turns answered in the range:
  a local date (a bare date as `until` standing for its last moment), a date-time or a span back
  from now (`3d`, `12h`, `30m`). A turn in flight has no answer time and falls out of a bounded one.
- **Withheld.** Text the user folded out and the result a security finding dropped are never
  returned nor found: a mark stands in their place, the dropped step keeping only its own call.

A broad question over the history is the `history` agent's: an off-context agent with the log
tool alone, reporting a summary over the exact turns it rests on.
