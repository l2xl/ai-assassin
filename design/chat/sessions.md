# AI chat sessions

The terms every other chat design, the API and the tool prompts are read by.

## Terms

- **AI chat** — the human-like dialog of a client with an AI, in general.
- **AI chat session** — one exact AI chat, bound by its beginning message (usually the client's)
  *Conversation* is its synonym, and so is *subagent*
  or *agent run*: a run of an agent is one session. The connector's own session token is a detail
  of a session, renewed inside it without ending it (a new session token after a fold, a connector
  handover), never a session in this sense.
- **Turn** — one act of a participant of the session, usually a message sent to the AI, together
  with the work answering it. Turns are numbered within their session, from 1.
- **Seed context** — what a session is given ahead of its first turn; how it is set up depends on
  the AI connection (the skills and tools reach Claude Code another way than an API connection)..
- **Context-bound session** — a session whose seed context renders the project's syngate graph
  focused on one item, its anchor.
- **Off-context session** — a session whose seed context holds no syngate graph: the run of an
  agent of the prompt library above that agent's prompt alone.
- **Verdict agent** — a special-purpose agent the user never sees as a chat (`match`, `scan`):
  one harness judgement called through the same API as an agent, with no session, no
  address and no tab. Its exchanges are recorded in the wire log of the session it serves.

## Invariants

1. **Every context-bound session is processed apart.** An item holds any number of sessions;
   each has its own log, turn numbering, queue, connector session, setup, pruning and scan state
   and wire log, and runs one turn at a time. The sessions of one item run in parallel like those
   of different items; nothing of one session is queued into another.
2. **A delegated run is a session of its own.** An agent call naming an item always begins a new
   session of that item and never continues one that is open — neither the item's live session
   nor an earlier delegated one. Only the agent call that names a session it started sends a
   further message into it.
3. **An off-context run is part of no context-bound session.** It is a session of its own; the
   session that started it holds a link to it and the report it was answered, never its messages,
   steps or transcript.

## Addresses

| what | address | counted |
|---|---|---|
| context-bound session | `<UID>/<s>` | `s` per item, from 1, never reused |
| off-context session | `<agent>/<s>` | `s` per project, from 1, never reused |
| turn | `<session>:<n>` | `n` per session, from 1 |

`ASSASSIN-UI/3:2` is the second turn of the third session of `@ASSASSIN-UI`; `commit/7:1` the
first turn of the project's seventh off-context session, a run of the `commit` agent. An agent
name is lowercase and a UID starts with a capital, so the two never collide. The address is the one
name of a session and of a turn everywhere: the synthetic API, the wire log, the log tool,
the agent tool, a step linking another session, the page's tabs.

## The sessions of an item

- **Live session.** One session of an item is its *live* one: the session the item's block shows
  and the user's messages typed there go to. An item whose live session holds no message has an
  empty one, which takes its number when its first message is sent; an empty session is reused,
  never filed.
- **Filed sessions.** Every other session of the item — an earlier conversation of the user, a
  delegated run, ended or running — stands behind the live one and is listed by `▾`, each with
  who began it (the user, or the turn that delegated it). Making one the live session files the
  live one in its place; a session whose turn runs is joined as it is.
- **Begun by.** A session records its origin: `user`, or the address of the turn that began it.
- **Removed item.** The sessions of an item removed from the tree are dropped with it; an
  off-context session is dropped by the user closing its tab for good (`✕ Delete chat`).

## Delegated sessions

`{"tool": "agent", "uid": "AREA-010"}` begins a new session of `@AREA-010`, begun by the calling
turn, in the setup the call gives over the caller's. Its first message is the call's prompt — the
standing instruction without one — and its first turn runs at once. The target's live session and
its other sessions go on untouched, so a busy item refuses nothing; only a call naming the calling
session's own item is refused, since the turn making it is the work.

The call is answered with the session's address and its delegation report: `- agent AREA-010
(session AREA-010/4): <report>`; a `background` one with `started in the background (session
AREA-010/4)`. The calling session's log holds the agent step — its item, the session's address,
the prompt and the report when available — as a link to the session, never a copy of its steps.
While a foreground launch, explicit wait or follow-up awaits a child, the parent can take newer
user input. The report resumes the current conversation once, after any request in flight, as a
delegation result rather than user input. Background completion alone starts no parent request.

Two more forms of the agent call address a session the calling session began, by its address —
any other session is refused:

- **Status.** `{"tool": "agent", "session": "AREA-010/4"}` tells its state (`working`, `waiting`,
  `failed`, `stopped`, `blocked`), its turn count and the reply of its last ended turn. With
  `"wait": true` the call is awaited like a delegation until the turn the session runs ends, and
  is answered with that turn's delegation report; on a session running none it answers at once.
- **Message.** `{"tool": "agent", "session": "AREA-010/4", "prompt": "…"}` sends the prompt as the
  session's next message: its next turn where none runs, a queued message of the running one
  otherwise. It is awaited and answered as a delegation is — the report of the turn that took the
  message — or, marked `background`, at once.

An off-context session is addressed the same way (`"session": "commit/7"`).

## Off-context sessions

Every run of a non-verdict agent of the prompt library is a session `<agent>/<s>`. Its seed context
is the agent's prompt alone; its log, turns and wire log are its own. A run started from another
session records that session (`from`), whose permissions cover it and where its recommendations
are asked.

- **Started independently.** The main panel's `＋` opens a local draft. Its first message starts
  `chat/<s>` with origin `user`, using the draft's setup and the next project-wide off-context
  number. It has no item, anchor or source session (`from: null`), and leaves no link in any chat.
  The chat has the project's offered tools, skills and callable agents under its own permissions.
  No item view enters the starting prompt. Calls can read or delegate to an item by explicit UID;
  `@` has no referent, and adding an item requires an explicit parent.
- **Started by a call.** The calling session's log holds the agent step as a link, as for a
  delegated session, and the call is answered with the report.
- **Started by a matched message or `⎇ Commit with AI`.** The message becomes the first message of the
  off-context session; the session it was typed in keeps one link line naming the agent and the
  session's address, outside its exchange — no turn of it runs and nothing of the run enters its
  connector session.
- **Going on.** The user may write on in an off-context session: every message is a further turn
  above the same agent prompt.

## The chats API

The page reads and drives the sessions through the `synthetic` component of the backend API, a
command naming a session by `session`, its address, or by `uid`, the item whose live session it is:

- `GET /api/synthetic/chats` → `{version, chats, live}`: `chats` maps every
  session's address to its snapshot — `address`, `uid` (the anchor, `null` off-context), `agent`
  (the agent's name, off-context only), `number`, `origin`, `from` (off-context), `log`, `turn`
  (the address of the running turn or `null`), `steps`, `queue`, `agents`, `state`, the setup —
  and `live` maps every item having sessions to the address of its live one. A filed session with
  no running turn travels as its summary alone (`filed: true`, `started`, `title`, `messages`,
  `origin`, `state`) until a page asks for it whole with `GET /api/synthetic/chat/<address>`. Every
  change after the snapshot reaches the page as a `chat` event of its subscription, never by a poll.
- `send` starts a turn: `uid` addresses the item's live session, `session` any session by its
  address; `fresh` begins a new session of the item first. `independent: true` starts a new
  off-context chat with a nonblank message and no `uid`, `session` or `name`. Further sends use
  the returned `session` address. While a turn of the session runs the
  message is queued. → `{session, turn: "<session>:<n>"}`. `stop` stops a turn by its `turn`.
- `setup`, `cuts`, `remove`, `reset`, `erase`, `withdraw` and `prune` change the session named;
  `begin` files the item's live session behind a new empty one and `resume` — the address of a
  filed session of the item — makes that one live.
- A step linking a session carries its address as `session`: an `agent` step, a link line of the
  log (`role: "link"`).

## Store

`assassin_chats.json` keeps the sessions by address, each with its number, origin and log, and the
live session of every item. A store of the earlier shape — one record per item holding the live
conversation, the filed ones and turns numbered per item — is migrated when it is read: every
conversation becomes a session numbered in start order, the live one last; the turns of each are
renumbered from 1 in the order of its log, and what names a turn by its number — the prune
verdicts and switches — is renumbered with them.

## Wire log

One wire log per session: its entries carry the turn addresses of that session alone, the entries
of a verdict agent among them. The exchanges of a delegated or off-context session are recorded in
its own log; the starting session's log holds the decision that began it, naming its address. A
wire file of the earlier per-item layout stays readable as that item's legacy log
(`<UID>/legacy`), listed with the item's sessions and never appended to.
