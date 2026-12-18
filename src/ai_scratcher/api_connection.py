# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The OpenAI-compatible API connections of the server settings' `connections` section -- MixRoute, a self-hosted llama.cpp server,
as many side by side as configured (`design/connections/open_ai_api.md`)."""

import base64
import http.client
import io
import json
import os
import queue
import re
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

from . import pruning
from . import synthetic
from . import wirelog
from .synthetic import connection_error

# The output budget of a turn when the settings name none: a provider default cuts a long answer of tree calls short, reasoning included.
MAX_TOKENS = 32000
# The efforts a model offers where neither its entry nor the connection declares `efforts`; a gateway takes all five for every model.
EFFORTS = ("low", "medium", "high", "xhigh", "max")
LOAD_RETRIES = 2
TIMEOUT = 600
# Seconds a queried model listing is kept, and the most a listing request may take: the page asks for it at every poll.
LISTING_TTL = 5.0
LISTING_TIMEOUT = 8  # a gateway under load answers its listing in 1.5 to 3 s idle and well past 5 s while it serves a long request
# The load states of a llama.cpp router in which a model needs no load request.
RUNNING_STATES = ("loaded", "loading", "sleeping")
# The owner a llama.cpp server names for its models in its listing.
LOCAL_OWNER = "llamacpp"
# The token budgets of the efforts of a queried llama.cpp model when the listing declares none and no `reasoning_budgets` table is set.
DEFAULT_BUDGETS = {"low": 1024, "medium": 2048, "high": 4096, "xhigh": 8192, "max": 16384}
# The refusals of a llama.cpp router for a model whose load fell over or that is not loaded: the request goes again after a load request.
LOAD_REFUSED_RE = re.compile(r"failed to load|not loaded|not running", re.IGNORECASE)
# The refusals of a server for the answer format it was sent -- the library's functions it takes no `tools` of, a template they need
# (`tools param requires --jinja`), a schema outside OpenAI's strict subset, no json_schema support at all, or a generic invalid request a
# channel's own validator raised against it: the request goes again in the next of FORMATS.
FORMAT_REFUSED_RE = re.compile(r"response_format|json_schema|\btools?\b|tool_choice|jinja|invalid_request|некорректный запрос", re.IGNORECASE)
# The carriers of the answer a request goes with, in the order tried: the library's functions as the request's `tools`, the answer schema
# as the library builds it, its strict form, none -- the answer then a fenced block.
FORMATS = ("tools", "schema", "strict", None)
# Seconds the streamed lines of a request gather before they are recorded as one chunk entry of the wire log.
CHUNK_EVERY = 0.25
JSON_TYPES = {str: "string", bool: "boolean", int: "integer", float: "number"}
SESSION_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
JSON_FENCE_RE = re.compile(r"\A```[a-z]*[ \t]*\n(.*)\n[ \t]*```\Z", re.DOTALL)
WHITESPACE_RE = re.compile(r"\s*")
# The media a model takes and answers with where neither its entry nor the connection declares `media`: the image types, no output.
DEFAULT_MEDIA = {"input": ("image/png", "image/jpeg", "image/gif", "image/webp"), "output": ()}
# The `format` an `input_audio` part names for the audio types it carries; another audio type has none.
AUDIO_FORMATS = {"audio/wav": "wav", "audio/x-wav": "wav", "audio/wave": "wav", "audio/mpeg": "mp3", "audio/mp3": "mp3"}
# The audio setting a request asking for audio goes with where the connection's `audio` names none, and the media type of each format the
# answer's audio may come in.
AUDIO_SETTING = {"voice": "alloy", "format": "wav"}
AUDIO_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "flac": "audio/flac", "opus": "audio/opus", "aac": "audio/aac", "pcm16": "audio/pcm"}


class load_refused(connection_error):
    """The server refused a request because its model failed to load or is not loaded."""


class format_refused(connection_error):
    """The server refused the response format of a request."""


def refusal(kind, message, status, body):
    """The `kind` of connection error for an HTTP refusal, carrying its `status` and `body` for the wire log."""
    err = kind(message)
    err.status, err.body = status, body
    return err


def attempt_context(context, offered, form, schema):
    """Render the text-answer skill in the composed context for the carrier of this request, without changing the saved seed."""
    skill = offered.get('call_tool_text')
    if skill is None or skill.text not in context:
        return context
    head, _, forms = skill.text.partition('\n## Structured\n')
    structured, _, forms = forms.partition('\n## Plain\n')
    plain, _, functions = forms.partition('\n## Functions\n')
    if not structured or not plain:
        return context
    if form == 'tools' and functions:
        return context.replace(skill.text, head.rstrip() + '\n' + functions.strip() + '\n', 1)
    known = synthetic.library_calls(offered)
    examples = [{'tool': 'git', 'command': 'status'}, {'tool': 'git', 'command': 'diff'}, {'tool': 'query', 'uid': '@'},
                {'tool': 'list'}, {'tool': 'log'}, {'tool': 'grep', 'command': '-n TODO'}]
    calls = [call for call in examples if call['tool'] in known and all(key in call for key in known[call['tool']])][:2]
    if form:
        answer = {'kind': 'text', 'text': 'Done.'}
        if calls:
            if form == 'strict':
                fields = schema['properties']['calls']['items']['properties']
                calls = [{key: call.get(key) for key in fields} for call in calls]
            answer = {'kind': 'calls', 'calls': calls, 'text': 'I’ll check.'}
        rendered = structured.strip() + '\n' + json.dumps(answer, ensure_ascii=False)
    else:
        rendered = plain.strip() + ('\n```syngate\n' + json.dumps(calls) + '\n```' if calls else '\nDone.')
    return context.replace(skill.text, head.rstrip() + '\n' + rendered + '\n', 1)


def flat_calls(schema):
    """The answer schema with its call shapes merged into one call object -- `tool` the enum of every tool, the fields of all of them
    optional -- since a strict decoder writing keys in its own order cannot tell shapes apart by their `tool` alone; the required
    fields of each tool stay checked when the answer is parsed."""
    items = schema.get("properties", {}).get("calls", {}).get("items", {})
    if "anyOf" not in items:
        return schema
    fields = {}
    for shape in items["anyOf"]:
        for name, field in shape["properties"].items():
            if name != "tool" and field not in fields.setdefault(name, []):
                fields[name].append(field)
    call = {"type": "object", "properties": {"tool": {"enum": [shape["properties"]["tool"]["const"] for shape in items["anyOf"]]},
                                             **{name: kinds[0] if len(kinds) == 1 else {"anyOf": kinds} for name, kinds in fields.items()}},
            "required": ["tool"], "additionalProperties": False}
    return {**schema, "properties": {**schema["properties"], "calls": {**schema["properties"]["calls"], "items": call}}}


def strict_schema(schema, optional=False):
    """`schema` in the strict form OpenAI requires of a response format: every object listing all its properties as required and no
    others, an optional one taking null besides, and a `const` or `enum` schema carrying its `type`."""
    if isinstance(schema, list):
        return [strict_schema(value) for value in schema]
    if not isinstance(schema, dict):
        return schema
    strict = {key: value if key in ("const", "enum", "required") else strict_schema(value) for key, value in schema.items()}
    if "properties" in strict:
        required = set(schema.get("required") or ())
        strict["properties"] = {name: strict_schema(value, name not in required) for name, value in schema["properties"].items()}
        strict.update(required=list(strict["properties"]), additionalProperties=False)
    if "type" not in strict and "anyOf" not in strict and ("const" in strict or "enum" in strict):
        kinds = sorted({JSON_TYPES.get(type(value), "string") for value in ([strict["const"]] if "const" in strict else strict["enum"])})
        strict = {"type": kinds[0] if len(kinds) == 1 else kinds, **strict}
    if optional:
        if "anyOf" in strict:
            return {**strict, "anyOf": [*strict["anyOf"], {"type": "null"}]}
        kinds = strict.get("type", [])
        strict["type"] = [*(kinds if isinstance(kinds, list) else [kinds]), "null"]
        if "enum" in strict:
            strict["enum"] = [*strict["enum"], None]
    return strict


def without_nulls(value):
    """`value` with every null-valued field of its objects dropped, as a strict answer fills the fields it leaves out."""
    if isinstance(value, dict):
        return {key: without_nulls(field) for key, field in value.items() if field is not None}
    if isinstance(value, list):
        return [without_nulls(field) for field in value]
    return value


def closable_opener(context, cancelled, held):
    """A urllib opener whose connections join `held` as they open, so another thread can shut their sockets down at once; one
    connecting once `cancelled` is set closes before it sends anything."""
    def closable(base):
        class connection(base):
            def connect(self):
                held.append(self)
                super().connect()
                if cancelled.is_set():
                    self.sock.close()
                    raise OSError("turn stopped")
        return connection

    class http_handler(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(closable(http.client.HTTPConnection), req)

    class https_handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(closable(http.client.HTTPSConnection), req, context=context)

    return urllib.request.build_opener(http_handler, https_handler)


def shut(held):
    """Shut down the sockets of the connections `held`, waking a read blocked on them; the server sees the client gone."""
    for connection in list(held):
        sock = connection.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except (OSError, ValueError):
                pass


def default_sessions_dir(name):
    """Where the connection `name` keeps its sessions: `$XDG_STATE_HOME/ai-assassin/<name>`, `~/.local/state` without the variable."""
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ai-assassin" / name


def openai_content(text, images=()):
    """The content of an OpenAI-style user message: the plain text, or, with media parts -- `images` --, its text part followed by the content part of each."""
    if not images:
        return text
    return [{"type": "text", "text": text}, *(content_part(part) for part in images)]


def content_part(part):
    """The chat completions content part carrying a media part by its kind, its bytes as given; a part none carries raises `connection_error`."""
    kind, media_type, name = synthetic.part_kind(part), str(part.get("media_type") or "").strip().lower(), part.get("name")
    if kind == "image":
        return {"type": "image_url", "image_url": {"url": f"data:{media_type};base64,{part['data']}"}}
    if kind == "document":
        return {"type": "file", "file": {"filename": name or "document.pdf", "file_data": f"data:{media_type};base64,{part['data']}"}}
    if kind == "audio" and media_type in AUDIO_FORMATS:
        return {"type": "input_audio", "input_audio": {"data": part["data"], "format": AUDIO_FORMATS[media_type]}}
    raise connection_error(f"{name or 'a part'}: no chat completions content part carries {media_type or 'a part of no media type'}")


def declared_media(value, fallback=None):
    """{input, output} a `media` declaration gives, each the tuple of the types it lists; one it lacks or that is no list is the `fallback`'s
    (`DEFAULT_MEDIA`)."""
    fallback, value = fallback or DEFAULT_MEDIA, value if isinstance(value, dict) else {}
    return {field: tuple(entry.strip().lower() for entry in value[field] if isinstance(entry, str) and entry.strip())
            if isinstance(value.get(field), list) else tuple(fallback[field]) for field in ("input", "output")}


def media_problem(media):
    """The first unsupported declaration, or None for supported inputs and native output kinds."""
    for entry in media["input"]:
        if synthetic.media_kind(entry) == "video":
            return entry
    return next((entry for entry in media["output"] if not synthetic.media_kind(entry) or not (
        synthetic.MEDIA_TYPE_RE.fullmatch(entry) or entry in ("image/*", "audio/*", "video/*"))), None)


def joined_audio(pieces):
    """The base64 of the audio whose pieces, each in base64, a stream returned; `connection_error` for a piece that is no base64."""
    try:
        return base64.b64encode(b"".join(base64.b64decode(piece, validate=True) for piece in pieces)).decode()
    except ValueError:
        raise connection_error("the answer's audio is no base64") from None


class reply_media:
    """Native parts of one completion attempt, released together only once the whole answer is valid."""

    def __init__(self, outputs, audio_format):
        self.outputs, self.audio_format = outputs, audio_format
        self.parts, self.audio, self.transcript = [], [], []
        self.has_audio = False
        self.tools = {}

    def add(self, mime, data, name=None, kind=None):
        """Check an inline payload without fetching or converting it."""
        mime = mime.strip().lower() if isinstance(mime, str) else ""
        if not synthetic.MEDIA_TYPE_RE.fullmatch(mime) or not synthetic.media_kind(mime) or kind and synthetic.media_kind(mime) != kind:
            raise connection_error("invalid media type in API reply")
        if mime not in self.outputs and mime.split('/')[0] + '/*' not in self.outputs:
            raise connection_error(f"undeclared media output: {mime}")
        try:
            if not isinstance(data, str) or not base64.b64decode(data, validate=True):
                raise ValueError
        except ValueError:
            raise connection_error(f"invalid base64 in {mime} reply") from None
        if name is not None and not isinstance(name, str):
            raise connection_error("invalid media filename in API reply")
        self.parts.append({"media_type": mime, "data": data, "name": name or "reply." + mime.split('/')[1]})

    def part(self, block, kind=None):
        """Read a typed inline part or a chat-completions data URL, never a remote link."""
        if not isinstance(block, dict):
            raise connection_error("invalid media part in API reply")
        tag = block.get("type")
        if tag in ("image_url", "video_url", "audio_url"):
            kind = tag.split('_')[0]
        value = block.get("file", block.get(f"{kind}_url", block))
        fields = value if isinstance(value, dict) else {}
        name = fields.get("filename", block.get("name"))
        url = value if isinstance(value, str) else fields.get("url", fields.get("file_data"))
        if url is None:
            self.add(fields.get("media_type"), fields.get("data"), name, kind)
            return
        header, _, data = url.partition(',') if isinstance(url, str) else ('', '', '')
        if not header.startswith('data:') or not header.endswith(';base64'):
            raise connection_error("expected inline base64 media in API reply")
        self.add(header[5:-7], data, name, kind)

    def collect(self, delta, content):
        """Separate the text, complete inline parts and streaming audio of a delta or message."""
        text = delta.get("content")
        if isinstance(text, str):
            content.append(text)
        elif isinstance(text, list):
            for block in text:
                if isinstance(block, dict) and block.get("type") in ("text", "output_text") and isinstance(block.get("text"), str):
                    content.append(block["text"])
                else:
                    self.part(block)
        elif text is not None:
            raise connection_error("invalid API reply content")
        self.functions(delta.get("tool_calls"))
        for key, kind in (("images", "image"), ("videos", "video"), ("files", None), ("media", None)):
            blocks = delta.get(key)
            if blocks is not None:
                if not isinstance(blocks, list):
                    raise connection_error(f"invalid {key} in API reply")
                for block in blocks:
                    self.part(block, kind)
        audio = delta.get("audio")
        if audio is not None:
            if not isinstance(audio, dict):
                raise connection_error("invalid audio in API reply")
            self.has_audio = True
            for key, pieces in (("data", self.audio), ("transcript", self.transcript)):
                if key in audio:
                    if not isinstance(audio[key], str) or key == "data" and not audio[key]:
                        raise connection_error(f"invalid audio {key} in API reply")
                    pieces.append(audio[key])

    def functions(self, pieces):
        """Gather the pieces of the function calls a delta or message holds: each call arrives under its `index`, its name once and its
        arguments in parts, a complete message carrying them whole."""
        if pieces is None:
            return
        if not isinstance(pieces, list) or not all(isinstance(piece, dict) for piece in pieces):
            raise connection_error("invalid tool_calls in API reply")
        for position, piece in enumerate(pieces):
            index = piece.get("index") if type(piece.get("index")) is int else position
            function = piece.get("function") if isinstance(piece.get("function"), dict) else {}
            slot = self.tools.setdefault(index, {"name": "", "arguments": ""})
            if isinstance(function.get("name"), str) and not slot["name"]:
                slot["name"] = function["name"]
            if isinstance(function.get("arguments"), str):
                slot["arguments"] += function["arguments"]

    def called(self):
        """[(function name, its arguments as written)] of the calls gathered, in the order the model made them."""
        return [(slot["name"], slot["arguments"]) for _, slot in sorted(self.tools.items()) if slot["name"]]

    def finish(self):
        """Join independently encoded audio chunks and return all validated parts."""
        if self.has_audio:
            fmt = self.audio_format
            self.add(AUDIO_TYPES.get(fmt, f"audio/{fmt}"), joined_audio(self.audio), f"reply.{fmt}", "audio")
        return self.parts


NO_TEXT = "(no text said)"


def called_text(text, used):
    """The assistant message the session keeps of a response that called functions: its text alone, a neutral line naming no call where it
    had none -- the calls and their results come back in the next user message, so no written form of a call is kept."""
    return text.strip() or NO_TEXT


def function_answer(text, used):
    """The answer of a response that called functions: its calls, the arguments of each read as the JSON object of the call's fields next to
    its `tool` -- unset fields, which a model fills with null, dropped -- and the response's text beside them; arguments that are no JSON
    object make a malformed answer, refused with its reason."""
    calls = []
    for name, arguments in used:
        try:
            fields = json.loads(arguments) if arguments.strip() else {}
        except ValueError as err:
            return synthetic.malformed_answer(called_text(text, used), f"the arguments of the {name} function are not valid JSON: {err}")
        if not isinstance(fields, dict):
            return synthetic.malformed_answer(called_text(text, used), f"the arguments of the {name} function must be a JSON object of its fields")
        calls.append({"tool": name, **{key: value for key, value in without_nulls(fields).items() if key != "tool"}})
    return {"kind": "calls", **({"text": text.strip()} if text.strip() else {}), "calls": calls}


def json_answer(content, verdict=False):
    """The structured answer a content holds: a JSON object, a whole bare sequence of envelopes, or one object ending progress prose."""
    fenced = JSON_FENCE_RE.match(content.strip())
    raw = fenced.group(1) if fenced else content
    try:
        answer = json.loads(raw)
    except ValueError:
        if verdict:
            return None
        raw = raw.strip()
        if not fenced and (sequence := answer_sequence(raw)) is not None:
            return sequence
        return trailing_answer(raw)
    return answer if isinstance(answer, dict) else None


def answer_sequence(content):
    """Fold consecutive envelopes without repairing any member; the harness still validates every call against the round's schema."""
    if not content.startswith(('{', '[')):
        return None
    decoder, start, texts, calls = json.JSONDecoder(), 0, [], []
    while start < len(content):
        try:
            envelope, end = decoder.raw_decode(content, start)
        except ValueError:
            if not start and not synthetic.CALL_SHAPE_RE.match(content):
                return None  # ordinary prose can start with a brace
            reason = ("competing answer envelope and call block: send one answer" if synthetic.CALL_BLOCK_RE.search(content, start)
                      else "expected only consecutive answer envelopes: invalid JSON or trailing content")
            return synthetic.malformed_answer(content, reason)
        next_start = WHITESPACE_RE.match(content, end).end()
        if (not start and not synthetic.CALL_SHAPE_RE.match(content) and not content.startswith(('{', '['), next_start)
                and not (isinstance(envelope, dict) and envelope.keys() & {'kind', 'calls', 'tool'})):
            return None  # a JSON example beginning ordinary prose
        if not isinstance(envelope, dict):
            return synthetic.malformed_answer(content, "expected an object in answer sequence")
        envelope = without_nulls(envelope)
        try:
            text, batch = synthetic.split_reply(envelope)
        except synthetic.protocol_error as err:
            return synthetic.malformed_answer(content, f"invalid envelope in answer sequence: {err}")
        if batch is None:
            if not text.strip():
                return synthetic.malformed_answer(content, synthetic.EMPTY_ANSWER)
        else:
            if not isinstance(batch, list) or not batch or not all(isinstance(call, dict) for call in batch):
                return synthetic.malformed_answer(content, "invalid calls envelope in answer sequence: expected a non-empty list of calls")
            calls.extend(batch)
        if text:
            texts.append(text)
        start = next_start
    return {"kind": "calls" if calls else "text", "text": "\n\n".join(texts), **({"calls": calls} if calls else {})}


