# History

An item's chat is its sessions, held by the server — stored in `assassin_chats.json` next to the tree,
untracked like the coverage file, so a restart keeps it — and shown as the same chat in every block
of the item and in every browser tab. The chat is its **live conversation** — the log, session and
setup the turns address — with the item's earlier conversations **filed** behind it, each with its
own log, session and setup, by their addresses; the page reads them as summaries (the entries of
`chats` marked `filed`: `address`, `started`, `title` — the first line of the first message —
`messages` and `origin`). A conversation is
filed, never erased, by whatever begins a new one: the first send of a new conversation shown
by the handle or the editor on a hidden chat, `＋ New chat`. A conversation without messages
is not kept. A conversation and a session are one thing: the filed ones include the sessions
delegations began, each listed with the turn that began it and a tab mark `⧉` opening it in a chat
tab without resuming it; resuming one makes it the item's live session.

The `▴ done` pill (`.chat-hide`, dim, never green, titled `hide the chat here — ▾ lists it again,
nothing is lost`) is the only state pill besides `■ stop`: it closes whatever is open in the block —
the editor, its statement saved, and the chat — and puts the block back at rest, which shows no
control. Text left in the reply line is kept by the tab, in memory, and is back in the line when
the item's chat shows again. `▾` (`.chat-show`) is the way back to what was said: it stands in the
strip of an active block — and of a chat tab of a context-bound session, whose entries open that session's tab and resume nothing — whenever the item has a session besides the one shown — so over a fresh
view, the conversation the handle or the editor began, the live one is reachable too — and opens
the drop-down of those sessions, even when it holds a single one (`conversations`,
`data-chat-resume`, over a fresh view the live one first marked `●` unless it is empty, the filed
ones `○` by their addresses, each `title · N messages · time` — `by <turn>` ahead of the time for
one a delegation began, the time of day for a conversation begun today, the date before it
otherwise — with its tab mark `⧉` beside it (`data-chat-open`), and, for an item holding a wire
log of the earlier layout, `≡ Legacy log`), and nothing is shown until an entry is picked: picking
one shows it, a filed one resumes (`update_chat` with `resume`, its address),
becoming the live conversation with its session and setup while the live one is filed in its place.
Resuming and beginning are refused while a turn runs (409). Esc does what the pill does, in the
editor, in the reply line and on the focused block; while a turn runs it only returns the focus to
the block. The chat of an item removed from the tree is dropped with every conversation.
