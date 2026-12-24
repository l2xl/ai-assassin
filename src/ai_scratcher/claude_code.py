# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The Claude Code connector (`design/connections/claude_code.md`): the local `claude` CLI run non-interactively, its stream-json events
folded into the steps of one turn, the mid-round input and the interruption of that round, the gateway settings of a launch, the skills on
request handed to the CLI as a plugin, and the session it owns -- its transcript read for the spans of its turns and replayed under the
pruning settled (`design/connections/claude_code_orchestrator.md`)."""

import json
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from . import cc_transcript, wirelog
from .synthetic import (PLUGIN_NAME, REFERENCE_RE, RUN_TAIL, agent_schema, answer_schema, claude_skill_calls, claude_skills, connection_error,
                        is_user_chat, is_verdict, part_kind, read_json, read_jsonl, read_library)

CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")
CLAUDE_MODEL_EFFORTS = {"fable": CLAUDE_EFFORTS, "opus": CLAUDE_EFFORTS, "sonnet": CLAUDE_EFFORTS, "haiku": CLAUDE_EFFORTS}
CLAUDE_MODELS = tuple(CLAUDE_MODEL_EFFORTS)
AGENT_TOOLS = ("Agent", "Task")
WORKFLOW_TOOL = "Workflow"
ANSWER_TOOL = "StructuredOutput"


def result_text(content):
    if isinstance(content, list):
        return "\n".join(str(block.get("text") or "") for block in content if isinstance(block, dict) and block.get("type") == "text")
    return "" if content is None else content if isinstance(content, str) else json.dumps(content)


def prompt_text(message):
    """The text of a user message the CLI replays as it takes it: its string content or its text blocks joined; None for the tool results of an answer."""
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    blocks = [block for block in content if isinstance(block, dict)] if isinstance(content, list) else []
    return None if not blocks or any(block.get("type") == "tool_result" for block in blocks) else result_text(blocks)


def anchor_of(prompt):
    """The item a subagent prompt opens with, `@UID` on its first line."""
    match = REFERENCE_RE.search(prompt.split("\n", 1)[0])
    return match.group(1) if match else None


class turn_steps:
    """The steps of one `claude` turn folded from its stream-json events as they come. A step is announced through `on_step` when it
    starts and again, as the same top-level object, whenever it or a step nested in it changes; `at` counts seconds since the start.
    The events of a subagent nest in its agent step; those inside a workflow stay out, a workflow being one opaque step. An assistant's
    text is a `message` step, but for a subagent's closing one, which is its report; the turn's answer is the structured output.
    A text of the turn's own is held back until what follows tells which it is: a message once a tool call of the CLI's own or a calls
    answer follows, the reply -- no step, kept as `text` -- on a text answer or at the result. `text` is what the model wrote ahead of
    its last answer, "" where a call made it a message -- the turn's own reasoning since its last call where a text answer has nothing
    written ahead of it; None while no answer tool was called and nothing was written ahead of the result.
    `prompts` are the texts of the user messages the CLI replayed as it took them, no step."""

    def __init__(self, on_step=None, on_calls=None):
        self.on_step, self.on_calls = on_step or (lambda step: None), on_calls  # `on_calls` hears the calls of an answer as its answer tool is called
        self.started, self.wall = time.monotonic(), time.time()
        self.steps, self.result, self.noise, self.text, self.prompts = [], None, [], None, []
        self.open, self.agents, self.top, self.seen, self.held = {}, {}, {}, set(), []
        self.thought = []  # the turn's own reasoning since its last call, the reply of a text answer with nothing written ahead of it
        self.request_id = self.request_model = self.request_tokens = None

    def now(self):
        return round(time.monotonic() - self.started, 2)

    def at_of(self, entry):
        try:
            return round(datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00")).timestamp() - self.wall, 2)
        except (KeyError, ValueError):
            return self.now()

    def feed(self, line):
        try:
            event = json.loads(line)
        except ValueError:
            if line.strip():
                self.noise.append(line.strip())
            return
        if not isinstance(event, dict):
            return
        parent = event.get("parent_tool_use_id")
        if parent is None and not event.get("isSidechain"):
            if event.get("type") == "assistant":
                self.observe_request(event.get("message"))
            elif event.get("type") == "stream_event" and isinstance(partial := event.get("event"), dict) and partial.get("type") == "message_start":
                self.observe_request(partial.get("message"))
        if event.get("type") == "result":
            self.result = event
            written = self.release(False)
            if self.text is None:  # no answer tool was called: the text ahead of the stream's end is the reply
                self.text = written or None
        elif event.get("type") == "user" and parent is None and (said := prompt_text(event.get("message"))) is not None:
            self.prompts.append(said)
        elif parent is None or parent in self.agents:
            self.fold(event, self.agents.get(parent), self.now())

    def observe_request(self, message):
        if not isinstance(message, dict):
            return
        ident, model = message.get("id"), message.get("model")
        if model == "<synthetic>" or not (isinstance(ident, str) and ident or isinstance(model, str) and model):
            return
        if not ident or ident != self.request_id:
            self.request_id, self.request_model, self.request_tokens = ident, None, None
        if isinstance(model, str) and model:
            self.request_model = model
        tokens = self.context_input(message)
        if tokens is not None:
            self.request_tokens = tokens

    @staticmethod
    def context_input(message):
        usage = message.get("usage")
        if not isinstance(usage, dict):
            return None
        counts = (usage.get("input_tokens"), usage.get("cache_creation_input_tokens", 0), usage.get("cache_read_input_tokens", 0))
        if all(type(count) is int and count >= 0 for count in counts):
            return sum(counts)

    def context_usage(self, result, transcript):
        """Pair the latest main request's input with the result's window for that exact provider model."""
        models = result.get("modelUsage")
        if not isinstance(models, dict):
            return {}
        model, tokens = self.request_model, self.request_tokens
        if self.request_id and (model is None or tokens is None) and transcript is not None:
            for row in reversed(read_jsonl(transcript)):
                message = row.get("message")
                if (row.get("type") == "assistant" and not row.get("isSidechain") and row.get("parent_tool_use_id") is None
                        and isinstance(message, dict) and message.get("id") == self.request_id and message.get("model") != "<synthetic>"):
                    if model and message.get("model") != model:
                        continue
                    if (count := self.context_input(message)) is not None:
                        model, tokens = model or message.get("model"), tokens if tokens is not None else count
                        break
        entry = models.get(model) if isinstance(model, str) else None
        window = entry.get("contextWindow") if isinstance(entry, dict) else None
        return {"context_tokens": tokens, "context_window": window} if tokens is not None and type(window) is int and window > 0 else {}

    def fold(self, event, parent, at):
        message = event.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else ():
            if isinstance(block, dict) and (block.get("type") != "text" or event.get("type") == "assistant"):
                self.block(block, parent, at)

    def block(self, block, parent, at):
        kind, key = block.get("type"), block.get("id")
        if kind == "thinking" and block.get("thinking"):
            if parent is None and block["thinking"] not in self.thought:
                self.thought.append(block["thinking"])
            self.say(("reasoning", id(parent), block["thinking"]), {"kind": "reasoning", "text": block["thinking"]}, parent, at)
        elif kind == "text" and block.get("text"):
            self.say(("message", id(parent), block["text"]), {"kind": "message", "text": block["text"]}, parent, at)
        elif kind == "tool_use" and key not in self.seen:
            name, given = block.get("name"), block.get("input") if isinstance(block.get("input"), dict) else {}
            if parent is None:
                called = name != ANSWER_TOOL or bool(given.get("calls"))
                written, thought, self.thought = self.release(called), self.thought, []
                if name == ANSWER_TOOL:  # whatever text the tool was given is not read: the answer's text is what was written
                    self.text = written or ("" if called else "\n\n".join(thought))
            if name == ANSWER_TOOL:
                if parent is None and self.on_calls and isinstance(given.get("calls"), list) and given["calls"]:
                    self.on_calls(given["calls"])  # told now: the CLI hands the answer over only once it has closed its turn
                if key is not None:
                    self.seen.add(key)
                return
            if name in AGENT_TOOLS:
                prompt = str(given.get("prompt") or "")
                step = self.agents[key] = {"kind": "agent", "uid": anchor_of(prompt), "prompt": prompt, "report": None, "steps": []}
            elif name == WORKFLOW_TOOL:
                step = {"kind": "workflow", "input": given, "result": None}
            else:
                step = {"kind": "tool", "name": name, "input": given, "result": None, "seconds": None}
            self.open[key] = step
            self.add(key, step, parent, at)
        elif kind == "tool_result" and block.get("tool_use_id") in self.open:
            step = self.open.pop(block["tool_use_id"])
            step["report" if step["kind"] == "agent" else "result"] = result_text(block.get("content"))
            if step["kind"] == "tool":
                step["seconds"] = round(max(at - step["at"], 0), 2)
            self.settle(step)

    def say(self, key, step, parent, at):
        """Take what the model said as a step: a text of the turn's own is held back until what follows tells a message from the reply,
        the reasoning written behind a held text waiting with it for its place."""
        if parent is None and (step["kind"] == "message" or self.held):
            self.held.append((key, step, at))
        else:
            self.add(key, step, parent, at)

    def release(self, said):
        """Settle what was held back: its texts are messages when a call followed them -- `said` -- else the reply, no step; the
        reasoning held behind them is a step either way, each at the time it was written. -> the texts of the reply, joined; "" when none."""
        held, self.held = self.held, []
        written = []
        for key, step, at in held:
            if said or step["kind"] != "message":
                self.add(key, step, None, at)
            else:
                written.append(step["text"])
        return "\n\n".join(written)

    def settle(self, step):
        """Announce the step once more, a subagent's closing message dropped when it is the report the step already holds."""
        nested = step.get("steps") or []
        if nested and nested[-1]["kind"] == "message" and nested[-1]["text"].strip() == (step["report"] or "").strip():
            nested.pop()
        self.on_step(self.top[id(step)])

    def add(self, key, step, parent=None, at=None):
        if key in self.seen:
            return
        self.seen.add(key)
        step["at"] = self.now() if at is None else at
        (parent["steps"] if parent else self.steps).append(step)
        self.top[id(step)] = self.top[id(parent)] if parent else step
        self.on_step(self.top[id(step)])

    def attach_transcripts(self, folder, session):
        """Fold the subagents' own turns read from the session's transcript under `folder` into their agent steps: the per-agent files
        `<session>/subagents/agent-*.jsonl`, matched by the tool use their `.meta.json` names, and the sidechain entries of `<session>.jsonl`,
        matched by the prompt opening them. Unknown shapes are ignored."""
        groups = {}
        for entry in read_jsonl(Path(folder) / f"{session}.jsonl"):
            if entry.get("isSidechain") and entry.get("agentId"):
                groups.setdefault(str(entry["agentId"]), (None, []))[1].append(entry)
        for path in sorted((Path(folder) / session / "subagents").glob("*.jsonl")):
            meta = read_json(path.with_suffix(".meta.json"))
            groups[path.stem.removeprefix("agent-")] = (meta.get("toolUseId"), read_jsonl(path))
        pending = list(groups.values())
        while ready := [(entries, agent) for tool_use, entries in pending if (agent := self.agent_of(tool_use, entries))]:
            pending = [group for group in pending if all(group[1] is not entries for entries, _ in ready)]
            for entries, agent in ready:
                for entry in entries:
                    if entry.get("type") in ("assistant", "user"):
                        self.fold(entry, agent, self.at_of(entry))
                self.settle(agent)

    def agent_of(self, tool_use, entries):
        if tool_use in self.agents:
            return self.agents[tool_use]
        opening = next((entry["message"].get("content") for entry in entries if entry.get("type") == "user" and isinstance(entry.get("message"), dict)), None)
        return next((agent for agent in self.agents.values() if isinstance(opening, str) and opening.strip() == agent["prompt"].strip()), None)


