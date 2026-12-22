# Item chat

**The chat of an item is its sessions.** The server holds every session under its address
(`GET /api/synthetic/chats`), and one session of an item is its live one: the session the item's block shows,
the same wherever the item is shown — at every occurrence of a multi-parent item and in every
browser tab, each told of every change by the server's `chat` events. Any number of sessions chat at the same time —
of different items or of one, the user's live session beside the sessions delegations began — each
exchange running in parallel with the others, one turn per session at a time. The other sessions
of the item are filed behind the live one with their logs, connector sessions and setups, and the
`▾` of the item's active block lists them — even a single one — to pick from. A new session begins —
the live one filed, never erased — by the editor's send (`send` with `fresh`), by the block
activated on a hidden chat or by the page's new-chat action (`update_chat` with `begin`); a
filed one becomes the live one with its connector session and setup (`update_chat` with `resume`),
the live one filed in its place; `erase` deletes the live session only, after the page's
confirmation; a reset of the connector session without erasing is the page's other reset
(`update_chat` with `reset`), after which the next turn carries the kept messages as its
transcript. The chats live in `assassin_chats.json` next to the tree, outside git, written on every
settled change (a message appended, a setup or mark changed, a session begun, resumed or erased, a
reset) through a debounced writer and read at start — a running turn is never stored as running —
the sessions of a removed item dropped with it. A renamed item keeps its sessions: they follow the
item to the new UID, their addresses and turns renamed with it, and a rename is refused (`409`)
while a session of the item runs a turn other than the one renaming it.