def trailing_answer(content):
    """The answer object -- one holding `kind` -- that ends `content` behind prose, the prose joined ahead of its text; else None. A gateway
    joins the progress notes a model streams before its answer into the same content."""
    decoder = json.JSONDecoder()
    consumed, previous = 0, False
    for start in (match.start() for match in re.finditer(r'\{\s*"', content)):
        if start < consumed:
            continue
        try:
            answer, end = decoder.raw_decode(content, start)
        except ValueError:
            continue
        consumed = end  # a nested object belongs to this value, not to the response as a whole
        if "kind" not in answer:
            continue
        if synthetic.CALL_BLOCK_RE.search(content, end):
            return synthetic.malformed_answer(content, "competing answer envelope and call block: send one answer")
        if end == len(content):
            if previous:
                return synthetic.malformed_answer(content, "competing answer envelopes: send one answer object")
            prose = content[:start].strip()
            if synthetic.CALL_BLOCK_RE.search(prose):
                return synthetic.malformed_answer(content, "competing call block and answer envelope: send one answer")
            text = answer.get("text")
            if text is not None and not isinstance(text, str):
                return synthetic.malformed_answer(content, "the answer's text must be a string")
            return {**answer, "text": " ".join(part for part in (prose, text) if part)}
        previous = True
    return None