def claude_transcripts_dir(root):
    """Where the `claude` CLI keeps the transcripts of the sessions run in `root`."""
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    return config / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(Path(root).resolve()))


def send(proc, message):
    try:
        proc.stdin.write(json.dumps(message) + "\n")
        proc.stdin.flush()
    except (BrokenPipeError, OSError, ValueError):
        pass


def close(proc):
    try:
        proc.stdin.close()
    except (BrokenPipeError, OSError):
        pass


class live_round:
    """The stdin of the `claude` process a round runs, every write to it under `lock`: the user messages written into the round while it works
    wait until the CLI replays them as taken, and the stdin is closed at the first result that leaves none waiting -- at any result once the
    round is being stopped. No message is taken once the stdin is closed, the round is being stopped or its model called the answer tool."""

    def __init__(self, proc, steps):
        self.proc, self.steps, self.lock = proc, steps, threading.Lock()
        self.waiting, self.heard, self.closed, self.stopping = [], 0, False, False

    def write(self, message, text):
        """Write the user `message` of `text` into the round -> whether it was taken."""
        with self.lock:
            if self.closed or self.stopping or self.steps.text is not None:
                return False
            self.waiting.append(text)
            send(self.proc, message)
            return True

    def settle(self):
        """At a result: the messages the CLI replayed since are taken; the stdin closed when none written waits, or the round is being stopped."""
        with self.lock:
            for said in self.steps.prompts[self.heard:]:
                taken = next((index for index, text in enumerate(self.waiting) if text.strip() == said.strip()), None)
                if taken is not None:
                    del self.waiting[taken]
            self.heard = len(self.steps.prompts)
            if self.stopping or not self.waiting:
                self.closed = True
                close(self.proc)


