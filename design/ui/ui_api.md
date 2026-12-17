# UI API

The page talks to the server through one API split by the server's components, and through nothing else. It covers the
exchange of the page and the server only: how the harness reaches the tree, how a tool runs a command or how the AI edits
an item are the server's own and never pass through it. Whatever changes the server's state — the page, a turn, a run, an
edit on disk, a checkout — the page learns of it through this API alone, the cause hidden behind it.

## Components

| Component | What the page has of it |
|---|---|
| `frontend` | the page shell, the session, the engine: its state, reload and stop, the page version served |
| `syngate` | the tree: items, their statuses and features, the documents they link and the sources they list; their edits; the runs of `test`, `review` and `clear` |
| `synthetic` | the chats: their logs, setups, queues and turns, the wire log of every session, the model services |
| `runtime` | the jobs a run started: their consoles and their ends |

The page never names a project path of its own accord: a file reaches it as a document an item links or a source it
lists, read and saved through `syngate` under that item, and git reaches it as status facts of the tree — an item whose
review waits on uncommitted changes, uncommitted changes present at all — never as a file list or a git call. A path
neither linked nor listed by the item it is asked under is refused.

Every REST query and every socket command is a thin translation onto the server's own operations, the ones the
harness and the command line reach too: the API adds no behaviour of its own beyond addressing, versioning and
delivery, so a feature is stated and tested where it is implemented and its API only where it is exposed.

## Two transports

- **REST for snapshots.** A `GET` under the component's prefix (`/api/<component>/…`) returns the whole state the page
  needs of it to render, stamped with the component's `version`. The page loads the empty shell (`GET /`), then the
  snapshots it shows, then opens the sockets; nothing else goes over REST, and no REST request is held open.
- **A WebSocket per component for every update, both ways.** `GET /api/<component>/ws` upgrades to the component's
  socket: commands go up, their replies and the component's events come down. A tab holds at most one socket of each
  component, four in all, however many chats, documents and consoles it shows: everything of a component is multiplexed
  over its socket. The components stay apart down to the connection, so each comes and goes on its own and can later be
  served from a process or a host of its own.
- **Upload, the one exception.** Content too large to go up as one socket message — a new file the page adds — is
  `POST`ed to `/api/upload` first, which keeps it under a short handle for a while; the socket command then names the
  handle instead of carrying the content. Downloads need no such exception: a blob of the wire log is a snapshot read.

## Connection budget

A browser grants a host about six HTTP/1.1 connections at once, shared by every tab of the origin, while WebSockets are
counted apart, in the hundreds. The API is laid out so the page never waits on that pool:

- **No long-held request.** Every wait — a turn's end, a console's output, a wire log's next entry, a change of the
  tree — is an event on a socket, never a long poll or an event stream over HTTP, so the pool only ever carries short
  snapshot reads, uploads and the page's own assets.
- **Bounded reads.** The page runs at most four REST requests at once, the others waiting their turn in its queue, so a
  burst — every open file and session re-read after a reconnect — leaves a connection free for the rest.
- **One socket per component per tab.** The page opens a component's socket when it first needs the component and
  keeps it while the tab lives; a subscription is counted by its users on the page and leaves the socket when the last
  one goes, the socket itself staying.
- **Server bound.** The server holds at most a fixed number of sockets per component, refusing one more with close code
  1013 (try again later), which the page answers by retrying after a pause; an abandoned socket is found by an
  unanswered ping and closed.
- **Slow readers.** Every socket has a bounded queue of events to send; a socket whose queue overflows has its pending
  events of a subscription dropped and replaced by one `snapshot` event, so a slow tab neither holds the server's memory
  nor misses state.

## The socket

- **Session.** The first message is `{"op": "hello", "token": …}`, answered with the server's `boot` id; anything
  before it, or a wrong token, closes the socket. The loopback and token fences of the server stand for the sockets as
  for every request.