# The kinds of model a connection or a model entry may say it `serves`; a model serving no `chat` is offered to no chat.
KINDS = ("chat", "embedding", "reranking")


def declared_kinds(value, default=("chat",)):
    """The kinds a `serves` declaration names -- a kind or a list of them -- in order; `default` while it names none."""
    named = [value] if isinstance(value, str) else value if isinstance(value, list) else []
    kinds = tuple(dict.fromkeys(kind for kind in named if kind in KINDS))
    return kinds or tuple(default)


def declared_place(entry):
    """{family, tier} a model entry declares: its `family`, a non-empty string, and beside one its `tier`, a number -- nothing otherwise."""
    family, tier = entry.get("family"), entry.get("tier")
    if not (isinstance(family, str) and family.strip()):
        return {}
    return {"family": family.strip(), **({"tier": tier} if isinstance(tier, (int, float)) and not isinstance(tier, bool) else {})}


def api_message(label, body, status, key=None):
    """The bounded, single-line provider diagnostic of an HTTP or streamed error."""
    try:
        parsed = wirelog.redact(json.loads(body))
        error = parsed.get("error", parsed) if isinstance(parsed, dict) else parsed
        detail = ": ".join(str(error[k]) for k in ("code", "message") if error.get(k) is not None) if isinstance(error, dict) else ""
        detail = detail or (error if isinstance(error, str) else json.dumps(error, ensure_ascii=False))
    except ValueError:
        detail = body
    detail = wirelog.redact_text(detail.replace(key, wirelog.REDACTED) if key else detail)
    detail = " ".join("".join(c if c.isprintable() else " " for c in detail).split())
    return f"{label} {status}: {detail[:1021] + '...' if len(detail) > 1024 else detail or 'no message'}"