# The media the Claude Code connector takes, as its settings declare it for every model: four image types in, nothing out (a PDF stays undeclared).
CLAUDE_MEDIA = {"input": ("image/png", "image/jpeg", "image/gif", "image/webp"), "output": ()}


def message_content(text, images=()):
    """The content of a user message: the plain text, or, with `images`, its text block followed by one base64 image block each; a part
    that is no image of a type `CLAUDE_MEDIA` declares raises `connection_error`."""
    for image in images:
        media_type = str(image.get("media_type") or "").strip().lower()
        if part_kind(image) != "image" or media_type not in CLAUDE_MEDIA["input"]:
            raise connection_error(f"{image.get('name') or 'a part'}: {media_type or 'an unknown type'} is not taken by Claude Code -- "
                                   f"it takes {', '.join(CLAUDE_MEDIA['input'])}")
    if not images:
        return text
    return [{"type": "text", "text": text},
            *({"type": "image", "source": {"type": "base64", "media_type": image["media_type"].strip().lower(), "data": image["data"]}} for image in images)]


class wire_chunks:
    """The raw lines of a streamed answer recorded as `chunk` entries answering the request `asked`: the lines held since the last entry
    flushed once `every` seconds have passed and at the stream's end, so the wire log is live without one entry per line."""

    def __init__(self, origin, target, asked, every=0.25):
        self.origin, self.target, self.asked, self.every = origin, target, asked, every
        self.lines, self.last = [], time.monotonic()

    def add(self, line):
        self.lines.append(line.rstrip("\n"))
        if time.monotonic() - self.last >= self.every:
            self.flush()

    def flush(self):
        if self.lines:
            wirelog.record("chunk", self.origin, self.target, self.lines, answers=self.asked)
        self.lines, self.last = [], time.monotonic()


