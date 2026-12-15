# Wire log

The wire log is the harness's raw record of what crossed every API boundary of a chat session: what the
Orchestrator sent to a model service or an AI connection, what came back as it came, and what failed.
It is a journal for the user and for whoever debugs the harness. Nothing in the harness reads it back
to decide anything, and no AI tool reads it. It sits beside the conversation log and never replaces it.

## Why the chat log cannot serve

The chat log (`assassin_chats.json`, the `Chat` records) is the page's view of the exchange. Its
shape follows what the page shows and what the next session is built from, not what was sent:

- **It is folded, not raw.** A turn's steps are what `turn_steps` and the connections make of the
  stream: the reasoning deltas joined into one growing step, the text held back until the next event
  tells message from reply, a calls answer parsed into a `calls` step, a subagent's transcript read
  back afterwards. The event lines themselves, the request bodies, the response format a request
  went with and the status of a refusal are gone once the step is built.
- **Whole exchanges are missing.** The chat log omits retries after a load refusal, response format
  fallbacks, the embedding and rerank calls used to measure files and the probes of a role that
  moved on. The harness's exchanges with private orchestrator agents such as `match` and `scan`
  appear only in the wire log for diagnostics. They create no separate chat and leave no message
  or step in chat history. Of the system prompts sent across rounds, the chat log keeps only the
  one composed at the session's start (`keep.context`).
- **It is rewritten, not appended.** The whole file is written at once, debounced. Cuts, manual
  pruning, the removal of a failed turn's message, `erase`, a `resume`, a rename and a filed
  conversation all change what was recorded. A turn in flight is never part of the record
  (`Chat.record` leaves it out), so a crash in the middle of a turn loses its steps, and those are
  the turns that most need a look.
- **It is the AI's own reading.** The log tool reads the chat record, with
  folded text and dropped results withheld. Raw payloads in it would flood those reads and put back
  what the user took out.

So the wire log is its own record: append-only, raw, written as it happens, and outside the AI's reach.

## Layering

Three layers record, each the part of an exchange only it can see:

1. **Orchestrator** (`assassin_ui`: `start_turn`, `chat`, `_session_context`, `_match`,
   `run_verdict`, `_scan_hold`, `_settle_setup`, `_permit`). It records the turn
   path: the message that opened the turn, every decision it took before or between rounds, every
   round handed to a connection with the system prompt and text as handed over, the answer as it
   came back (before `parse_reply`), the refusal of a malformed answer, and the reply or error that
   closed the turn.
2. **Model services and agents** record each call's role, locator, request and raw result.
   `services.post` covers embedding and reranking. `synthetic.verdict` records calls to private
   orchestrator agents and `synthetic.query` records calls to visible off-context agents such as
   `commit` and `test`.
3. **AI connections** (`api_connection.dispatch` / `stream`, `claude_code_connector.dispatch`). It
   records the wire itself: HTTP bodies and streamed lines, or the CLI's argv, input and output.

One recorder, `wirelog`, serves all three. A layer never takes a log argument. The Orchestrator
binds the recorder to the turn (session address and turn address) for the thread running it. Every
thread it starts for that turn carries the binding over explicitly. A subagent, whether context-bound
or off-context, binds its own session and turn. A layer that finds no binding records nothing.
Calls outside any turn belong to no chat and go to the server's error output alone.

A round can appear at several layers. The Orchestrator's `dispatch` entry says what the harness
asked. For a visible off-context agent, the agent's `request` also records the prompt and input
sent to its chosen model. The connection's `request` entries say what the provider was actually
sent, with one entry per attempt and none where the turn stopped before sending. For Claude Code
the CLI composes the provider request itself, so its argv and input are the deepest wire the harness
has. The layers share their large payloads through blobs, so the duplication costs a reference.

## Entry format

An entry is one JSON object on one line:

```json
{"n": 214, "at": 1764331201.482, "turn": "SYNTHETIC-WIRE/2:7", "kind": "request",
 "origin": "connection mixroute", "target": "POST https://…/v1/chat/completions",
 "answers": null, "stage": null, "payload": {"blob": "3f9c…", "size": 182334, "type": "json"}}
```

- `n`: the entry's number in its session, 1 up. It counts on across turns and server
  runs, so `after=n` reads are exact. A restart takes the next number from the file's last line.
- `at`: wall-clock seconds, the time the entry was made.
- `turn`: the turn address `<session>:<n>` it belongs to. A private orchestrator agent's exchanges
  carry the address of the turn it serves. A visible off-context agent's exchanges carry its own
  turn address, for example `commit/7:1`.
- `kind`, one of:
  - `message`: the user's or a parent turn's message that started the turn, or a queued message
    delivered between rounds.
  - `decision`: an Orchestrator decision: agent match, measured heavy files, context update,
    replay or fork after manual pruning, a setup or permission recommendation and its answer, a
    security scan and how it was settled, the round fuse or the stall closing.
  - `dispatch`: a round handed to a connection: system prompt and text, model, effort, modes,
    session.
  - `request`: one call to a provider, a model service, an agent's model locator or the CLI.
  - `chunk`: one or more consecutive raw lines of a streamed answer, flushed at most every 0.25 s
    and at the stream's end, so the log is live without one entry per token.
  - `response`: the end of a call: status, closing body or exit status, usage.
  - `answer`: what a connection's dispatch returned to the Orchestrator, before parsing.
  - `failure`: see *Failures*.
  - `reply`: the reply or error that closed the turn.
- `origin` and `target` name the sender and recipient, each on one line. Examples include `user`,
  `orchestrator`, `service embed`, `connection <name>`, `cli claude`, a URL with its method and a
  role with its locator (`embed → local/bge-m3`). Both private orchestrator agents and visible
  off-context agents use `agent <name>` as the request's `origin`, for example `agent match` or
  `agent commit`. The `target` names the role and model locator, as in `agents.commit → local/qwen`.
  The response reverses `origin` and `target`.
- `answers`: on a `chunk`, `response` or `failure`, the `n` of the request or dispatch it answers.
  Null otherwise.
- `stage`: on a `failure`, the layer and step that raised it. Null otherwise.
- `payload`: the data as it crossed. Inline JSON below the blob limit. Otherwise
  `{blob, size, type}`, where `type` is `json`, `text` or `lines`.

What a payload holds by layer:

| Layer | `request` | `chunk` | `response` |
|---|---|---|---|
| API connection | the body as sent, response format and retry attempt included, headers less credentials | the `data:` lines as received | HTTP status; for a refusal, its body |
| Claude Code | argv, the system prompt file's text, the stream-json user message written to stdin | stdout event lines verbatim | exit status, the last 40 lines of stderr |
| Embed | model, the number of texts and the texts | n/a | the count and dimension of the vectors, never the vectors |
| Rerank | the body as sent | n/a | the raw answer |
| Private orchestrator agent | model, effort, system prompt and text | n/a | the raw answer |
| Visible off-context agent | model, effort, modes, session, system prompt, text and any images | n/a | the raw answer and session ID |

Images in a request are kept in their blob like any payload. They are not summarised: the wire log
holds what was sent.

## Store and blob layout

```
<root>/assassin_wire/
    <UID>/<s>.jsonl      one context-bound session's entries, appended, one line each
    <agent>/<s>.jsonl    one visible off-context agent's session, in the same format
    <UID>.jsonl          an item's legacy log of the earlier per-item layout, read as `<UID>/legacy`, never appended to
    blobs/<sha256>       one payload past the limit, written once
```

- The folder sits next to the tree like `assassin_chats.json`, apart from it, and is untracked: it
  joins the server's own files (`UNREADABLE`), so the files, grep and log tools never list, read or
  search it, and git ignores it.