def strengths_line(value):
    """The strengths of a configured model as one line, its whitespace collapsed; None for anything but a string with text in it."""
    return (" ".join(value.split()) or None) if isinstance(value, str) else None


def valid_budget(budget):
    """Whether a token budget is a positive integer, excluding booleans."""
    return type(budget) is int and budget > 0


def declared_efforts(holder, fallback):
    """The efforts a settings entry declares: the strings of its `efforts` list in order, () for `efforts: null`, else `fallback`."""
    if "efforts" in holder and holder["efforts"] is None:
        return ()
    efforts = holder.get("efforts")
    return tuple(effort for effort in efforts if isinstance(effort, str)) if isinstance(efforts, list) else fallback

def advertised_efforts(declaration):
    """The listed choices in order, () when effort is ignored, or None without a usable declaration."""
    if not isinstance(declaration, dict):
        return None
    if declaration.get("mode") == "ignored":
        return ()
    values = declaration.get("values")
    return tuple(value for value in values if isinstance(value, str) and value.strip()) if isinstance(values, list) else None


class api_connection:
    """The AI connection `name` to an OpenAI-compatible chat completions API, set up by its entry of the `connections` section of the
    server settings that `config` reads at every use; the conversation is a session file of the connection's own."""
    library_delivery = "text"
    # Its one call mode, Raw command: the shell calls of its answers run through the harness only while it is on.
    modes = {"bash": synthetic.BASH_MODE}
    # Seconds between two announcements of a growing reasoning step.
    announce_every = 0.25

    def __init__(self, name, cwd=None, config=None, sessions_dir=None):
        self.name = name
        self.cwd = cwd
        self.config = config or (lambda: {})
        self.sessions_dir = sessions_dir
        self.halted = set()
        # (model, whether functions are offered) -> the form of FORMATS its server last took
        self.formats = {}
        self._listing = (None, 0.0, ({}, False))
        self._lock = threading.Lock()

    # -- setup ------------------------------------------------------------

    def read_config(self):
        config = self.config()
        return config if isinstance(config, dict) else {}

    @property
    def label(self):
        return self.label_of(self.read_config())

    def label_of(self, config):
        label = config.get("label")
        return label if isinstance(label, str) and label.strip() else self.name

    def setup(self):
        """(settings entry, {model id: {name, efforts, key, state, strengths, media}}) as the settings read now give them, a `query` entry's models listed by
        its server, each with the `budgets` of its efforts; a model's `media` is its entry's declaration, else the connection's, else `DEFAULT_MEDIA`."""
        config = self.read_config()
        efforts = declared_efforts(config, EFFORTS)
        media = declared_media(config.get("media"))
        listed, serves = config.get("models"), declared_kinds(config.get("serves"))
        if listed == "query":
            return config, {model: {**spec, "media": media, "serves": serves} for model, spec in self.queried(config).items()}
        models = {}
        for entry in listed if isinstance(listed, list) else ():
            if isinstance(entry, str) and entry:
                models[entry] = {"name": entry, "efforts": efforts, "key": None, "state": None, "media": media, "serves": serves}
            elif isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
                models[entry["id"]] = {"name": str(entry.get("name") or entry["id"]), "key": entry.get("api_key"), "state": None, "strengths": strengths_line(entry.get("strengths")),
                                       "efforts": declared_efforts(entry, efforts),
                                       "media": declared_media(entry.get("media"), media), "serves": declared_kinds(entry.get("serves"), serves),
                                       "context_window": entry.get("context_window"), **declared_place(entry)}
        return config, models

    def queried(self, config):
        """{model id: spec} from the cached listing, with efforts and budgets resolved against the current settings."""
        listed, local = self.listed(config)
        table = config.get("reasoning_budgets")
        configured = ({effort: budget for effort, budget in table.items() if isinstance(effort, str) and valid_budget(budget)}
                      if isinstance(table, dict) else None)
        declared = declared_efforts(config, None)  # () -- `efforts: null` -- turns effort off whatever the listing advertises
        fallback = tuple(configured) if configured is not None else EFFORTS if declared is None else declared
        budgets = DEFAULT_BUDGETS if configured is None and local else configured or {}
        models = {}
        for model, spec in listed.items():
            advertised = spec["efforts"]
            models[model] = {**spec, "name": model, "key": None, "efforts": () if declared == () else fallback if advertised is None else advertised,
                             "budgets": dict(budgets if advertised is None else configured or {})}
        return models

    def listed(self, config):
        """({model id: state, advertised efforts and output limit}, whether the server is llama.cpp) from `GET <base_url>/models`.
        A failed refresh keeps the prior listing for the same base URL, key and CA without extending its lifetime."""
        key = self.api_key(config)
        stamp = (self.base_url(config), key, json.dumps(config.get("ca")))
        with self._lock:
            kept, at, listing = self._listing
            if kept == stamp and time.monotonic() - at < LISTING_TTL:
                return listing
        models, local = {}, False
        if stamp[0]:
            request = urllib.request.Request(stamp[0] + "/models", headers={"Accept": "application/json", **self.auth(key)})
            try:
                with self.open(request, LISTING_TIMEOUT, config) as response:
                    body = json.loads(response.read())
                for entry in body.get("data") or () if isinstance(body, dict) else ():
                    if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]:
                        status = entry.get("status")
                        state = status.get("value") if isinstance(status, dict) and isinstance(status.get("value"), str) else None
                        limit = entry.get("max_output_tokens")
                        models[entry["id"]] = {"state": state, "efforts": advertised_efforts(entry.get("reasoning_effort")),
                                               "max_output_tokens": limit if valid_budget(limit) else None}
                        local = local or state is not None or entry.get("owned_by") == LOCAL_OWNER
            except (OSError, ValueError, connection_error):
                if kept == stamp and listing[0]:
                    return listing
                models, local = {}, False
        with self._lock:
            self._listing = (stamp, time.monotonic(), (models, local))
        return models, local

    def loaded_model(self):
        """The first model the server's listing, read anew, reports `loaded`; None while it reports none or tells no load states."""
        self.forget_listing()
        models, _ = self.listed(self.read_config())
        return next((model for model, spec in models.items() if spec["state"] == "loaded"), None)

    def forget_listing(self):
        with self._lock:
            self._listing = (None, 0.0, ({}, False))

    @property
    def models(self):
        return tuple(self.setup()[1])

    @property
    def efforts(self):
        return tuple(dict.fromkeys(effort for spec in self.setup()[1].values() for effort in spec["efforts"]))

    def base_url(self, config):
        url = config.get("base_url")
        return url.strip().rstrip("/") if isinstance(url, str) else ""

    def root_url(self, config):
        """The server root a llama.cpp router's model endpoints are at: the base URL without its trailing `/v1`."""
        url = self.base_url(config)
        return url[:-3] if url.endswith("/v1") else url

    def declares_key(self, config):
        return "api_key" in config or "api_key_env" in config

    def api_key(self, config):
        """The connection's key: `api_key`, else the variable `api_key_env` names, else None."""
        key = config.get("api_key")
        if isinstance(key, str) and key.strip():
            return key.strip()
        env = config.get("api_key_env")
        return (os.environ.get(env, "").strip() or None) if isinstance(env, str) and env else None

    def model_key(self, config, spec):
        """The key a turn of the model `spec` goes with: the model's own, else the connection's."""
        own = (spec or {}).get("key")
        return own.strip() if isinstance(own, str) and own.strip() else self.api_key(config)

    @staticmethod
    def auth(key):
        return {"Authorization": f"Bearer {key}"} if key else {}

    @staticmethod
    def reasoning_budget(config, effort, spec=None):
        """The token budget for `effort`, a positive whole number: the one the `budgets` of a queried model `spec` give, else the connection's
        `reasoning_budgets`; None for an effort the table does not name, an entry that is no such number, or no table."""
        table = spec["budgets"] if spec and "budgets" in spec else config.get("reasoning_budgets")
        budget = table.get(effort) if isinstance(table, dict) else None
        return budget if valid_budget(budget) else None

    def available(self):
        """Whether the page offers the connection to the chats: it has a base URL, a chat model to offer and the key it declares."""
        config, models = self.setup()
        return bool(self.base_url(config) and any("chat" in spec["serves"] for spec in models.values())
                    and (not self.declares_key(config) or self.api_key(config)))

    def settings(self):
        """The connection as the page and service inventory read it: its chat models under `models`, those serving no chat -- an embedding
        or reranking model -- under `services`, each with the kinds it `serves`."""
        config, every = self.setup()
        models = {model: spec for model, spec in every.items() if "chat" in spec["serves"]}
        model = config.get("default_model") if config.get("default_model") in models else next(iter(models), None)
        efforts = models[model]["efforts"] if model else ()
        effort = config.get("default_effort") if config.get("default_effort") in efforts else "medium" if "medium" in efforts else next(iter(efforts), None)
        return {"label": self.label_of(config), "library": self.library_delivery,
                "models": [{"id": model_id, "name": spec["name"], **({"serves": list(spec["serves"])} if len(spec["serves"]) > 1 else {}),
                            "efforts": list(spec["efforts"]), **{field: spec[field] for field in ("family", "tier") if field in spec}, **({"state": spec["state"]} if spec["state"] else {}),
                 **({"strengths": spec["strengths"]} if spec.get("strengths") else {}), "media": {field: list(types) for field, types in spec["media"].items()}}
                           for model_id, spec in models.items()],
                "services": [{"id": model_id, "name": spec["name"], "serves": list(spec["serves"]), **{field: spec[field] for field in ("family", "tier") if field in spec},
                              **({"state": spec["state"]} if spec["state"] else {}), **({"strengths": spec["strengths"]} if spec.get("strengths") else {})}
                             for model_id, spec in every.items() if model_id not in models],
                "efforts": list(self.efforts), "default": {"model": model, "effort": effort}, "modes": [dict(mode) for mode in self.modes.values()]}

    # -- transport --------------------------------------------------------

    def context(self, config):
        """The TLS context of the connection's requests: the system's certificates plus the PEM files `ca` names, relative to the
        project root; None without `ca`."""
        ca = config.get("ca")
        files = [ca] if isinstance(ca, str) and ca else [entry for entry in ca if isinstance(entry, str) and entry] if isinstance(ca, list) else []
        if not files:
            return None
        context = ssl.create_default_context()
        for name in files:
            path = Path(name) if Path(name).is_absolute() else Path(self.cwd or ".") / name
            try:
                context.load_verify_locations(cafile=str(path))
            except (OSError, ssl.SSLError) as err:
                raise connection_error(f"{self.label_of(config)} cannot trust the certificate {name}: {err}") from None
        return context

    def open(self, request, timeout, config):
        return urllib.request.urlopen(request, timeout=timeout, context=self.context(config))

    def load(self, config, key, model):
        """Ask a llama.cpp router to load `model`; True once it took the request. A model loading or loaded already is refused, harmlessly."""
        url, origin = self.root_url(config) + "/models/load", f"connection {self.name}"
        request = urllib.request.Request(url, data=json.dumps({"model": model}).encode("utf-8"), method="POST",
                                         headers={"Content-Type": "application/json", **self.auth(key)})
        asked = wirelog.record("request", origin, f"POST {url}", {"body": {"model": model}})
        try:
            with self.open(request, 30, config) as response:
                wirelog.record("response", f"POST {url}", origin, {"status": getattr(response, "status", None)}, answers=asked)
                return True
        except urllib.error.HTTPError as err:
            wirelog.record("response", f"POST {url}", origin, {"status": err.code, "body": err.read().decode("utf-8", "replace")}, answers=asked)
            wirelog.failure(origin, f"load of {model} refused: {err.code}", answers=asked)
            return False
        except (OSError, ValueError, connection_error) as err:
            wirelog.failure(origin, f"load of {model} failed: {err}", answers=asked)
            return False
        finally:
            self.forget_listing()

    def select(self, model):
        """Load `model` at once when the connection is a llama.cpp router -- its listing reports load states -- and the model is not
        running yet; True when the load was asked for."""
        config, models = self.setup()
        spec = models.get(model)
        if not spec or not spec["state"] or spec["state"] in RUNNING_STATES:
            return False
        return self.load(config, self.model_key(config, spec), model)

    def interrupt(self, ident):
        """End the dispatch the thread `ident` is running at once, its response closed."""
        self.halted.add(ident)

    # -- session ----------------------------------------------------------

    def session_path(self, session):
        label = self.label
        if not SESSION_ID_RE.fullmatch(session):
            raise connection_error(f"{label} session {session!r} is not a session of this connection — start a new session")
        return Path(self.sessions_dir or default_sessions_dir(self.name)) / f"{session}.json"

    def read_session(self, session):
        path, label = self.session_path(session), self.label
        try:
            messages = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise connection_error(f"{label} session {session} is gone — start a new session") from None
        if not isinstance(messages, list):
            raise connection_error(f"{label} session {session} is unreadable — start a new session")
        return messages

    def write_session(self, session, messages):
        path = self.session_path(session)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(messages, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, path)

    def rewrite_session(self, session, rewrite):
        """Store the messages of `session` as `rewrite` makes them of those it holds: the session is the harness's own, so turn pruning cuts
        it in place."""
        self.write_session(session, rewrite(self.read_session(session)))

    def turn_span(self, session, rounds):
        """{session, start, rounds, tokens}: where the turn that ended `session` after `rounds` rounds stands among its messages -- the index of
        its first one -- None where the session holds fewer; the tokens of its last request are the usage step's to tell."""
        start = len(self.read_session(session)) - 2 * rounds
        return {"session": session, "start": start, "rounds": rounds, "tokens": None} if rounds > 0 and start >= 0 else None

    def replay_session(self, session, turns, block=None, now=None, force=False):
        """Bring the pruning settled for `turns` -- {turn, span, steps, reply, verdicts, was} each, from the earliest changed turn on -- into the
        stored session in place, where the pruning worth has it: its cache expired -- the session file last written `pruning.CACHE_TTL` seconds
        ago -- or the cut at least what the messages from that turn on resend, or `force`d by a switch set by hand. -> ("rewritten", session),
        None while the change waits."""
        messages = self.read_session(session)
        first = turns[0]["span"].get("start") if turns else None
        if type(first) is not int or not 0 <= first <= len(messages):
            return None
        out = messages
        for record in turns:
            span = record["span"]
            if type(span.get("start")) is int and type(span.get("rounds")) is int:
                out = pruning.rewrite(out, record["turn"], record["steps"], record["verdicts"], span["rounds"], start=span["start"], was=record.get("was"))
        held, sent = pruning.tokens(messages[first:]), pruning.tokens(out[first:])
        try:
            last = self.session_path(session).stat().st_mtime
        except OSError:
            last = None
        if not force and not pruning.worth(held - sent, sent, last, time.time() if now is None else now):
            return None
        self.write_session(session, out)
        return "rewritten", session

    # -- turn -------------------------------------------------------------

    def read_stream(self, config, opener, request, timeout, lines, cancelled, seen=None):
        """Put every complete SSE (event name, data) into `lines`, then None, the response status into `seen`; a failure goes in as
        its `connection_error`, a refusal for a model that did not load as `load_refused`, one of the response format as `format_refused`,
        a refusal carrying its status and body."""
        label = self.label_of(config)
        try:
            with opener.open(request, timeout=timeout) as response:
                if seen is not None:
                    seen["status"] = getattr(response, "status", None)
                if response.headers.get_content_type() == "application/json":
                    lines.put(("", response.read().decode("utf-8-sig", "replace")))
                    lines.put(None)
                    return
                event, data = "", []
                for raw in io.TextIOWrapper(response, encoding="utf-8-sig", errors="replace"):
                    if cancelled.is_set():
                        return
                    line = raw.removesuffix("\n")
                    if not line:
                        if data or event == "error":
                            lines.put((event, "\n".join(data)))
                        event, data = "", []
                        continue
                    field, _, value = line.partition(":")
                    if field == "event":
                        event = value.removeprefix(" ")
                    elif field == "data":
                        data.append(value.removeprefix(" "))
            lines.put(None)
        except urllib.error.HTTPError as err:
            text = err.read().decode("utf-8", "replace")
            message = api_message(label, text, err.code, request.get_header("Authorization", "").removeprefix("Bearer "))
            refused = (load_refused if LOAD_REFUSED_RE.search(message)
                       else format_refused if (err.code in (400, 422) or err.code == 500 and "jinja" in message) and FORMAT_REFUSED_RE.search(message)
                       else connection_error)
            lines.put(refusal(refused, message, err.code, text))
        except connection_error as err:
            lines.put(err)
        except (OSError, ValueError) as err:
            lines.put(connection_error(f"{label} is unreachable: {getattr(err, 'reason', None) or err}"))

    def stream(self, config, key, body, timeout, halted, on_step, started, note=None, heard=None):
        """(content, finish reason, usage) of one streamed request, its reasoning announced as a growing step and the prompt progress a
        llama.cpp router reports as a growing prompt step; a stop fails it at once, the connection shut down even before an answer began.
        `heard` collects native parts from streamed deltas or a complete JSON message.
        The wire log records the request -- its body as sent, its headers and the `note` of its response format and attempt --, the `data:`
        lines as received in chunks, and its response or, for a refusal, its status and body, then the failure."""
        url, origin = self.base_url(config) + "/chat/completions", f"connection {self.name}"
        target = f"POST {url}"
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream", **self.auth(key)}
        request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST", headers=headers)
        asked = wirelog.record("request", origin, target, {"body": body, "headers": headers, **(note or {})})
        lines, cancelled, held, seen, received = queue.Queue(), threading.Event(), [], {}, []
        opener = closable_opener(self.context(config), cancelled, held)
        threading.Thread(target=self.read_stream, args=(config, opener, request, timeout, lines, cancelled, seen), daemon=True).start()
        if heard is None:
            heard = reply_media((), AUDIO_SETTING["format"])
        content, reasoning, prompt, usage, announced, finish, flushed = [], None, None, None, 0.0, None, time.monotonic()

        def stream_refusal(text, status):
            """The error of a refusal inside the stream: `format_refused` while a response format was sent and the server names it -- a
            channel's own validator rejecting the schema -- so the request goes again in the next form, else `connection_error`."""
            message = api_message(self.label_of(config), text, status, key)
            return format_refused(message) if ("response_format" in body or "tools" in body) and FORMAT_REFUSED_RE.search(text) else connection_error(message)

        def flush(due=False):
            nonlocal flushed
            if received and (not due or time.monotonic() - flushed >= CHUNK_EVERY):
                wirelog.record("chunk", target, origin, list(received), answers=asked)
                received.clear()
                flushed = time.monotonic()
        try:
            while True:
                try:
                    line = lines.get(timeout=0.1)
                except queue.Empty:
                    line = ""
                event = ""
                if isinstance(line, tuple):
                    event, line = line
                    if event:
                        received.append(f"event: {event}")
                    received.extend(f"data: {part}" for part in line.split("\n"))
                flush(due=True)
                if halted():
                    raise connection_error("turn stopped")
                status = f"{seen['status']} stream error" if seen.get("status") is not None else "stream error"
                if event == "error":
                    raise stream_refusal(line, status)
                if line == "":
                    continue
                if isinstance(line, connection_error):
                    raise line
                if line is None or line == "[DONE]":
                    break
                try:
                    chunk = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error") is not None:
                    raise stream_refusal(line, status)
                usage = chunk["usage"] if isinstance(chunk.get("usage"), dict) else usage
                progress = chunk.get("prompt_progress")
                if isinstance(progress, dict) and isinstance(progress.get("total"), int):
                    if prompt is None:
                        prompt = {"kind": "prompt", "processed": 0, "total": 0, "cached": 0, "seconds": 0.0, "at": round(time.monotonic() - started, 2)}
                    prompt.update(processed=progress.get("processed") or 0, total=progress["total"], cached=progress.get("cache") or 0,
                                  seconds=round((progress.get("time_ms") or 0) / 1000, 2))
                    on_step(prompt)
                for choice in chunk.get("choices") or ():
                    if isinstance(choice, dict):
                        finish = choice.get("finish_reason") or finish
                    if not isinstance(choice, dict):
                        continue
                    delta = choice.get("delta") or choice.get("message") or {}
                    if not isinstance(delta, dict):
                        raise connection_error("invalid API reply message")
                    thought = delta.get("reasoning_content") or delta.get("reasoning")
                    if isinstance(thought, str) and thought and (reasoning is not None or thought.strip()):
                        if reasoning is None:
                            reasoning = {"kind": "reasoning", "text": "", "at": round(time.monotonic() - started, 2)}
                        reasoning["text"] += thought
                        if time.monotonic() - announced >= self.announce_every:
                            announced = time.monotonic()
                            on_step(reasoning)
                    heard.collect(delta, content)
        except connection_error as err:
            flush()
            if getattr(err, "status", None) is not None:
                wirelog.record("response", target, origin, {"status": err.status, "body": err.body}, answers=asked)
            wirelog.failure(origin, str(err), answers=asked)
            raise
        finally:
            cancelled.set()
            shut(held)
        flush()
        wirelog.record("response", target, origin, {"status": seen.get("status"), "finish": finish, "usage": usage}, answers=asked)
        if reasoning is not None:
            on_step(reasoning)
        return "".join(content), finish, usage

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=lambda: False, library=None, images=(),
                 agent=None):
        """(answer, session id) of one streamed chat completion: the seed context is the system message, the messages of `session` --
        a fresh one without it -- follow, then the text with its `images`. The answer is the structured answer the content holds when
        `structured` is on, the answer schema of the prompt `library` going as the response format, else the content as text. A
        request refused because its model did not load goes again after a load request, up to `load_retries` times. The reasoning the
        stream exposes grows as a reasoning step, the usage chunk closes the turn as a usage step, and the session is written only once
        the answer is in. A stop -- `stopped`, or `interrupt` of the dispatching thread -- fails the dispatch at once as a connection
        error, before the request is sent if it comes that early."""
        config, models = self.setup()
        spec = models.get(model) or {}
        label, ident, started = self.label_of(config), threading.get_ident(), time.monotonic()
        key = self.model_key(config, spec)
        on_step = on_step or (lambda step: None)
        halted = lambda: stopped() or ident in self.halted
        self.halted.discard(ident)
        try:
            if not self.base_url(config):
                raise connection_error(f"{label} has no base URL: set `connections.{self.name}.base_url` in the server settings")
            if self.declares_key(config) and not key:
                env = config.get("api_key_env")
                raise connection_error(f"{label} has no API key: set `connections.{self.name}.api_key` in the server settings"
                                       + (f" or the environment variable {env}" if isinstance(env, str) and env else ""))
            media = spec.get("media") or declared_media(config.get("media"))
            if bad := media_problem(media):
                raise connection_error(f"{label} declares {bad} for {model}, which no request carries: a settings problem -- mend the `media` of `connections.{self.name}`")
            if halted():
                raise connection_error("turn stopped")
            history = self.read_session(session) if session else []
            asked = {"role": "user", "content": openai_content(text, images)}
            limit = config.get("max_tokens")
            if not valid_budget(limit):
                limit = spec.get("max_output_tokens") or MAX_TOKENS
            body = {"model": model, "messages": [{"role": "system", "content": context}, *history, asked], "stream": True,
                    "stream_options": {"include_usage": True}, "max_tokens": limit}
            if effort and effort in spec.get("efforts", ()):
                body["reasoning_effort"] = effort
                budget = self.reasoning_budget(config, effort, spec)
                if budget:
                    body["reasoning_budget_tokens"] = budget
            if any(spec["state"] for spec in models.values()):
                # a llama.cpp router reads a long prompt silently: its progress keeps the request alive and shows on the page
                body["return_progress"] = True
            kinds = list(dict.fromkeys(synthetic.media_kind(entry) for entry in media["output"]))
            if kinds:
                body["modalities"] = ["text", *kinds]
            if "audio" in kinds:
                setting = config.get("audio") if isinstance(config.get("audio"), dict) else {}
                body["audio"] = {**AUDIO_SETTING, **{name: value for name, value in setting.items() if isinstance(value, str) and value}}
            library = synthetic.read_library(library)
            offered = library if agent is None else synthetic.agent_library(agent, library, 'text')
            schema = None
            if config.get("structured", True) is not False:
                if agent is not None and synthetic.is_verdict(agent):
                    schema = agent.schema  # Orchestrator agents return JSON directly to the harness.
                else:
                    schema = {name: value for name, value in (synthetic.answer_schema(library) if agent is None else synthetic.agent_schema(agent, library)).items()
                              if name != "description"}
                if agent is None or not synthetic.is_verdict(agent):
                    schema["properties"] = {**schema["properties"], "text": {**synthetic.STRING, "description": "The reply with kind text, or optional commentary beside the batch with kind calls"}}
            timeout = config.get("timeout") if isinstance(config.get("timeout"), (int, float)) and config["timeout"] > 0 else TIMEOUT
            retries = config.get("load_retries") if type(config.get("load_retries")) is int and config["load_retries"] >= 0 else LOAD_RETRIES
            verdict = agent is not None and synthetic.is_verdict(agent)
            # the library's functions go as the request's tools, the carrier the model is trained on, unless the connection turns them off
            functions = [] if verdict or config.get("tools", True) is False else synthetic.function_tools(offered)
            forms = [form for form in FORMATS if form is None or (form == "tools" and functions) or (form != "tools" and schema)]
            memory = (model, bool(functions))
            form = forms.index(self.formats[memory]) if memory in self.formats and self.formats[memory] in forms else 0
            while True:
                for field in ("response_format", "tools"):
                    body.pop(field, None)
                effective = forms[form]
                shape = strict_schema(flat_calls(schema)) if effective == 'strict' else schema if effective == "schema" else None
                if effective == "tools":
                    body["tools"] = functions
                elif effective:
                    body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": shape}}
                body['messages'][0]['content'] = attempt_context(context, offered, effective, shape)
                try:
                    for attempt in range(retries + 1):
                        try:
                            heard = reply_media(media["output"], body.get("audio", AUDIO_SETTING)["format"])
                            reply, finish, usage = self.stream(config, key, body, timeout, halted, on_step, started,
                                                               {"format": forms[form] or "none", "attempt": attempt}, heard)
                            break
                        except load_refused:
                            if attempt == retries or halted():
                                raise
                            self.load(config, key, model)
                    break
                except format_refused:
                    # a gateway serves models of providers holding different subsets of the schema: each model keeps the form its server took
                    if not forms[form] or halted():
                        raise
                    form += 1
            self.formats[memory] = forms[form]
        finally:
            self.halted.discard(ident)
        parts = heard.finish()
        if parts and finish != "length":
            on_step({"kind": "media", "parts": parts, "at": round(time.monotonic() - started, 2)})
        if not reply.strip():
            reply = "".join(heard.transcript)
        usage = usage or {}
        details, prompt_tokens = usage.get("prompt_tokens_details"), usage.get("prompt_tokens")
        window = spec.get("context_window")
        if not valid_budget(window):
            window = config.get("context_window")
        measurement = {"context_tokens": prompt_tokens, "context_window": window} if (
            type(prompt_tokens) is int and prompt_tokens >= 0 and valid_budget(window)) else {}
        elapsed = round(time.monotonic() - started, 2)
        on_step({"kind": "usage", "seconds": elapsed, "cost_usd": None, "input_tokens": prompt_tokens,
                 "cached_tokens": details.get("cached_tokens") if isinstance(details, dict) else None,
                 "output_tokens": usage.get("completion_tokens"), "at": elapsed, **measurement})
        if finish == "length":
            raise connection_error(f"{label} cut the answer at its output limit of {body['max_tokens']} tokens: raise `max_tokens` of the connection {self.name}")
        used = heard.called()
        if not reply.strip() and not parts and not used:
            raise connection_error(f"{label} answered without content")
        session = session or uuid.uuid4().hex
        self.write_session(session, [*history, asked, {"role": "assistant", "content": called_text(reply, used) if used else reply}])
        if used:
            return function_answer(reply, used), session
        answer = without_nulls(json_answer(reply, verdict)) if effective == "tools" or config.get("structured", True) is not False else None
        return (reply if answer is None else answer), session