def write_skill_plugin(folder, library):
    """Write the skills on request of `library` into `folder` as a Claude Code plugin, each a `skills/<name>/SKILL.md` whose front matter
    carries the skill's name and description over its text. -> whether there is any skill to hand to the CLI."""
    skills = claude_skills(library).values()
    if skills:
        (Path(folder) / ".claude-plugin").mkdir()
        (Path(folder) / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": PLUGIN_NAME, "description": "Skills on request of the prompt library"}))
    for entry in skills:
        (Path(folder) / "skills" / entry.name).mkdir(parents=True)
        (Path(folder) / "skills" / entry.name / "SKILL.md").write_text(
            f"---\nname: {entry.name}\ndescription: {json.dumps(entry.description)}\n---\n{entry.text}", encoding="utf-8")
    return bool(skills)


def gateway_scrubber(secret):
    """Redact the launch credential in CLI diagnostics, including its escaped forms in stream JSON."""
    if not secret:
        return lambda value: value
    forms = {secret, *(json.dumps(secret, ensure_ascii=ascii_only)[1:-1] for ascii_only in (True, False))}
    pattern = re.compile("|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True)))

    def scrub(value):
        if isinstance(value, str):
            return pattern.sub(wirelog.REDACTED, value)
        if isinstance(value, dict):
            return {key: scrub(part) for key, part in value.items()}
        if isinstance(value, list):
            return [scrub(part) for part in value]
        return value
    return scrub


class claude_code_connector:
    label = "Claude Code"
    settings_section = "claude_code"
    gateway_auth = {"bearer": "ANTHROPIC_AUTH_TOKEN", "api_key": "ANTHROPIC_API_KEY"}
    models = CLAUDE_MODELS
    efforts = CLAUDE_EFFORTS
    model_efforts = CLAUDE_MODEL_EFFORTS
    library_delivery = "native"
    default_model = "sonnet"
    default_effort = "high"
    # The tree files are closed to the turn in every mode, to read as to write: the tree is read and changed only through tree calls. The
    # connector's own edit tools are off in every mode too: project files change only through the patch call of the harness. So are its own
    # subagent tools: every subagent starts through the agent call of the harness.
    denied = ("Read(syngate/**)", "Edit(syngate/**)", "Write(syngate/**)", "Edit", "MultiEdit", "Write", "NotebookEdit", *AGENT_TOOLS)
    # The built-in tools a turn has whatever its modes. The CLI is named its whole tool set -- these, the tools of the modes that are on and
    # `Skill` while a skill on request is delivered -- so a tool the connector does not name is not in the model's context, whatever the CLI ships.
    own = ("Read",)
    # What keeps the machine's Claude Code configuration out of every call: no setting source -- user, project, local, with their CLAUDE.md
    # files, skills, hooks and permission rules -- and, by the environment, neither auto memory nor bundled skills.
    isolation = ("--setting-sources", "")
    environment = {"CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1", "CLAUDE_CODE_DISABLE_BUNDLED_SKILLS": "1"}
    # Call modes: what a turn may do without prompting, as (label, hint, on by default, advanced, permission mode, allowed tools);
    # an advanced mode is kept out of the page's switch row, in its drop-down list.
    modes = {
        "internet": ("Internet", "search and fetch the web", True, False, None, ("WebSearch", "WebFetch")),
        "bash": ("Raw command", "run shell commands", False, True, None, ("Bash",)),
        "workflows": ("Workflows", "run workflow scripts", False, True, None, ("Workflow",)),
    }
    # What the CLI's closing `result` event tells of the turn's cost, folded into the closing `usage` step when present.
    usage_fields = ("duration_ms", "total_cost_usd", "usage")

    # Seconds a `claude` process asked to interrupt its turn may take to end before it is killed with its process group.
    grace = 5.0
    # Who sends and who receives a call of the CLI, as the wire log names them.
    wire_origin, wire_target = "connection claude_code", "cli claude"

    def __init__(self, cli=("claude",), cwd=None, transcripts_dir=None, config=None):
        self.cli = list(cli)
        self.cwd = cwd
        self.transcripts_dir = transcripts_dir
        self.config = config or dict
        self.live = {}
        self.forks = {}  # session -> the entry the next call resumes it at, forked: a rollback of its pruning

    def interrupt(self, ident):
        """End the turn the thread `ident` is running: its `claude` process is asked to interrupt -- the model stops and the session records
        it -- and killed with its process group if it is still there after `grace` seconds."""
        live = self.live.get(ident)
        if live is None:
            return
        proc = live.proc
        with live.lock:
            live.stopping = True
            send(proc, {"type": "control_request", "request_id": f"stop-{proc.pid}", "request": {"subtype": "interrupt"}})

        def kill():
            try:
                proc.wait(self.grace)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        threading.Thread(target=kill, daemon=True).start()

    def deliver(self, ident, text, images=()):
        """Hand `text`, with its `images`, to the round the thread `ident` is running, the connector's mid-round input: a stream-json user
        message written to the open stdin of its `claude` process, which takes it while it works and answers it within the round.
        -> whether the round took it: none runs, its model answered, its stdin was closed or it is being stopped, and it is not."""
        live = self.live.get(ident)
        message = {"type": "user", "message": {"role": "user", "content": message_content(text, images)}}
        if live is None or not live.write(message, text):
            return False
        wirelog.record("request", self.wire_origin, self.wire_target, {"stdin": message})
        return True

    def settings(self):
        return {"label": self.label, "library": self.library_delivery,
                "models": [{"id": model, "name": model.removeprefix("claude-"), "efforts": list(self.model_efforts.get(model, ())),
                            "media": {kind: list(types) for kind, types in CLAUDE_MEDIA.items()}} for model in self.models],
                "efforts": list(self.efforts), "default": {"model": self.default_model, "effort": self.default_effort},
                "modes": [{"id": mode, "label": label, "hint": hint, "default": default, "advanced": advanced}
                          for mode, (label, hint, default, advanced, _, _) in self.modes.items()]}

    def launch_settings(self, model):
        """Take one snapshot of gateway settings -> child environment, CLI model and credential to redact."""
        config = self.config()
        env = {**os.environ, **self.environment}
        credential = None
        if "base_url" in config:
            url = config["base_url"]
            if not isinstance(url, str) or not url.strip() or "\x00" in url:
                raise connection_error("claude_code.base_url must be a non-empty URL")
            env["ANTHROPIC_BASE_URL"] = url
        if "api_key_env" in config:
            name = config["api_key_env"]
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                raise connection_error("claude_code.api_key_env must name an environment variable")
            credential = os.environ.get(name)
            if not credential or not credential.strip():
                raise connection_error(f"claude_code.api_key_env: {name} is unset or empty")
        elif "api_key" in config:
            credential = config["api_key"]
            if not isinstance(credential, str) or not credential.strip() or "\x00" in credential:
                raise connection_error("claude_code.api_key must be a non-empty string")
        if credential is not None:
            auth = config.get("auth_type", "bearer")
            if not isinstance(auth, str) or auth not in self.gateway_auth:
                raise connection_error("claude_code.auth_type must be bearer or api_key")
            for variable in (*self.gateway_auth.values(), "CLAUDE_CODE_OAUTH_TOKEN"):
                env.pop(variable, None)
            env[self.gateway_auth[auth]] = credential
        aliases = config.get("model_aliases", {})
        if not isinstance(aliases, dict) or any(not isinstance(value, str) or not value.strip() or "\x00" in value for value in aliases.values()):
            raise connection_error("claude_code.model_aliases must map aliases to non-empty model IDs")
        return env, aliases.get(model, model), credential

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=lambda: False, library=None, images=(),
                 agent=None, on_open=None):
        """(answer, session id) of one non-interactive `claude -p` turn, the answer being the structured output shaped by
        the `answer_schema` of the prompt `library` (the shipped one by default) less its text field -- the text the model wrote ahead
        of a text answer put back into it, the result's own text where the stream told none -- else the reply text; the seed context is the
        appended system prompt and `session` continues an earlier one. The library's skills on request go to the CLI as the
        skills of a plugin folder, its tools as the calls of the answer schema; neither is in the seed context. The text goes in on stdin as the user message of a stream-json input, which
        keeps the stdin open for an `interrupt`; with `images` the message is the text block followed by their base64 image blocks. The turn lasts until the process exits: a subagent or workflow launched in
        it is awaited by the CLI, which answers again on its report, and the answer of the turn is that last one.
        Its events stream into `on_step` as steps while it runs; once it exits, the subagents' own turns are read from the
        session's transcript and the wall time, cost and token counts the result event reports close it as a usage step.
        The effort, which is what asks the model for its reasoning, goes only with a model that has effort levels.
        An off-context agent resumes only its own session and answers through `agent_schema`. User chats
        get the skill plugin and the CLI tools enabled by their modes. An agent's prompt replaces the CLI's own,
        with no plugin or built-in tools.
        Every call names the CLI its whole built-in tool set and is started without the machine's Claude Code configuration.
        A turn `stopped` before its process is spawned spawns none. `on_open` is called once the round takes mid-round input (`deliver`):
        its process started, its stdin open and the round's own message written."""
        root = Path(self.cwd or os.getcwd())
        if stopped():
            raise connection_error("turn stopped")
        env, cli_model, credential = self.launch_settings(model)
        scrub = gateway_scrubber(credential)
        redacted_steps = {}  # repeat announcements of a top-level step must keep the same identity

        def hear(step):
            if not credential or step.get("kind") == "answer":
                on_step(scrub(step))
            else:
                kept = redacted_steps.setdefault(id(step), {})
                kept.update(scrub(step))
                on_step(kept)

        library = read_library(library)
        user_chat = is_user_chat(agent)
        aliases = {f"{PLUGIN_NAME}:{name}": name for name in claude_skills(library)} if user_chat else {}
        steps = turn_steps(hear if on_step else None,
                           (lambda calls: hear({"kind": "answer", "calls": claude_skill_calls(calls, aliases)})) if on_step else None)
        if not user_chat:
            modes = ()
        permission = next((self.modes[mode][4] for mode in modes if self.modes[mode][4]), None)
        tools = list(dict.fromkeys(tool for mode in modes for tool in self.modes[mode][5]))
        effort = effort if effort in self.model_efforts.get(model, self.efforts) else None
        with (tempfile.NamedTemporaryFile("w", suffix=".md", encoding="utf-8") as seed, tempfile.TemporaryFile("w+", encoding="utf-8") as errors,
              tempfile.TemporaryDirectory() as plugin):
            seed.write(context)
            seed.flush()
            argv = [*self.cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--forward-subagent-text",
                    "--json-schema", json.dumps(answer_schema(library, text=False) if agent is None else agent_schema(agent, library, text=False)),
                    "--append-system-prompt-file" if user_chat else "--system-prompt-file", seed.name,
                    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--replay-user-messages", *self.isolation]
            if user_chat and write_skill_plugin(plugin, library):
                argv += ["--plugin-dir", plugin]
                tools.append("Skill")
            argv += ["--tools", ",".join((*self.own, *tools) if user_chat else ())]
            for flag, value in (("--model", cli_model), ("--effort", effort), ("--resume", session), ("--permission-mode", permission),
                                ("--allowedTools", ",".join(tools)), ("--disallowedTools", ",".join(self.denied))):
                if value:
                    argv += [flag, value]
            if session and (fork := self.forks.pop(session, None)):
                argv += ["--resume-session-at", fork, "--fork-session"]
            ident = threading.get_ident()
            message = {"type": "user", "message": {"role": "user", "content": message_content(text, images)}}
            asked = wirelog.record("request", self.wire_origin, self.wire_target, scrub({"argv": argv, "system_prompt": context, "stdin": message}))
            chunks = wire_chunks(self.wire_target, self.wire_origin, asked)
            try:
                with subprocess.Popen(argv, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors, text=True,
                                      start_new_session=True, env=env) as done:
                    live, answered = live_round(done, steps), None
                    try:
                        with live.lock:  # no message handed to the round goes ahead of its own
                            self.live[ident] = live
                            send(done, message)
                        if stopped():
                            self.interrupt(ident)
                        if on_open:
                            on_open()
                        for line in done.stdout:
                            chunks.add(scrub(line))
                            steps.feed(line)
                            if steps.result is not answered:
                                answered = steps.result
                                live.settle()
                        done.wait()
                    finally:
                        chunks.flush()
                        self.live.pop(ident, None)
            except OSError as err:
                wirelog.failure(self.wire_target, f"claude could not be started: {err}", answers=asked)
                raise
            errors.seek(0)
            stderr = scrub(errors.read())
        tail = stderr.splitlines()[-RUN_TAIL:]
        wirelog.record("response", self.wire_target, self.wire_origin, {"exit": done.returncode, "stderr": tail}, answers=asked)
        if done.returncode or steps.result is None:
            wirelog.failure(self.wire_target, f"claude exited with {done.returncode}" + ("" if steps.result is not None else " without a result event"),
                            answers=asked, payload={"exit": done.returncode, "stderr": tail})
        reply = steps.result
        transcript = None
        if reply and reply.get("session_id"):
            folder, session_id = self.transcripts_dir or claude_transcripts_dir(root), str(reply["session_id"])
            steps.attach_transcripts(folder, session_id)
            transcript = Path(folder) / f"{session_id}.jsonl"
        if reply:
            context_usage = steps.context_usage(reply, transcript)
            if context_usage or any(field in reply for field in self.usage_fields):
                steps.add("usage", {**self.usage_step(reply, steps.now()), **context_usage})
        if reply is None:
            raise connection_error((stderr or scrub("\n".join(steps.noise))).strip() or f"claude exited with {done.returncode}")
        if done.returncode or reply.get("is_error"):
            raise connection_error(scrub(str(reply.get("result") or stderr.strip() or f"claude exited with {done.returncode}")))
        answer, written = reply.get("structured_output"), reply.get("result") if steps.text is None else steps.text
        if answer is None:
            return scrub(written), reply.get("session_id")
        if isinstance(answer, dict) and "calls" in answer and aliases:
            answer = {**answer, "calls": claude_skill_calls(answer["calls"], aliases)}
        if isinstance(answer, dict) and not answer.get("calls") and (agent is None or not is_verdict(agent)):
            answer = {**answer, "text": written if isinstance(written, str) else ""}  # what the model wrote, never a field of the answer tool
        return scrub(answer), reply.get("session_id")

    def transcript_path(self, session):
        """The file the CLI keeps the transcript of `session` in."""
        return Path(self.transcripts_dir or claude_transcripts_dir(Path(self.cwd or os.getcwd()))) / f"{session}.jsonl"

    def turn_span(self, session, rounds):
        """{session, first, last, tokens}: the span the turn that ended `session` after `rounds` rounds left in its transcript; None where the
        transcript does not show it."""
        found = cc_transcript.span(cc_transcript.read(self.transcript_path(session)), rounds)
        return {"session": session, **found} if found else None

    def replay_session(self, session, turns, block, now=None, force=False):
        """Bring the pruning settled for `turns` -- {turn, span, steps, reply, verdicts} each, from the earliest changed turn on, in order --
        into the session before its next call, where that is worth it. A transcript the replay knows is written anew, the old one kept: what
        stands ahead of the first turn copied as it is, every turn rebuilt from the transcript its span names -> ("replayed", new session). Any
        other is rolled back: the next call resumes `session` forked at the answer ahead of the first turn, the `block` heading its message
        -> ("forked", None). None where neither is worth it or can be done: the change waits; with `force` -- a switch set by hand -- the
        worth is not asked."""
        rows, now = cc_transcript.read(self.transcript_path(session)), cc_transcript.now() if now is None else now
        first = turns[0]["span"].get("first") if turns else None
        at = next((index for index, row in enumerate(rows) if first and row.get("uuid") == first), None)
        if at is None:
            return None
        held, last = cc_transcript.tokens(rows[at:]), cc_transcript.last_at(rows)
        if cc_transcript.replayable(rows):
            sources, rebuilt = {session: rows}, []
            for record in turns:
                source = record["span"].get("session")
                if source not in sources:
                    sources[source] = cc_transcript.read(self.transcript_path(source))
                part = cc_transcript.turn_rows(sources[source], record["span"])
                if part is None:
                    rebuilt = None
                    break
                rebuilt.append(cc_transcript.prune_rows(part, record["turn"], record["steps"], record["verdicts"], record.get("reply") or ""))
            if rebuilt is not None:
                sent = cc_transcript.tokens([row for part, _ in rebuilt for row in part])
                if not force and not cc_transcript.worth(held - sent, sent, last, now):
                    return None
                replayed = str(uuid.uuid4())
                cc_transcript.write(self.transcript_path(replayed), cc_transcript.assemble(rows[:at], rebuilt, replayed))
                return "replayed", replayed
        resume = cc_transcript.anchor(rows, first)
        sent = len(block) // 4
        if resume is None or not (force or cc_transcript.worth(held - sent, sent, last, now)):
            return None
        self.forks[session] = resume
        return "forked", None

    @staticmethod
    def usage_step(result, elapsed):
        """The turn's wall time in seconds, its cost in dollars and its input -- the cache included -- and output tokens, each None
        when the result event lacks it."""
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        counted = [usage.get(key) for key in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens") if isinstance(usage.get(key), int)]
        return {"kind": "usage", "seconds": round(result["duration_ms"] / 1000, 2) if isinstance(result.get("duration_ms"), (int, float)) else elapsed,
                "cost_usd": result.get("total_cost_usd"), "input_tokens": sum(counted) if counted else None,
                "cached_tokens": usage.get("cache_read_input_tokens"), "output_tokens": usage.get("output_tokens")}


CONNECTORS = {"claude_code": claude_code_connector}