- An entry is appended and flushed as it is made, one `write` of one whole line under a per-chat
  lock, so a crash of the server loses no recorded entry. A torn last line is skipped on reading and
  the next number continues after the last whole one. There is no fsync per entry: a crash of the
  machine may lose the tail the OS still held.
- One file per session. Filing and resuming sessions do not touch it. A rename of the item moves
  the files of its sessions with it. A file is deleted only when its session is dropped — with its
  item, or erased by the user.
- Blobs hold payloads past 4 KiB, named by the sha256 of their bytes and shared across chats. A blob
  already present is not written again. That is what keeps a seed context, resent with every round of
  every turn of a session and recorded at both the Orchestrator and the connection layer, at its size
  once. A blob is written (temporary file, then rename) before the entry naming it, so no entry ever
  points at a missing blob. When a chat is dropped, the blobs no remaining file names are swept.
- There is no rotation in this design. Size is bounded by the blob sharing and by the user dropping
  chats. A size cap per chat is an open question, left for once real logs show the need.

## Credential redaction

Redaction happens in the recorder, before anything is written or hashed into a blob. It covers
`Authorization` and `Proxy-Authorization` headers, any header or JSON key named like a key or a
token (`api_key`, `x-api-key`, `token`, `secret`), and every literal value equal to a key the
settings hold for a connection or model. Each becomes the string `redacted`, and the rest of the
payload is unchanged. The server's own session token and the WebSurf bridge never reach a recorded
exchange. The environment of the `claude` process is not recorded at all.

## Failures

Every failure of a recorded exchange is a `failure` entry: `stage`, `message` and, where there is
one, the request it answers. These cases are covered:

- a connection refused or unreachable (`connection <name>`): refusal status and body, or the
  socket error. A load refusal and a format refusal each get their own failure before the retry's
  new request.
- a malformed answer (`orchestrator parse`): the `protocol_error` and the answer as received.
- a model service call failing on a locator (`service <role>`). The entry names the failed locator
  and the next one to try, if any.
- a connection error for either kind of agent (`agent <name>`). If the harness cannot read a
  private orchestrator agent's answer, it also records the answer as received under that stage.
- a turn failing at a phase (`orchestrator <phase>`): the phase and the diagnosis the turn ends with.
- a turn ended by a stop, a harness bug or an engine restart (`orchestrator stop`,
  `orchestrator interrupted`, `orchestrator restart`).
- a CLI that exits non-zero or without a result event (`cli claude`): exit status and stderr tail.

A failure that surfaces after its turn ends keeps that turn's address and takes the next `n` in
the session, so the file stays in the order things happened.

## Harmless recording

The recorder never raises into an exchange and never changes one. Every write is wrapped. On a failure
(disk full, a folder not writable, a payload that is not serialisable), one line goes to the server's
error output, once per chat and cause until a write succeeds again, and the exchange goes on as if
unrecorded. Recording reads what passes and holds no lock a connection waits on beyond its own
append. A slow disk is the only cost a turn can feel.

## Read API

Two snapshot reads of the `synthetic` component, under the session token like every route, on a
loopback host only:

- `GET /api/synthetic/wire/<session>?after=<n>` returns `{"entries": [...], "last": <n>}`: the
  session's entries numbered past `after` (0 by default), in order, with blob payloads as references,
  at once. A chat without a log answers `entries: []`, `last: 0`. A read never waits for the next
  entry: a subscription of the session on the component's socket hears every new one as a `wire`
  event, carrying the entries as the read gives them.
- `GET /api/synthetic/wire/blob/<sha256>` returns the blob as `{"blob", "json"}` where its bytes
  parse as JSON, else as `{"blob", "text"}`. An unknown or malformed digest is 404.

The reads only read. Nothing clears or edits the log through the API. The log tab of the page
is their reader: it unfolds an entry to its payload and fetches a blob when it is unfolded.

## Out of scope

- Replay or re-sending from the log: it is a journal, not a source of state.
- Showing the log to the AI: the log tool stays on the chat record.
- Server-level exchanges belonging to no chat (start-up probes, rechecks, the first setup).
