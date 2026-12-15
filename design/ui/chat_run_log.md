# Chat run log

The chat run log — the log tab, as the page captions it — shows the wire log of one chat session in
the page: every entry the harness recorded at the API boundaries of the session, in the order of
the log. It is a tab of the bottom tab panel, next to the test run consoles, and a reader only. The
page never edits or clears the log, and nothing the tab shows goes back to the AI. Its only source
is the read API of the wire log design: the entries read of a session from a number on, its next
entries told by the `wire` events of the session's subscription, and the blob read for a payload
too large to travel inline.

## The tab

- **One tab per session.** Its caption is `<address> log` (`AREA-010/4 log`, `commit/7 log`), cut
  and whole in its tooltip like every tab caption. It holds the session's whole log across its
  turns: a later turn adds to the same tab and never opens another, and another session of the
  same item or off-context agent has a tab of its own.
- **Opening.** The tab opens by itself, selected and shown (the bottom panel unfolded where it was
  folded), when a turn of the session starts from this page and when the page finds a turn of a
  session it shows running, at load or in the chats it follows. Where the tab is already open, it
  is only selected. When a turn starts a subagent, whether context-bound or off-context, its log
  opens on demand from the subagent's chat setup menu (see *Menu entry*).
- **Mark.** The tab carries a spinner while a turn of the session runs and no mark otherwise. A turn
  that ended on a failure leaves `✗` until the next turn starts.
- **Rename and removal.** The log moves with its session to the item's new UID, but the tab does
  not follow a rename: the tab of the old address keeps the entries it already shows, reads nothing
  more and is headed by `session removed`, and the session's `≡ Log` entry opens a tab under the new
  address, reading the whole log from its start. A tab whose session was removed behaves the same
  way.
- **Legacy log.** The wire log an item kept before sessions had logs of their own is the item's
  legacy log, `<UID>/legacy`, opened from the `▾` list of the item's sessions and read like any.

## Views

The tab's head line holds a switch of three views — a radio group `raw`, `formatted`, `chat` —
switched at any time, the entries read once and shown by the chosen view. A newly opened tab takes
`formatted`; the choice is the tab's own and is kept with the open tabs across a reload. The live
follow, the order of the entries, the turn separators and the failure marks are the same in all
three.

### Raw

The log as it is. An entry is one row, folded by default to its header line:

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
or with Enter or Space on the focused header. An unfolded entry shows its payload verbatim: JSON
indented by two spaces with its strings left as they are, text as it is, lines one per line. The
rows use the console's monospace face and colors; no markdown is rendered, and no text is
interpreted, linked or shortened.

### Formatted

The same entries, each parsed and laid out for a human reader.

- **Self-documenting labels.** The header of an entry leads with a label saying what the entry is
  for, in words, in place of its kind: `user message that began the turn`, `queued message
  delivered`, `orchestrator decision — <what was decided>`, `round handed to <connection> — <model>
  · <effort>`, `claude CLI started`, `HTTP request — POST <host and path>`, `model service call —
  <role>`, `streamed output — N events`, `call ended — HTTP 200` / `process exited — 0`, `answer
  returned to the orchestrator`, `failure — <stage>`, `reply that closed the turn`. The time, the
  outcome and the size follow as in the raw view; the kind, origin and target as recorded stand in
  the header's tooltip.
- **Readable payload.** An unfolded entry shows its payload as a tree, not as a dump: an object as
  rows of key and value, an array as numbered rows, every object and array node foldable on its
  own, folded past the second level until opened. A key the wire formats give a known meaning is
  followed by a dim gloss of it (`system` — `the seed context`, `messages` — `the exchange sent`,
  `argv` — `the command line`, `stdin` — `the message written to the CLI`, `tools`, `usage`,
  `session`, `modes`), and a list of chat messages shows each under its role.
- **Embedded JSON.** A string value that is itself JSON — the arguments of a tool call, a
  structured answer, a line of a stream, the data of a server-sent event — is parsed and shown as
  a tree of its own in place of the string, marked `json`, foldable like any node, to any depth. A
  `chunk` shows its lines one row each, every stream event labelled by what it is (`assistant
  text`, `tool use — <name>`, `tool result`, `thinking`, `result`, an SSE delta by its field) over
  its parsed tree.
