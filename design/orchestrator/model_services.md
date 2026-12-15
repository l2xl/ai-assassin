# Model services

The Orchestrator owns no model. Each **service role** has a list of **model locators** in
fallback order. A locator names a connection, a model and optionally an effort. Models come
from built-in connections and the `connections` section.

- **embed** — text to vector, the connection's `POST /embeddings`. A multilingual model, since the
  items are English and the messages need not be. Item vectors are kept in the server's memory alone, by the
  hash of the embedded text, per connection and model: never written to disk.
- **rerank** — a cross-encoder scoring (message, statement) pairs, the connection's `POST /rerank`.
  It is not part of the OpenAI API: llama.cpp and several providers serve it. What a model serves is
  said by `serves` (`chat`, `embedding`, `reranking`) on the model's entry, else on its connection's,
  chat without either: one connection may serve models of every kind, and a model serving no chat
  stays out of the chats' model menu.
- **`commit` and `test`** — one role per visible off-context agent. Without an explicit setup,
  the harness uses the first resolvable `chat` locator for that agent. If none resolves, the
  harness refuses the launch.

The private **orchestrator agents** `match` and `scan` have no inventory routes. Only the
harness calls them, using the originating chat's connection, model and effort.

## Inventory routing

When a role is needed, its candidate list is built from the current connection inventory in
connection and model listing order. Embedding and reranking require their respective served kinds;
off-context agents require chat. A role with no compatible model is unserved. Resolving routes
makes no model judgement and does not change the chat's selected model.

The `orchestrator` section of the settings keeps what is no model: `budget`, `weights`,
`match_threshold`, `rounds`, `recommendations`.

## Fallback

A call of a role tries the locators of its list in order: one failing on a technical fault — the
connection refused or timed out, an HTTP error, a CLI exiting, an answer that is no JSON object of
the role's schema — is made again on the next. The first that answers serves the call; nothing is
remembered between calls, so the next call starts from the head of the list again. The vectors of
one measurement are never mixed: once an embedding call of a turn answered, the turn's later
embedding calls go to that same model. With every locator failed, the call fails with every locator
and its failure — and the turn fails at the phase that made the call.

**Loaded model.** A locator whose model is `@loaded` — `{"connection": "gpu", "model": "@loaded"}` — names
no model of its own but whichever model its connection reports loaded: a llama.cpp router's
listing tells each model's load state, and the first `loaded` one in it serves the role. It is
resolved at every call, so a role follows the model the user switched the server to and never asks
the router to swap a model in for an orchestrator call; while nothing is loaded — or the connection
tells no load states — it fails like a locator that does not answer, and the call moves on to its
next locator.

## No health check

Nothing is probed ahead of a call and nothing blocks a chat: a role is known to work by its calls
alone. A message is always dispatched; what fails is told by the turn that failed, at its phase.

**Diagnosis.** `GET /api/synthetic/services` and the `assassin-status` command read the same picture:
the current `roles` with their locators, reasons for `unserved` roles and non-idle `chats` with
what each is asked, its queued messages and its running or held turn. This is available before the
first message and does not dispatch a model.