- **Envelope.** Every message names its `op`; the component is the socket's own. A command carries an `id` of the
  page's choosing, unique on the socket; its reply carries the same id as `re`, with `ok` and the `result`, or `ok:
  false` with the `error` and the HTTP-style `status` it would have had over REST. Every command is answered, once.
- **Subscription.** `{"op": "subscribe", "since": v, …}` asks the component's events after version `v` — the version of
  the snapshot the page holds — narrowed by the arguments the component takes (a session, a job). The server sends
  every event after `v` it still keeps, then each new one as it happens; when `v` is older than what it keeps it sends
  one `snapshot` event, the whole state at its version, and goes on from there. Nothing between the snapshot and the
  subscription is lost. A subscription is named by its arguments: subscribing the same ones again renews it, and
  `unsubscribe` with them ends it.
- **Events.** `{"event": kind, "version": n, …}`, each version of a component greater than the one before, carrying the
  keys a subscription narrows by (a session, a job) — a `snapshot` event the subscription's arguments. The events
  carry the new state, never a bare "changed" the page would have to fetch.
- **Reconnection.** A socket lost is opened again and its subscriptions renewed from the last version the page holds; a
  new `boot` id in the hello's answer makes the page read every snapshot anew. A command whose reply never came is not
  resent blindly: the page reads the state the events bring and decides.
- **Ordering.** A socket keeps the order its component sent. Across components there is no order: each event stands
  on its own version, so the page never relies on a tree event coming before the chat step that tells of it.

## The channels

- **frontend** — commands `reload` (the engine restarted in place) and `stop`; events `engine` (its state), `page`
  (another page version is served: the tab reloads itself) and `boot` (a new server process: every snapshot is read
  anew).
- **syngate** — commands `edit` (an item's fields, with the `base` they had), `create` (optional `tests` binding names:
  `[]` for none, `[""]` for the default, omitted for the default only when the parent's test feature is on), `move`, `delete`, `rename`,
  `save` (a document or source of an item, with its `base`, or an upload's handle), `run` (`test`, `review` or `clear`
  over items, answered with the id of the `runtime` job it started); events `tree` (the model at its new version, after
  any change: an edit, a run's records, a file changed on disk, a commit) and `document` (a document or source of an item
  the page subscribed changed).
- **synthetic** — commands `send` (a message: a turn started, queued while one runs, `interrupt` stopping it, `retry`
  resending a failed one), `stop`, `release`, `withdraw` (a queued message), `setup` (a session's connector, model, effort,
  permissions, behaviour), `cuts` (the spans of a message folded out), `remove` (a failed turn's message), `reset`,
  `erase`, `begin`, `resume` and `prune` (a step or the reply of a logged turn pruned out of the session or returned);
  events `chat` (a session's state), `step` (a step a running turn appended), `wire` (entries the wire log of a
  subscribed session appended) and `services` (the current routes and setup progress when the first setup's step changes).
  A command names its session by `session`, its address, or by `uid`, the item whose live session it is (`begin` and
  `resume` by `uid` alone, `resume` naming the filed one as `session`), a turn by `turn`, a message of the log or the
  queue by `index`; `send` carries `text` and the setup keys, `stop` `send`, `release` `answer`, `cuts` `cuts`, `prune`
  `turn`, `step` and `pruned`. The first `send` from an independent draft carries `independent: true` in place of
  a session or item and returns the new session's address. A
  subscription takes no argument — the `chat` events of every session — or a `session` — its `chat`, `step` and `wire`
  events —, `services` reaching both. A `chat` event carries the session's state but its log, and of the log only the
  messages from the first one changed on (`log_from`), so a step or a state change never resends a long log; a
  session leaving its address is told as `gone`.
- **runtime** — command `cancel`; events `output` (lines of a subscribed job's console, with their offset) and `end`
  (its return code). A job is started by the component whose operation it runs, never by the page naming a command.
