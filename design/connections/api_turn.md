# API connection turn

A turn is one streamed `POST <base_url>/chat/completions` request per round of the exchange:

- **Messages.** A context-bound chat uses its stored seed context as the `system` message.
  An off-context chat such as `commit` or `test` uses its named prompt. The session's earlier
  messages follow, then the new `user` message. Context updates precede the user's text in
  a context-bound chat. With media parts — the user's attachments or a WebSurf
  screenshot — that message's content is the text part followed by one content part each, of the
  part's kind as the media design names it (`image_url`, `file`, `input_audio`), its data a `data:`
  URL or the base64 bytes; a part the model's declared `media` does not take never reaches the request.
- **Effort.** The chosen effort goes as `reasoning_effort` when the model lists it, including the
  literal string `"none"`. If the chosen effort has a token budget, the request also sends
  `reasoning_budget_tokens`.
- **Output budget.** The request sends the resolved output limit as `max_tokens`. A completion cut
  at that limit fails the turn.
- **Library.** With `text` delivery, the default prompt heads a context-bound chat's seed context.
  It lists skills on request and includes the offered tool definitions. A `skill` call returns
  the skill's text as the next prompt. Off-context chats use their named prompt's selection
  of skills and tools plus the default tools.
- **Chat answer.** The connection first offers the chat's calls as `tools` and reads function
  calls from the response. If the server refuses them or `tools` is off, `structured` enables
  the chat's answer schema (`synthetic.answer_schema`). The schema
  goes as `response_format` `{"type": "json_schema", "json_schema": {"name": "answer", "schema": …}}`,
  its description dropped since the system prompt already carries the tool texts. llama.cpp turns the
  schema into a grammar the model's content keeps to. A structured answer can be one JSON envelope —
  bare or in one fenced block — or a bare sequence covering the entire content. Each envelope follows
  the same rules: a non-empty `calls` list is a batch even with `kind: text`; with no calls or an empty
  list, `kind: text` must carry nonblank text unless that dispatch returned valid media. `kind: calls` requires a non-empty list. All calls are
  validated together before any run, and all text is kept in order: commentary in a `message` step
  when there are calls, the reply otherwise. A malformed tail or a competing call block is refused.
  A model ignoring the schema can still use the fenced `syngate` carrier the tool call skill describes.
  A gateway does not enforce the schema on
  every model — Claude models behind MixRoute answer in prose and fenced blocks whatever
  `response_format` says — and such a model may write a remark, or leak its native tool-use markup
  (`<invoke …>`), beside its one call block: the block alone is the answer and the remark, the markup
  taken out, a `message` step; two blocks stay refused. Markup naming a tool (`<invoke name="shell">`) with no call block
  beside it is the model's calls written where the harness does not read them: the answer is refused back to the model, asking for
  the block, instead of ending the turn as a text reply with the calls unrun. With `structured` off, no schema is sent.
- **Format fallback.** Providers behind one gateway hold different subsets of `response_format`. A request
  the server refuses for it — a `400` or `422` whose message names `response_format` or `json_schema`, or
  a generic `invalid_request` a channel's own validator raises against the schema, in an HTTP reply or a
  stream error event — goes again with the schema in the strict form OpenAI requires, then without a
  schema; any other refusal fails the turn at once. The strict form lists every property of an object as
  required, an optional one taking `null` besides, gives every `const` and `enum` its `type`, closes every
  object, and merges the call shapes into one call object — `tool` the enum of every tool, the fields of
  all of them — since a strict decoder writes the keys in its own order and cannot tell shapes apart by a
  `tool` it writes last; a map of free keys, like a test setup's `env`, has no closed form and is declared
  as a JSON string, which the tree call reads back as the mapping. The fields a strict answer fills with
  `null` are dropped and each tool's required fields are checked when the answer is parsed. The connection
  keeps the form that served per model for as long as the server runs, so OpenAI models go strict and
  DeepSeek's without a schema from their second turn on, answering through the fenced `syngate` block.
- **Native output.** `media.output` on the model or connection supplies the requested `modalities` beside text. For example, `{"id":"artist","media":{"output":["image/png"]}}` asks for text and image. Gateway extensions differ: declare only formats the endpoint supports. In `choices[].delta` (SSE) or `choices[].message` (JSON), `content` may mix text and complete inline parts. `image_url`, `video_url` and `file.file_data` carry base64 data URLs, not remote links. The `images`, `videos`, `files` and `media` arrays can also carry inline parts. Audio chunks in `audio.data` use the configured audio format; `audio.transcript` supplies missing text. Invalid or undeclared parts fail the dispatch.
- **Streaming.** `stream` is on, with `stream_options.include_usage`. The model's exposed reasoning
  (`reasoning_content`, or `reasoning`, in the deltas) is a `reasoning` step, announced as it grows.
  The closing usage chunk's `prompt_tokens` and `completion_tokens` make the turn's closing `usage`
  step, with its wall time. The API reports no cost in the answer, so `cost_usd` stays empty.
- **Errors.** An HTTP error status fails the dispatch as a connection error naming the connection's
  label, the status and the API's own message (`error.message` of the body). So does an `error`
  object in the stream, an answer cut off without content, or a network failure — a certificate the
  connection does not trust among them. MixRoute's statuses are its
  [error codes](https://mixroute.ai/docs/faq/error-code.md).
