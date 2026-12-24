# Chat states

The server tells every state but *unread* — `state` stands beside every chat of the `synthetic` chats snapshot and of its `chat` events, and `asked` while it is
blocked; a chat is blocked only where a held turn sets its `asked`. A chat is in exactly one state, the first of this list that holds; the mark is the same wherever
the chat is named — the outline row, the `▾` of an active block, the indicator of a subagent in the chat
it was started from.

| state | mark | the chat |
|---|---|---|
| **blocked** | `⏸` amber | has a held turn — it waits for the user on an asked recommendation or a security alert |
| **working** | spinner | has a turn running — the model answering, a call applied, a scan running |
| **agents** | hollow spinner | ended its own turn while subagents it started still run in the background |
| **failed** | `⚠` red | ended its last turn on an error |
| **stopped** | `■` dim | had its last turn stopped |
| **unread** | `●` accent | holds a reply this tab has not shown |
| **waiting** | `○` dim | waits for the user's message — marked only while its chat is shown |

- Blocked stands first because it is the one state only the user ends. A chat whose subagent is
  blocked is blocked itself, its mark leading to the chat that holds the request.
- The state is the server's, sent with the chat, so every page shows the same; only *unread* is
  the tab's own.
- Whether a chat is shown or hidden is not a state: a hidden chat carries the mark of its state
  on its outline row — all but a waiting one, which bears no mark once the done mark hides it or
  while it was never opened, as a subagent's run, since it leaves the user nothing to notice.
- An item's mark on its outline row is that of its live session, unless another session of the
  item, one a delegation began, is blocked, working or awaiting its agents: then the first of those
  states stands, so a delegated run shows on its item. The `▾` of an active block carries the first
  such state among the sessions it lists — the live one's own over a fresh view. A chat tab's handle and the
  link of a running subagent carry the mark of their one session.
- The mark's title names the state and, for blocked, what is asked (`blocked — recommends Raw command`).
