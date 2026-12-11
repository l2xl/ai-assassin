# Model services

The Orchestrator owns no model. Every **role** it needs one for is served by a list of **model
locators**, best first — each the connection, model and, for an agent, effort of a model of any
connection of the `connections` section, local or external:

- **embed** — text to vector, the connection's `POST /embeddings`. A multilingual model, since the
  items are English and the messages need not be. Item vectors are kept in the server's memory alone, by the
  hash of the embedded text, per connection and model: never written to disk.
- **rerank** — a cross-encoder scoring (message, statement) pairs, the connection's `POST /rerank`.
  It is not part of the OpenAI API: llama.cpp and several providers serve it. What a model serves is
  said by `serves` (`chat`, `embedding`, `reranking`) on the model's entry, else on its connection's,
  chat without either: one connection may serve models of every kind, and a model serving no chat
  stays out of the chats' model menu.
- **every off-context agent** of the library by its name — the verdict agents `match`, `scan` and
  `prune`, and the agents doing work: `commit`, `test`, `explore`, `history`.

## Model ranking

The lists are not written in the settings: the **rank agent** — a verdict agent of the library —
makes them. It is given every connection — the configured ones and the built-in ones, the local
models' among them — each with its models, what each serves, its `family`, `tier`, `strengths` and
efforts, and the roles, each with what it needs: the kind of
model and, for an agent, its description. It answers, for every role, at most three model locators
best first: the cheap and quick ones for the narrow judgements a turn waits on (`match`, `scan`), a
stronger one where the work is real (`commit`, `explore`), the embedding and reranking models among
the connections serving them.

- **On the chat's own model.** The ranking runs on the connection, model and effort of the chat
  whose turn first needs a role: no model has to be named for it, the one the user chose answers it.
- **Once per configuration.** It runs at the first turn after the server starts and at the first
  turn after the `connections` settings changed, and is kept in the server's memory in between; every
  later turn uses it as it stands. A change of the connections read between two turns is noticed by
  the next one.
- **Checked, not trusted.** A locator naming a connection that is not configured, a model its
  connection does not offer or a kind its connection does not serve is left out. The model that
  ranked closes the list of every agent role it is not already in, so an agent always has a model
  that just answered. A role no configured connection can serve — `embed` and `rerank` without a
  connection serving embeddings or reranking — is **unserved**: the phases needing it run without
  its signal, and the diagnosis names it.
- **A failed ranking** — the ranking model not answering, or answering no ranking — fails the turn at
  its *model ranking* phase; the next turn ranks again.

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
next locator. The rank agent may name it for a connection that tells load states.

## No health check

Nothing is probed ahead of a call and nothing blocks a chat: a role is known to work by its calls
alone. A message is always dispatched; what fails is told by the turn that failed, at its phase.

**Diagnosis.** `GET /api/synthetic/services` and the `assassin-status` command read the same picture:
the ranking — each role with its locators, the unserved ones, the model that ranked and when — the
failure of the last ranking where it failed, and every chat that is not idle with what it is asked,
its queued messages and its running or held turn.
