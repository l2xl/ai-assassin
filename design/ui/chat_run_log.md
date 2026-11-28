# Chat run log

The chat run log — the raw log tab, as the page captions it — shows an item chat's wire log in the page: every entry the harness recorded at the
API boundaries of the chat, as it was recorded, in the order of the log. It is a tab of the bottom
tab panel, next to the test run consoles, and a reader only. The page never edits or clears the log,
and nothing the tab shows goes back to the AI. Its only source is the read API of the wire log
design: the entries route of a chat, read from a number on and long-polled for the next entry, and
the blob route for a payload too large to travel inline.

## The tab

- **One tab per chat.** Its caption is `<UID> raw`, cut and whole in its tooltip like every tab
  caption. It holds the chat's whole log across its turns and conversations: a later turn adds to
  the same tab and never opens another.
- **Opening.** The tab opens by itself, selected and shown (the bottom panel unfolded where it was
  folded), when a turn of the chat starts from this page, when a parent turn delegates to the chat,
  and when the page finds a turn of the chat running, at load or in the chats it follows. Where the
  tab is already open, it is only selected. The chat's setup menu opens it on demand (see *Menu
  entry*).
- **Mark.** The tab carries a spinner while a turn of the chat runs and no mark otherwise. A turn
  that ended on a failure leaves `✗` until the next turn starts.
- **Rename and removal.** The log moves with its chat to a new UID, but the page's chat snapshot
  carries no link from the old UID to the new one, so a tab does not follow a rename: the tab of
  the old UID keeps the entries it already shows, reads nothing more and is headed by `item
  removed`, and the chat's `≡ Raw log` entry opens a tab under the new UID, reading the whole log
  from its start. A tab whose item was removed behaves the same way.

## Live follow

- **Reading.** An opened tab first reads its chat's entries from the start. It then keeps one long
  poll on the entries route, from the last number it holds and with the route's longest wait, and
  appends whatever the poll returns before polling again. The poll goes on while the tab is open,
  whether a turn runs or not, so a late failure (a prune verdict, a background agent) appears
  without a reload. A tab that is closed, or whose item was removed, stops its poll.
- **Order.** Entries stand in the order of their numbers, never sorted by time or grouped by
  layer. A turn address that differs from the entry before it opens a separator line naming the
  turn, so the turns of a chat read apart while the entries still interleave as they happened.
- **Failed polls.** A poll that fails is retried after a pause. Meanwhile the tab is headed by
  `log unreachable`, and the heading goes once a poll answers again. No entry is lost, because the
  next poll starts from the last number held.
- **Scrolling.** While the body is scrolled to its end, new entries keep it at the end. Once the
  user scrolls up, the view stays where it is and a `↓ follow` pill on the body's lower edge counts
  the entries that arrived since. A click on the pill returns to the end and resumes following.

## Entry rendering

An entry is one row, folded by default to its header line:

- the time of the entry (`at`), local, to the millisecond;
- its kind, as the log names it (`dispatch`, `request`, `chunk`, `failure` and the others);
- its origin and target as `origin → target`, each as recorded;
- its outcome: for a `request` or a `dispatch`, the status of the `response` that answers it once
  that has arrived, or `failed` where a `failure` answers it, and nothing while it is unanswered;
  for a `response`, its status or exit status; for a `failure`, its stage and the first line of its
  message; for a `chunk`, the number of lines it carries;
- the size of its payload, where it has one.

An entry that answers another (`answers`) shows that entry's number in its header, and a click on
the number scrolls to it. A `failure` entry is marked as one, with the console's failure color and
`✗`, and arrives already unfolded. Every other entry unfolds and folds with a click on its header,
or with Enter or Space on the focused header.

The rows use the console's monospace face and colors. No markdown is rendered, and no text is
interpreted, linked or shortened.

## Payload unfold

An unfolded entry shows its payload verbatim under its header:

- **Inline payloads** are shown as recorded: JSON indented by two spaces with its strings left as
  they are, text as it is, lines one per line.
- **Blob payloads** are fetched from the blob route at their first unfold, never before, so a long
  log costs only its entry lines. The fetched text is kept in the tab: a second unfold, or another
  entry naming the same blob, does not fetch it again. While the fetch runs, the payload reads
  `loading <size>…`. A fetch that fails reads `blob unavailable` with a retry, and the header stays
  as it was.
- **Large payloads.** A payload past 256 KiB is shown up to that size, followed by a `show all`
  control that renders the rest. Its full size stays in the header.
- **Copy.** Every unfolded payload has a copy control that copies the payload's full text, the
  part not yet shown included.

What the log redacted reads `redacted`, as the log holds it. The tab adds no redaction of its own
and removes none.

## Keep

- **Across a reload.** The browser tab remembers, for the session, which raw log tabs are open, in
  their order among the bottom panel's tabs, and which tab of the panel is selected, together with
  the run consoles. The reloaded page opens each raw log tab again, reads it from the start, and
  selects the one that was selected.
- **Not remembered.** The fold state of the entries and the scroll position are not kept: a
  reloaded tab shows its entries folded, failures unfolded, and follows from the end.
- **Closing.** Every raw log tab has the close mark `✕`, whether a turn runs or not. Closing the
  tab only removes it: the log stays on the server, and the panel goes away with its last tab. A tab
  closed while a turn of its chat runs is not opened again for that turn, neither by the chats the
  page follows nor by a reload. The next turn opens it again.

## Menu entry

The *chat* section of the chat's setup menu holds the `≡ Raw log` entry, after the session and
conversation entries. It is enabled whether or not a turn runs. It opens the chat's raw log tab
where none is open, or selects the open one, and shows the bottom panel. This is how a chat whose
turns ended before the page loaded, or whose tab was closed, gets its log back.
