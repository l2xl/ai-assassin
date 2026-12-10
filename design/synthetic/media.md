# Media

Media is what an exchange carries besides text: images, documents (PDF), audio and video. It travels as **parts** — with the
user's message to the model, and with the reply back — and every part is judged by its exact media type against what the chosen
model takes, in the harness, before the connection is called.

## The part

A part is `{media_type, data, name}`: the MIME type (`image/png`, `application/pdf`, `audio/wav`), the bytes in base64 and an
optional file name. Its **kind** is read from the type: `image/*` image, `application/pdf` document, `audio/*` audio, `video/*`
video. The `images` a turn carries today — the WebSurf screenshots — are parts of this shape and become the same thing.

**Nothing is re-coded.** The harness never transcribes, converts, resizes or re-encodes a part: it goes to the model as the bytes
it came in, or it is refused. A fallback for a model that does not take a type (speech to text for a text model, a PDF rendered
to page images) is a later step and stands nowhere in this design.

## What a model takes

Every connection reports, in its settings, for each model the media types it accepts as input and those it may answer with:
`media: {input: [...], output: [...]}`, each entry an exact type or a `kind/*` pattern. The page reads it with the models; the
harness reads it for the check.

- **Claude Code.** Input: `image/png`, `image/jpeg`, `image/gif`, `image/webp`, each a base64 `image` block of the stream-json
  user message, as the screenshots already go; `application/pdf` as a base64 `document` block, declared only once a live call of
  the installed CLI shows it takes one. No audio, no video. Output: none — its answer is text.
- **OpenAI-compatible API.** The servers differ, so the settings say it: a model entry, or the connection for all its models,
  declares `media`. A model declaring none takes the four image types above and answers with none, which is what the connection
  does today; a text-only model is declared `input: []`. Input parts go as the chat completions content parts:

  | kind | part |
  |---|---|
  | image | `image_url`, its URL a `data:` URL |
  | document | `file`, `{filename, file_data}` with a `data:` URL |
  | audio | `input_audio`, `{data, format}` — `wav` and `mp3`; another audio type has no format to name and is not sent |
  | video | no part of the API carries it: a declared video type is a settings problem of the connection, and video is accepted by no model in this round |

## The check

One function of the harness decides, for a part and the chosen connection and model, **accepted** or **refused**, and it runs
before the turn's message is prepared for the connection: a message with a refused part starts no dispatch. The refusal names
the part, its media type, the model and what the model does take (`diagram.heic: image/heic is not accepted by sonnet — it
takes image/png, image/jpeg, image/gif, image/webp`). A type the harness cannot read from the part is refused as unknown.

- **A user's message** with a refused part fails as a turn does that could not be prepared: the message is in the log, followed
  by the error, and retry sends it again — after another model was chosen, for one.
- **The page knows earlier.** It holds the same `media` lists, so an attachment the chosen model does not take is marked refused
  on the reply line, with the reason in its tooltip, and the send is held until it is removed or the setup changed. The
  harness's check stays the authority: the page's is its preview.
- **A WebSurf screenshot** for a model that takes no `image/png` is answered without its image, the result line saying that the
  image was withheld because the model takes none.
- **A connection never guesses.** A part reaching a connection that has no carrier for it is a connection error, not a silent
  drop: the check is what keeps it from happening.

## Attaching

The reply line takes files three ways: pasted from the clipboard, dropped on the block, or picked through the attach mark. Each
becomes a chip on the line — name, kind, size, a mark removing it — kept with the draft. The bytes go to the server through the
upload of the backend API, and the `send` command names the handles, the socket never carrying the content. The media type is
the one the browser tells for the file, else the one its name's suffix tells; the server does not sniff the bytes.

Camera and microphone capture, and live streams, are not part of this round: a recording made elsewhere is attached as a file.

## In the log and the session

A message's parts are kept once, by digest, in a media store beside the chats store, the message holding `{media_type, name,
size, digest}` for each. The page shows an image inline, an audio part as a player, any other as a named link; the bytes are
served by digest to a request carrying the session token. The store is out of reach of the AI's file and grep tools, as the
chats store is.

What a connection's own session keeps of a part is that connection's matter. A session started anew from the log — the new
session head — carries the texts, each part standing as one line naming it, never its bytes again.

## Media in a reply

Only an OpenAI-compatible model that declares an output type answers with media, and only audio is specified by the API: such
a model's request carries `modalities: ["text", "audio"]` with the `audio` setting of the connection (`voice`, `format`), and
the audio the stream returns becomes a part of the reply, its transcript the reply's text where the answer holds no other.
Images in a chat completions answer are not part of the API — gateways return them each their own way — so an image output type
is declared and carried only for a server whose answer shape a live call has shown; until then it is refused as a settings
problem. The answer schema and the tool calls are untouched: media is beside the answer, never a field of it.

## Statements this design supersedes

`design/connections/open_ai_api.md` (the model's text alone), `design/connections/api_turn.md` (images only as a WebSurf
screenshot) and `design/tools/websurf.md` (the one case a prompt carries images) are reworded to agree with it.
