# Turn

A turn is a server-side job of a chat session, addressed as `<session>:<n>` — `<UID>/<s>:<n>` in a session of an item — (the `send` command of the
`synthetic` socket starts it, a message sent while a turn of the same session runs being queued, and its
end reaches the page as the session's `chat` event). It spans preparation, connector rounds and the
work between them, including calls and any subagents or workflows the turn waits for. Its closing
message lands in the chat the server holds, so every page showing the item
picks it up, a reloaded one included; a page follows the chats over the socket of the `synthetic` component
([ui_api.md](../ui/ui_api.md)) — the `chat` events of every session, the `step` events of every running turn —, one socket however many
chats are open. A turn is a tree of steps closed by an answer, never the answer alone:

- **Steps.** `message` (an intermediate answer of the model), `reasoning` (its exposed thinking), `tool` (name, input, result, duration),
  `calls` (the syngate calls applied, each result line paired with its call in `inputs`), `diff` (the files the turn changed, with hunks), `agent` (a
  subagent: its prompt, the item it is anchored at if any, the address of its session and its final report) and
  `workflow` (opaque: input and result). The connector streams every event into the turn as it
  happens, and each appended step bumps the chats version, so the pages render the progress live
  rather than a spinner. A connector can close each round with a `usage` step carrying its duration,
  cost, input, cached and output tokens as available. Cached tokens count cache reads and remain part
  of the existing input total. The dispatch still returns `(reply, session)`.
- **Timing.** The server records the wall-clock start when it creates the turn and measures elapsed
  time with a monotonic clock through the closing message. It saves both with that message, even when
  the turn produced no steps. Connector durations describe individual rounds.
- **Reasoning is requested whenever it may be had.** The harness always asks the connection to
  expose the model's reasoning when the call mode allows it, and records it only when it comes. For
  the Claude Code connector every model offers the effort levels, Haiku included, yet whether the
  model exposes its reasoning still depends on the model and the effort — so `reasoning` steps are
  optional in every transcript, never promised.
