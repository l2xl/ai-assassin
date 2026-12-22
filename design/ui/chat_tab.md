# Chat component and chat tabs

## One chat component

A chat session is rendered by one component of the page, whatever shows it: the log with its
turn blocks, call lines, queued messages, recommendation and alert messages, the reply line with
its hint and failure pill, clear mark and mention hint, the strip — chat pill, setup pill, permission switches,
behaviour control — and the message marks. The component is given a session's address and the
element it mounts in, and holds no knowledge of where that element stands. Two places mount it:

- **the item's block** — for the item's live session, under the statement, which is the session's
  first message shown once as the content itself; the description editor, the statement's send and
  the `▾` list of the item's sessions are the block's own;
- **a chat tab** of the main tab panel — for any one session, alone.

No chat markup, style or handler exists outside the component, so a session reads and acts the
same in both, and a session shown in a block and in a tab at once is one chat: a message sent in
either shows in both.

## Chat tabs

A chat tab stands in the strip of the main tab panel after the document's tab, gathered with the
other tabs of its session's item or agent. Its caption is the session's address (`commit/7`, `AREA-010/4`), led by the mark of
the session's chat state and closed by `✕`: closing the tab only removes the tab, the session
staying with the server. The tab's body heads with one line — the address, who began the session
(`by user`, or the link to the turn's session that began it) and, for a context-bound one, the
jump link to its item — over the chat component filling the rest, the reply line at its foot.

- **New off-context chat.** Each click on `＋` immediately left of `?` selects a new blank tab
  and focuses its reply line. The tab keeps its own draft and setup. Closing it before sending
  discards the draft. Only the first send creates a session: the tab takes its address in place,
  keeping the order and current selection. This chat has no source block or link line.
- **Off-context sessions open in a tab.** An off-context session is never shown inside an item's
  block. One the user starts from this page — a message matched to an agent, `⎇ Commit with AI` —
  opens its tab at once, selected; the block it was started in shows the link line, which selects
  the tab. One a turn started is opened by its link: the agent step of the starting session or its
  run indicator.
- **Context-bound sessions open on demand.** `⧉ Open in tab` of the chat's setup menu opens the
  shown session in a tab; the `▾` list of an item's sessions offers every entry a tab mark `⧉`
  beside it, opening that session in a tab without making it the live one; the link of a delegated
  session — the agent step, the run indicator, an agent report message — opens that session's tab,
  since the item's block shows its live session, never a delegated one.
- **One tab per session.** Opening a session whose tab is open selects that tab.
- **What a tab lacks.** A tab has no statement and no description editor. The extraction marks of
  a context-bound session act on its anchor as in the block; an off-context session carries none.
  `＋ New chat` and the `▾` list are the block's.
- **Removed session.** The tab of a session the server drops on its own — its item removed or
  renamed, its chat deleted from another page — keeps what it shows under the head
  `session removed` and sends nothing. A session the user deletes from this page, from its block
  or from its tab, leaves no such tab: every tab showing it closes at once, and so does the chat
  panel of the block that showed it as its item's live session. An entry of the `▾` list left
  stale by a delete or a rename, still naming the old address, opens no tab: its `⧉` only tells
  by a toast that the session no longer exists.

## Keep

The browser tab remembers, for the session of the browser, which chat tabs are open, in their
order, and which tab of the main panel is selected; a reloaded page opens them again, a session
the server no longer holds leaving no tab. The text typed in a tab's reply line is kept as a
block's is.
