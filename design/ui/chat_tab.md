## One chat component

A chat session is rendered by one component of the page, whatever shows it: the log with its
turn blocks, call lines, queued messages, recommendation and alert messages, the reply line with
its hint and failure pill, clear mark and mention hint, the strip — chat pill, setup pill, permission switches,
behaviour control — and the message marks. The component is given a session's address and the
element it mounts in, and holds no knowledge of where that element stands. Two places mount it:

- **the item's block** — for the item's live session, which the block shows and hides;
- **a chat tab** of the main tab panel — for any one session, alone and always shown.

Both mount it by a descriptor, and nothing else tells them apart: the place of the mount, the item
of the session and the session the mount is bound to — a block is bound to none and shows its
item's live one. The component builds its host by one markup for either — the mount's own head,
the block's label or a tab's head line, then the thesis, the files opened from it, the log, the
reply line and the strip — and renders it by one path. The thesis is the statement of the
session's item, the session's first message shown once, rendered the same in a block and in a
tab; an off-context session has no item and shows none.

No chat markup, style or handler exists outside the component, so a session reads and acts the
same in both, and a session shown in a block and in a tab at once is one chat: a message sent in
either shows in both.

The component also frames the chat, by one implementation for every mount: it holds the session
within the height its mount gives it — the thesis, where the mount shows one, staying at its top,
the reply line and the strip at its foot, and only the log of the turns scrolling between them,
following its end while it is scrolled to the end. A mount sets only the height it gives: the
block's is the content panel's visible height, a tab's the visible height of its body.

The description editor is the component's too: a click on the item's statement — the block's
content, a tab's thesis — turns it into the editor, with the strip's `▴ done` and the save mark,
and the statement is saved and sent alike from either. A tab always shows its session, so it
edits as a block whose chat is shown: Ctrl/⌘+Enter announces the saved statement into the tab's
session, `▴ done` and Esc save it and leave the editor with the tab as it was, and a press outside
the tab's mount saves it and shows it rendered again.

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
- **Height.** A tab gives the frame the visible height of its body, no more: a session longer than
  the body never moves its thesis or its reply line out of view, the body itself does not scroll
  and only the log does. A body resized — with the window, or by the bottom panel's splitter — is
  followed both ways: the log gives its room up as the body shrinks and takes it back as it grows,
  the reply line staying at the frame's foot.
- **The thesis.** A tab of a context-bound session heads with the statement of the session's
  item as the item's block does — the same rendering, its source list beside it, following the
  item —, a rule between it and the log, and a click opens the description editor in its place.
  The tab of an off-context session — which has no item — shows none.
- **Session list.** The strip of a context-bound session's tab carries the `▾` list too, by the
  component's one implementation, over the item's other sessions — the live one among them —
  whenever it has any. An entry opens or selects that session's tab and resumes nothing: the tab
  keeps its one session and no session becomes the live one. An off-context session has no item,
  so no list.
- **What a tab lacks.** The extraction marks of a context-bound session act on its anchor as in
  the block; an off-context session carries none, nor a statement to edit. `＋ New chat` is the
  block's.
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
