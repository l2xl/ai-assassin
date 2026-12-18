# API connection models

A model offers its entry's `efforts`, else the connection's, else `low`, `medium`, `high`, `xhigh`
and `max`. A gateway such as BotHub takes all five for every model: a non-reasoning model ignores
them, and one lacking `xhigh` or `max` runs no worse than at `high`, so the connection never clamps
an effort itself. A model or a whole connection taking no `reasoning_effort` declares
`"efforts": null` (or `[]`): it offers no effort, and its turns go without one. `model` is the
chosen id unchanged.

**Reasoning budget.** A connection's `reasoning_budgets` maps efforts to positive whole token counts.
A turn at a listed effort the table names sends that count as `reasoning_budget_tokens` beside
`reasoning_effort`. An effort omitted from the table goes alone. A llama.cpp server also reads
the budget as `thinking_budget_tokens` and takes it over `--reasoning-budget` for templates that
mark the end of thinking. Strata takes it over the budget in the model's config file. Both end
thinking at the budget and let the model answer from there. Leave the table unset for a gateway
that rejects the field.

**Queried models.** With `"models": "query"` the models are the listing of the server's
`GET <base_url>/models`, asked with the connection's key and kept for a few seconds. If a refresh
fails, the last listing for the same base URL, key and CA still supplies model ids, load states,
effort declarations and output limits. The next call asks the server again. A connection with no
listing to offer stays out of the page until the server answers. A llama.cpp router
(`llama-server --models-dir …`) reports each model's load state (`unloaded`, `loading`, `loaded`,
`sleeping`), which the page shows beside the model's name.

**Queried efforts.** A model's `reasoning_effort.values` gives its choices in the listed order.
PlusVibe lists values for both `native` and `binary` modes. Choosing the advertised string `"none"`
sends it unchanged as `reasoning_effort`. A mode of `ignored` or an empty list gives no choices.
A configured budget table can supply a token count for an advertised effort. With no effort
declaration, the table supplies the choices in table order too; without a table, the connection's
`efforts`, else the five defaults. A server that reports load states or names `llamacpp` as a
model owner gives those efforts, without a table, the budgets 1024, 2048, 4096, 8192 and 16384
tokens of `low` to `max`. A connection's `"efforts": null` overrides every declaration of its
listing: no choices and no `reasoning_effort`.

**Output budget.** Each request uses a positive whole `max_tokens` from the connection settings
if supplied. Otherwise it uses the selected queried model's positive whole `max_output_tokens`,
with 32,000 as the fallback. The budget includes reasoning tokens.

**Router server.** A connection whose listing reports load states is a llama.cpp router; its model
endpoints are at the server root, the base URL without its trailing `/v1`:

- *Immediate load.* Choosing a model in a chat's menu asks the router to load it at once —
  `POST <root>/models/load {"model": id}` — when it is not loaded or loading already, so the load
  runs while the user writes. The router keeps `--models-max` models loaded, unloading the least
  recently used one for a new one.
- *A turn on a loading model.* The router holds a chat request for a model being loaded — or one not
  loaded at all, which it loads first — and answers once the load is done, a queued request for
  another model waiting its turn for the slot. The turn just waits; its `timeout` must cover a load,
  about 40 s for a 20 GB model read from the page cache and more from disk.
- *Prompt progress.* A llama.cpp server sends nothing while it reads a prompt — no headers even — and
  a turn anchored high in the tree carries a long one: the whole tree under the root with its key
  sources is some 200k tokens, which a 27B model on one MI50 reads at about 200 tokens a second,
  slowing as the context grows. A turn on a router asks for `return_progress`, so the server streams
  a `prompt_progress` chunk — tokens processed, total and cached, milliseconds spent — after every
  batch. The connection records them as one `prompt` step growing with the tokens read, which the
  page shows with its percentage, and the bytes keep the request alive: `timeout` counts real
  silence, never the reading of a prompt. A gateway is never sent the field.
- *A load that falls over.* A load stopped before it finished — the model unloaded meanwhile, or its
  process killed — fails the requests waiting on it with `500 … failed to load`, and a router started
  with `--no-models-autoload` refuses a model not loaded with `400 model is not loaded`. Such a
  refusal comes before any answer, so the turn asks for the load and sends the same request again, up
  to `load_retries` times; any other error fails the turn at once.
