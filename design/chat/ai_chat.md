The chat is a part of the item's content panel rather than a window opened next to it: the block
shows the item's live session. The item's description is the first message of the exchange: it is
shown once, as the content itself, since it is already in the seed context, and the replies follow
it inside the panel (`.block-chat` under the description, the controls at the active block's foot,
`.block-ai`); a block at rest shows none of it.

## Starting a chat

- **By the handle.** A click on the handle of a block at rest activates it with a new conversation,
  the reply line holding the focus — the item's earlier one listed behind its `▾` — unless a turn
  of the item's chat runs, which is joined instead, or the chat is already shown elsewhere in the
  tab, which it then shows too. A click on the handle of an active block changes nothing; its chat is
  hidden by its `▴ done` or `cancel` pill or by Esc.
- **By editing.** The page draws no line between editing the item and chatting about it: the
  editor and the chat are one interaction with one `▴ done`. Entering the editor shows the chat
  with the AI controls at the block's foot — connector · model · effort (`.chat-setup`), the
  permission switches (`.chat-mode`) — so the setup can be chosen before anything is sent; the
  statement is sent by Ctrl/⌘+Enter, the strip holding no send pill while it is edited. Which
  conversation it shows depends on whether a chat is active in the block:

  | Before the edit | The editor shows | Ctrl/⌘+Enter | `▴ done` / Esc | A click outside the block |
  |---|---|---|---|---|
  | no chat shown — none yet, or a hidden one | a new, empty conversation | the saved statement as the first message of a new conversation (`send` with `statement`, `fresh` when a live one holds messages): the old one is filed behind `▾`, nothing asked, nothing erased | saves the item and closes editor and chat; no conversation is begun, filed or sent | saves the item and shows it rendered, the new conversation staying shown; nothing is begun, filed or sent |
  | the chat shown in the block | that conversation | the saved statement announced into it | saves the item and closes editor and chat; the history stays, the change is announced with the next turn | saves the item and shows it rendered, the conversation staying shown; the change is announced with the next turn |

  The block's inside is its statement, its handle and its chat; a menu or popover opened over the
  page and the conflict bar are not outside it, so a press there leaves the edit going.

  The send goes whether the statement changed or not. While a turn of the live session runs the
  send is refused with a notice (`a turn of UID is running — wait for it or stop it`), the editor
  staying open, and the stop pill stands in place of `▴ done`, so Esc ends the edit only; an empty
  statement is refused the same way (`the statement is empty — nothing to send`). Editing alone
  never sends anything.

- **Edit, then reply.** Clicking the reply line right after an edit saves the item, leaves the
  editor with the chat shown and waits for one more message before anything goes to the AI, so an
  edit never fires an exchange by itself.

## Chat height

The active block is one chat view: the item's text with whatever of it is unfolded — the source list,
the file views —, the log of the turns, whatever stands between the log and the reply line (the
session summary, a queued message, the background subagents' header), the reply line and the
controls strip at its foot. Its extent is its margin box: the block with its margins, above and
below it alike the room a chat leaves under its session — a chat tab's bottom padding too —, the
strip at its foot straddling into the bottom one. The extent is measured one way only, in the content panel's own scroll
coordinates against its visible height, and the bound on the block's height and every scroll
bringing the block into view share that one measure. The extent never exceeds the visible height;
only the log scrolls inside it, everything else keeping its natural height.

- **Down first.** While the block fits, it grows downwards as any block does. Once its extent
  reaches the panel's bottom edge, every further growth scrolls the panel by as much, the extent
  ending at the edge and the block growing upwards.
- **Then up to the top.** Once the extent's top reaches the panel's top edge, the block fills the
  visible height and grows no more: the log takes the height the rest leaves and scrolls, following
  its end while it is scrolled to the end and staying where the user scrolled it otherwise.
- **The panel scrolls freely.** The bound limits the block's height only: the user scrolls the panel
  as before, carrying the block out of view, and a growth scrolls the panel only while the block's
  extent ended in view before it.
- **The log keeps its room.** Where the item's own text and file views leave less than a few lines
  of the visible height, the log keeps those few lines and the extent exceeds the visible height,
  the panel scrolling over it as before.
- **Brought into view with its reply line.** When the page gives the block's reply line the focus
  — the block activated, a conversation picked, an edit left for the reply line — the block is
  brought into view as the fit below does.

- **Fit by a double click.** A double click on a free part of the active block's chat — any point
  of the log, the messages and the controls strip that is on no control, link, reply line or
  character of text, the empty end of a line and the gaps between lines counting as free, the
  double click there selecting nothing — scrolls the panel just enough for the block's extent to
  stand within the visible height. An extent taller than the visible height is scrolled so that it
  ends at the panel's bottom edge. A block already in full view does not move. A double click on the block's handle fits it the same way, the handle
  being the one control a double click fits from.

A chat tab is bounded the same way, by the same frame of the chat component: its session fills the visible height of the tab's body, the item thesis at its top, the reply line and the controls strip at its foot, and only the log scrolling between them and following its end.

## Subagents in the chat

- **A subagent is a session of its own.** A session a turn began — delegated to an item through
  the `agent` tool — never writes into the session that began it nor into
  the live session of its item. The starting session's log holds its agent step: the item or agent,
  the session's address, the prompt and, once it ended, the report — no transcript.
- **Subagent links.** The agent step's line names the session and is a link opening it in a chat
  tab, and so is the indicator `.agent-run` (spinner and the session's address) every subagent
  still running shows closing the activity, carrying the mark of that session's chat state.
- **Link lines.** A message the orchestrator matched to an agent, and `⎇ Commit with AI`, leave in
  the session they were started from one line (`.chat-msg.link`, `→ commit/4`) that opens the
  off-context session's tab; the line is outside the exchange.
- **Background subagents leave the chat free.** An `agent` call marked `background` does not hold
  the parent turn: once the turn ends, the chat shows no `■ stop`
  and sends, while a header `N background subagents running` with
  the indicators stays under the log. A background subagent is stopped in its own session; the
  server lists the running ones as `agents` of the chat, each with its session's address. The
  report of one that ended joins the log as an agent message `report of <address>` linking the
  session, without its transcript.

## Interruption

**Interruption.** An unexpected error of the harness ends the turn with a message saying the chat
was interrupted by a bug, not a refusal. A malformed answer of the AI is no such error: it is
refused to the AI as its next prompt, naming what is wrong, within the rounds of the turn.