- **Large text.** A string holding line breaks or longer than a line is shown as text, not as a
  quoted literal: its line breaks real, its escapes resolved, wrapped to the width, clamped to its
  first lines with its length told and a handle lifting the clamp in place. A command line is shown
  as its words joined, one option per line once it is long.
- Nothing is rendered as markdown or linked; redacted values read `redacted`.

### Chat

The log read as the dialog it records, in the usual chat form and the chat component's message
styles, read-only: the message that began each turn as a user message; every round handed to the
AI as what the AI was sent — the system prompt folded to a line `seed context · <size>`, shown once
per turn and again only where it changed, the text of the round as a message of the harness; what
the AI answered assembled from the stream — its text as AI messages, its reasoning and every tool
call as step lines unfolding to their parsed input and result. A failure appears as an error
message and the reply that closed the turn as the AI's reply. Where the stream is not of a shape
the page knows, the round shows the connection's `answer` entry in its place.

Model service calls, `agent <name>` exchanges and the orchestrator's decisions appear as dim step
lines. Exchanges with private orchestrator agents such as `match` and `scan` appear only as
diagnostics in the log of the turn they serve. They add nothing to chat history and open no
separate chat or log tab. Visible off-context agents such as `commit` and `test` have their own
chat sessions, with `agent <name>` entries in their own wire logs. For these agents, the system
prompt shown under `seed context` comes from the prompt library and contains no DAG seed.

Every message and line names the number of the entry it comes from, and a click on it switches
to the formatted view at that entry. The connection's own requests and responses stand behind
their round and show in the other two views alone.

## Live follow

- **Reading.** An opened tab first reads its session's entries from the start. It then follows the
  `wire` events of its session's subscription on the `synthetic` socket from the version it read,
  appending the entries each carries past the last number it holds. It follows them while the tab is
  open, so a failure reported after its turn ends still appears without a reload. A tab that is
  closed, or whose session was removed, ends its subscription.
- **Order.** Entries stand in the order of their numbers, never sorted by time or grouped by
  layer. A turn address that differs from the entry before it opens a separator line naming the
  turn, so the turns of a session read apart.
- **Failed polls.** A poll that fails is retried after a pause. Meanwhile the tab is headed by
  `log unreachable`, and the heading goes once a poll answers again. No entry is lost, because the
  next poll starts from the last number held.
- **Scrolling.** While the body is scrolled to its end, new entries keep it at the end. Once the
  user scrolls up, the view stays where it is and a `↓ follow` pill on the body's lower edge counts
  the entries that arrived since. A click on the pill returns to the end and resumes following.

## Payloads

- **Blob payloads** are fetched from the blob route at their first unfold — in the chat view, when
  the message built from them is first shown — never before, so a long log costs only its entry
  lines. The fetched text is kept in the tab: a second unfold, another view or another entry
  naming the same blob does not fetch it again. While the fetch runs, the payload reads `loading
  <size>…`. A fetch that fails reads `blob unavailable` with a retry, and the header stays as it was.
- **Large payloads.** In the raw view a payload past 256 KiB is shown up to that size, followed by
  a `show all` control that renders the rest. Its full size stays in the header.
- **Copy.** Every unfolded payload has a copy control that copies the payload's full text as
  recorded, the part not yet shown included, whichever view shows it.

What the log redacted reads `redacted`, as the log holds it. The tab adds no redaction of its own
and removes none.

## Keep

- **Across a reload.** The browser tab remembers, for the session, which log tabs are open, in
  their order among the bottom panel's tabs, each with its view, and which tab of the panel is
  selected, together with the run consoles. The reloaded page opens each log tab again, reads it
  from the start, and selects the one that was selected.
- **Not remembered.** The fold state of the entries and the scroll position are not kept: a
  reloaded tab shows its entries folded, failures unfolded, and follows from the end.
- **Closing.** Every log tab has the close mark `✕`, whether a turn runs or not. Closing the
  tab only removes it: the log stays on the server, and the panel goes away with its last tab. A tab
  closed while a turn of its session runs is not opened again for that turn, neither by the chats
  the page follows nor by a reload. The next turn opens it again.

## Menu entry

The *chat* section of the chat's setup menu holds the `≡ Log` entry, after the session and
conversation entries. It is enabled whether or not a turn runs. It opens the log tab of the session
the chat shows where none is open, or selects the open one, and shows the bottom panel. This is how
a session whose turns ended before the page loaded, one a turn began, or one whose tab was closed
gets its log back.
