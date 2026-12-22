# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Synthetic, the AI harness core of AI Assassin: the prompt library of skills and tools, item seed context, AI connections and the tool call protocol of a reply."""

import hashlib
import json
import os
import re
import subprocess
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple

import yaml

from . import syngatelib
from . import tiering, wirelog

PLUGIN_NAME = "synthetic"

PROMPTS_DIR = Path(__file__).resolve().parent / "prompts"
DEFAULT_PROMPT = "default"
FRONT_MATTER_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
SKILLS_ON_REQUEST = "# Skills on request\nLoad one with the `skill` tool:\n"
# The library deliveries a connection declares, and a skill may name to enter the system prompts of those connections alone.
DELIVERIES = ("text", "native")
# The tokens the content of the files of a seed context may take before the rest is held back as references (`orchestrator.budget` of the server settings).
FILE_BUDGET = 50000
HELD_BACK = "File held back: {reference} -- not included, read it with the files tool\n"
CONTEXT_UPDATE = "Context update -- what changed since this session started:\n"


class prompt(NamedTuple):
    """One Markdown prompt named by file stem, with front matter and body text. Its `kind` is skill, tool or agent.
    Default skills enter the default prompt and default tools reach both kinds of chat. A skill's `delivery` limits it
    to matching connections. A tool's `calls` specify required strings and optional JSON schema properties.
    Off-context agents list `tools` and `skills`, with optional matching `examples` and startup `prefill`.
    Orchestrator agents declare their answer `schema`. The offer checks `requires` and uses `rank` to choose
    among alternatives for a `feature`."""
    name: str
    kind: str
    description: str
    default: bool
    text: str
    calls: dict | None = None
    tools: tuple = ()
    skills: tuple = ()
    schema: dict | None = None
    examples: tuple = ()
    delivery: str | None = None
    requires: tuple = ()
    feature: str | None = None
    rank: int | None = None
    prefill: str | None = None
    user_only: bool = False


def names_of(value):
    return tuple(str(name) for name in value) if isinstance(value, list) else ()


def requirements_of(value):
    """The entries of a `requires` field as given, one entry standing alone taken as a list of it; () without the field."""
    return () if value is None else tuple(value) if isinstance(value, list) else (value,)


def rank_of(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def read_prompt(path):
    raw = path.read_text(encoding="utf-8")
    match = FRONT_MATTER_RE.match(raw)
    meta = (yaml.safe_load(match.group(1)) if match else None) or {}
    body = raw[match.end():] if match else raw
    return prompt(path.stem, str(meta.get("kind") or "skill"), str(meta.get("description") or ""), bool(meta.get("default")),
                  body.strip("\n") + "\n", meta.get("calls") or None, names_of(meta.get("tools")), names_of(meta.get("skills")),
                  meta.get("schema") if isinstance(meta.get("schema"), dict) else None, names_of(meta.get("examples")),
                  meta["delivery"] if meta.get("delivery") in DELIVERIES else None, requirements_of(meta.get("requires")),
                  str(meta["feature"]) if meta.get("feature") else None, rank_of(meta.get("rank")),
                  meta.get("prefill") if meta.get("kind") == "agent" and meta.get("prefill") == "git-status" else None,
                  meta.get("user_only") is True)


def load_prompts(prompts_dir=None):
    """The prompt library: name -> prompt of every markdown file under `prompts_dir` (`PROMPTS_DIR` as it is set at the call), the name
    being the file stem -- read from the files at every call, nothing of it kept."""
    return {path.stem: read_prompt(path) for path in sorted(Path(prompts_dir or PROMPTS_DIR).glob("*.md"))}


class live_mapping(Mapping):
    """A mapping built anew by `build` at every access -- for the library, the prompt files read again -- holding nothing of what it maps;
    a reader wanting one consistent view takes `dict(mapping.items())`, one build."""

    def __init__(self, build):
        self.build = build

    def __getitem__(self, key):
        return self.build()[key]

    def __iter__(self):
        return iter(self.build())

    def __len__(self):
        return len(self.build())

    def __contains__(self, key):
        return key in self.build()

    def keys(self):
        return self.build().keys()

    def items(self):
        return self.build().items()

    def values(self):
        return self.build().values()

    def __repr__(self):
        return f"live_mapping({self.build()!r})"


def read_library(library=None):
    """One consistent view of `library` -- the shipped one by default -- read from the prompt files at this call when it is a live one."""
    return load_prompts() if library is None else dict(library.items())


def skills_of(library):
    return {name: entry for name, entry in library.items() if entry.kind == "skill"}


def prompt_texts(library):
    """Every prompt's text by name, and the default prompt composed from them."""
    return {**{name: entry.text for name, entry in library.items()}, DEFAULT_PROMPT: default_prompt(library)}


def delivers(entry, delivery):
    """Whether the skill enters a system prompt sent over a connection of the library `delivery`: it names none, or that one."""
    return entry.delivery in (None, delivery)


def default_prompt(library):
    """The default prompt composed from the library: the default skills of text delivery, the list of the skills on request by
    name and description, then every tool definition."""
    skills = [entry for entry in library.values() if entry.kind == "skill"]
    on_request = "\n".join(f"- `{entry.name}`: {entry.description}" for entry in skills if not entry.default) or "none"
    return "\n".join([*(entry.text for entry in skills if entry.default and delivers(entry, "text")), SKILLS_ON_REQUEST + on_request + "\n",
                      *(entry.text for entry in library.values() if entry.kind == "tool")])


def native_prompt(library):
    """The head of a seed context for a connection that takes the library natively: the default skills of native delivery only, the
    skills on request and the tool definitions reaching the provider through its own configuration."""
    return "\n".join(entry.text for entry in library.values() if entry.kind == "skill" and entry.default and delivers(entry, "native"))


def seed_head(connection, library=None):
    """The default prompt for the connection's library delivery."""
    compose = native_prompt if getattr(connection, "library_delivery", "text") == "native" else default_prompt
    return compose(read_library(library))


def library_calls(library):
    """The calls the tools of `library` define: name -> its required fields."""
    return {name: tuple(spec.get("required") or ()) for entry in library.values() if entry.kind == "tool" for name, spec in (entry.calls or {}).items()}


def load_agents(library=None):
    """The agents available to the harness by name. A user-only prompt has no service route and cannot be matched."""
    return {name: entry for name, entry in read_library(library).items() if entry.kind == "agent" and not entry.user_only}


def is_verdict(agent):
    """The current library marks harness-only orchestrator prompts with a dedicated answer schema."""
    return agent.schema is not None


def is_user_chat(agent):
    """Only item chats and independent user chats take the whole offered library, manage their own setup and request permissions."""
    return agent is None or (agent.user_only and not is_verdict(agent))


def agent_library(agent, library=None, delivery=None):
    """The whole library for a user chat, else the agent's listed skills and tools plus missing default tools.
    Orchestrator agents get neither skills nor tools."""
    library = read_library(library)
    if is_verdict(agent):
        return {}
    if is_user_chat(agent):
        return library
    listed = {**{name: library[name] for name in agent.skills if name in library and library[name].kind == "skill"
                 and (delivery is None or delivers(library[name], delivery))},
              **{name: library[name] for name in agent.tools if name in library and library[name].kind == "tool"}}
    return {**listed, **{name: entry for name, entry in library.items() if entry.kind == "tool" and entry.default and name not in listed}}


def agent_prompt(agent, library=None, delivery="text"):
    """Compose instructions without a DAG seed: a user chat's above the default prompt of its delivery, an agent's above its listed prompts."""
    offered = agent_library(agent, library, delivery)
    if is_user_chat(agent):
        return agent.text + "\n" + (native_prompt if delivery == "native" else default_prompt)(offered)
    return "\n".join([agent.text, *(entry.text for entry in offered.values())])


def agent_calls(agent, library=None):
    """The calls an agent's answer may carry, with their required fields."""
    return library_calls(agent_library(agent, library))


def agent_schema(agent, library=None, text=True):
    """A private agent supplies its own schema. The CLI skill plugin accompanies a user chat alone."""
    if is_verdict(agent):
        return agent.schema
    offered = agent_library(agent, library, "text" if text else "native")
    return answer_schema(offered, text, plugin=is_user_chat(agent))


# The shipped library and what derives from it, each re-read from the prompt files whenever it is read: an edit of a prompt reaches the
# next turn of every session without a restart.
LIBRARY = live_mapping(load_prompts)
SKILLS = live_mapping(lambda: skills_of(load_prompts()))
PROMPTS = live_mapping(lambda: prompt_texts(load_prompts()))
CALL_BLOCK_RE = re.compile(r"```syngate[ \t]*\n(.*?)\n[ \t]*```", re.DOTALL)
TOOLS = {"add": ("uid", "description"), "edit": ("uid",), "remove": ("uid",), "move": ("uid", "to"), "rename": ("uid", "new_uid")}
QUERIES = {"query": ("uid",), "context": ("uid",), "content": ("uid",), "skill": ("name",)}
# The mark of the statement a seed context is formed for, the exchange's own item; a `context` call of another item names its own label instead.
ACTIVE_LABEL = "active item"
RUNS = {"test": ("uid",)}
# Why a test call naming a list of UIDs is refused its `name`: a binding name narrows one leaf.
TEST_LIST_NAMED = "test: `name` goes only with a single UID -- give the list without it, or a call of its own to the UID it narrows"
# Why a `query` of `@` is refused: the anchored item is in the seed context already, and the changes of the tree reach it at the start of a turn.
QUERY_ANCHOR_REFUSED = ("query refuses `@`: the anchored item is already in the seed context, where every change of the tree arrives at the start of a turn "
                        "-- name another item by its UID")
# An agent call names the item it delegates to by `uid`, or by `session` a session the calling session began: one of the two. It names
# no agent of the library: no model's call starts an off-context session.
DELEGATIONS = {"agent": ()}
# The message a delegated turn starts with when its agent call names no prompt: the item's statement, in the seed context it is anchored
# at, is the task, so the parent need not restate it.
DELEGATION_TEXT = ("Carry out @{uid}: its statement, with the context this chat is seeded with, is your task. Bring the project to what it "
                   "states, then report what you did and what still blocks it.")
# Why an agent call carrying `name` is refused in every chat, an independent one included (SYNTHETIC-TOOL-AGENT-BOUND).
AGENT_NAME_REFUSED = "agent: `name` is no field of the call -- delegation is context-bound alone: name the item by `uid`, or a session you started by `session`"
GITS = {"git": ("command",)}
GREPS = {"grep": ("command",)}
SURFS = {"websurf": ("action",)}
PATCHES = {"patch": ("diff",), "replace": ("path", "old")}
SHELLS = {"shell": ("command",)}
FILES = {"list": (), "read": ("path",)}
LOGS = {"log": ()}
SETUPS = {"models": (), "setup": ("connection", "model", "reason")}
CALLS = {**TOOLS, **QUERIES, **RUNS, **DELEGATIONS, **GITS, **GREPS, **SURFS, **PATCHES, **SHELLS, **FILES, **LOGS, **SETUPS}
# The Raw command call mode as a connection without a shell of its own lists it: its shell calls run through the harness only while it
# is on. The Claude Code connector lists its own `bash` mode, which allows the CLI's Bash tool.
BASH_MODE = {"id": "bash", "label": "Raw command", "hint": "run shell commands", "default": False, "advanced": True}
# Seconds the command of a prompt's requirement may run before it counts as unmet.
PROBE_TIMEOUT = 10
EDITABLE = ("description", "sources", "tests", "setup")
QUERY_ROUNDS = 100  # a fuse far above normal work, `orchestrator.rounds` of the server settings in its place: a count of rounds cannot tell a loop from work
# What a turn the harness closes -- at its fuse or stalled -- is asked with its last prompt: one text answer, the turn's reply.
TURN_CLOSING = ("\nThe harness closes this turn here: answer now in text alone, with no calls -- what you did, what its tests showed and what is left. "
                "Calls in this answer end the turn refused.")
# The line heading the reply of a turn the harness closed, `why` telling the limit: the turn that delegated it reads it and decides how the task goes on.
TURN_CLOSED = "[turn closed by the harness: {why} — this is its closing report, the task may be unfinished]\n"
CLOSED_FUSE, CLOSED_STALL = "it reached its round fuse", "it stalled, repeating the same calls with the same results"
# What a turn is told the first time a round repeats the calls and results of the round before; the second repetition closes it.
STALL_NUDGE = ("\nThis round repeated the calls and results of the round before: change what you do, or answer in text. "
               "One more such round closes the turn.")
# A turn is told the rounds it has left once this few remain, so it finishes in text rather than runs out; a round past its bound is refused.
ROUNDS_WARNING = 3
ROUNDS_LEFT = "\nRounds of calls left in this turn: {left} — answer in text before they run out."
ROUNDS_OUT = "answer refused: the turn ran out of its {rounds} rounds (`websurf.rounds` of the server settings sets the bound of a turn that surfs)"
RUN_TAIL = 40
ANSWER_REFUSED = "Your last answer was refused. No calls ran: {error}\nAnswer again in the answer format."
# A calls answer that carries no call: a model that writes its plan into `text` and stops there is told where the calls go, since the bare rule gave it nothing to mend.
NO_CALLS = ("tree calls must be a non-empty JSON list of objects: your `kind: calls` answer gave none -- the tool calls go in its `calls` field "
            "(the text said beside them is no call), each an object whose `tool` names a tool; to end the turn answer `kind: text` with the reply")
# A blank reply needs media from the same round.
EMPTY_ANSWER = "a text answer carries no text: write the reply that ends the turn, or hand over calls"
RESULTS_PREAMBLE = "Results of the calls in your last answer:\n"
# A message names an item the way a file is named: `@UID` brings the item's statement into the turn.
REFERENCE_RE = re.compile(r"@([A-Z](?:[A-Z0-9_-]*[A-Z0-9])?)\b")
HISTORY_PREAMBLE = "The exchange so far, as kept by the user:\n"
TREE_FEATURES = "\n# Tree features\ntest: {}\n"

STRING = {"type": "string"}
SOURCE_FENCE = "````"


def _call_schema(tool, spec):
    required = list(spec.get("required") or ())
    return {"type": "object", "properties": {"tool": {"const": tool}, **{field: STRING for field in required}, **(spec.get("optional") or {})},
            "required": ["tool", *required], "additionalProperties": False}


def call_schemas(library, delivery="text"):
    """The shapes checked before execution. Native plugin aliases have already been translated by the connector."""
    if delivery == "native":
        return {shape["properties"]["tool"]["const"]: shape for shape in claude_call_shapes(library, plugin=False)}
    return {name: _call_schema(name, spec) for entry in library.values() if entry.kind == "tool" for name, spec in (entry.calls or {}).items()}


def answer_schema(library, text=True, *, plugin=True):
    """The structured answer as the JSON schema a connection hands its model, built from the call definitions of the library's tools --
    their texts as the description of the answer -- so the shape of a call is enforced by the model side rather than by the parser alone.
    Claude writes text separately. Only calls launched with the plugin can use plugin-qualified skill names."""
    shapes = list(call_schemas(library).values()) if text else claude_call_shapes(library, plugin=plugin)
    names = {shape["properties"]["tool"]["const"] for shape in shapes}
    tools = [entry for entry in library.values() if entry.kind == "tool" and
             (text or not entry.calls or names.intersection(entry.calls))]
    return {"type": "object", "description": "\n".join(entry.text for entry in tools),
            "properties": {"kind": {"enum": ["text", "calls"] if shapes else ["text"]}, **({"text": STRING} if text else {}),
                           **({"calls": {"type": "array", "items": {"anyOf": shapes}}} if shapes else {})},  # a text answer may give `calls: []`: refused by the schema, the model would add a call to pass
            "required": ["kind"], "additionalProperties": False}


ANSWER_SCHEMA = live_mapping(lambda: answer_schema(load_prompts()))


def function_tools(library):
    """The calls of the tools of `library` as the `tools` of an OpenAI chat completion, for a carrier whose model is trained to call
    functions: one function per call, named as the call, with the call's own `description` -- the tool's where it gives none --, its fields
    as the parameters, each with the text of the call's `describe` map, and its required ones listed. The `skill` function enumerates the
    skills on request, so a model reads them where it calls them; the `agent` function names no agent of the library."""
    skills = [entry for entry in library.values() if entry.kind == "skill" and not entry.default]
    functions, named = [], set()  # the alternatives of one feature -- three grep tools -- share a call name: the first declares it
    for entry in (entry for entry in library.values() if entry.kind == "tool"):
        for name, spec in (entry.calls or {}).items():
            if name in named:
                continue
            named.add(name)
            required = list(spec.get("required") or ())
            fields = {**{field: dict(STRING) for field in required}, **(spec.get("optional") or {})}
            if name == "skill" and skills:
                fields["name"] = {**STRING, "enum": [skill.name for skill in skills], "description": "; ".join(f"{skill.name}: {skill.description}" for skill in skills)}
            for field, text in (spec.get("describe") or {}).items():
                if field in fields and "description" not in fields[field]:
                    fields[field] = {**fields[field], "description": str(text)}
            functions.append({"type": "function", "function": {"name": name, "description": str(spec.get("description") or entry.description),
                                                               "parameters": {"type": "object", "properties": fields, "required": required, "additionalProperties": False}}})
    return functions


def claude_skills(library):
    """Skills delivered through the Claude Code plugin, keyed by their library name."""
    return {entry.name: entry for entry in library.values()
            if entry.kind == "skill" and not entry.default and delivers(entry, "native")}


def claude_call_shapes(library, *, plugin=True):
    """Claude's answer variants, with the same call and parameter descriptions as the function declarations."""
    skills = claude_skills(library)
    shapes = []
    for declaration in function_tools(library):
        function = declaration["function"]
        name, parameters = function["name"], function["parameters"]
        fields = dict(parameters["properties"])
        if name == "skill":
            if not skills:
                continue
            names = list(skills)
            if plugin:
                names.extend(f"{PLUGIN_NAME}:{skill}" for skill in skills)
            fields["name"] = {**STRING, "enum": names, "description": "; ".join(f"{s.name}: {s.description}" for s in skills.values())}
        shapes.append({**parameters, **({"description": function["description"]} if function["description"] else {}),
                       "properties": {"tool": {"const": name}, **fields}, "required": ["tool", *parameters["required"]]})
    return shapes


def claude_skill_calls(calls, aliases):
    """Translate only the offered plugin's skill aliases, leaving malformed and unrelated calls for normal validation."""
    if not isinstance(calls, list) or not aliases:
        return calls
    return [{**call, "name": aliases[call["name"]]} if isinstance(call, dict) and call.get("tool") == "skill"
            and isinstance(call.get("name"), str) and call["name"] in aliases else call for call in calls]


def seed_items(items, uid):
    """(Complete views, outline UIDs) in the shared seed walk order."""
    if uid not in items:
        raise syngatelib.unknown_uid(f"unknown UID '{uid}'")
    selection = syngatelib.walk(items, uid, descendants=True)
    end = selection.index(uid) + 1
    return selection[:end], selection[end:]


def outline_line(uid, title):
    return f"@{uid} — {title}\n"


def required_seed_files(items, uid):
    """Files of the anchor and all direct parents, exempt from the budget even when also named farther up."""
    return set(selection_files(items, [uid, *(parent for parent in items[uid].parents if parent in items)]))


def seed_context(items, uid, prompt=DEFAULT_PROMPT, root=None, head=None, label=None, heavy=None):
    """The library prompt or `head`, test switch, complete ancestor and anchor views, descendant outline, then files of the complete views."""
    full, outline = seed_items(items, uid)
    children = syngatelib.children_map(items)
    label = " ".join(str(label or ACTIVE_LABEL).split()) or ACTIVE_LABEL
    required = required_seed_files(items, uid) if heavy else ()
    heavy = {rel: ref for rel, ref in (heavy or {}).items() if rel not in required}
    sections = "".join(
        item_section(item_view(items, selected, children=children), label if selected == uid else None) + held_back(items, selected, heavy)
        for selected in full
    )
    if outline:
        sections += "\n# Descendants\n" + "".join(outline_line(selected, items[selected].title) for selected in outline)
    designs, sources = seed_files(items, full, root)
    return ((PROMPTS[prompt] if head is None else head) + features_section(items, uid) + sections
            + "".join(design_section(rel, root) for rel in designs if rel not in heavy) + "".join(source_section(rel, root) for rel in sources if rel not in heavy))


def seed_files(items, selection, root=None):
    """(designs, sources) of a selection: the key source files its items list, each once in order, and the design files their statements link
    that no key source lists and that exist under `root`."""
    sources = list(dict.fromkeys(rel for selected in selection for rel in items[selected].sources))
    designs = [rel for rel in dict.fromkeys(rel for selected in selection for rel in syngatelib.linked_files(items[selected].description))
               if rel not in sources and (Path(root or syngatelib.ROOT) / rel).is_file()]
    return designs, sources


def held_back(items, uid, heavy):
    """The lines under an item's statement naming the heavy files it names, each as its reference; \"\" for an item naming none."""
    return "".join(HELD_BACK.format(reference=heavy[rel]) for rel in tiering.item_files(items, uid) if rel in heavy)


def features_section(items, uid=None):
    """The test switch as a section of the seed context -- the anchored item's, the tree's without one -- which tells the delivery skill whether the items await tests."""
    return TREE_FEATURES.format("enabled" if syngatelib.features(items, uid)["test"] else "disabled")


def statement_section(uid, description, label=None):
    """One item's statement as a section of the seed context: its `@UID` line -- followed by the `label` in parentheses where one is given -- over its text, ending in a line break."""
    return f"\n@{uid}{f' ({label})' if label else ''}\n{description}" + ("" if description.endswith("\n") else "\n")


def item_section(view, label=None):
    """A query view as an optionally labelled `@UID` line, JSON metadata, and the Markdown statement."""
    metadata = {key: value for key, value in view.items() if key not in ("uid", "description")}
    return statement_section(view["uid"], f"Item metadata: {json.dumps(metadata, ensure_ascii=False)}\n\n{view['description']}", label)


def design_section(rel, root=None):
    """One design file a statement links as a section of the seed context: its root-relative path under `# Design` over its text in a fence."""
    text = (Path(root or syngatelib.ROOT) / rel).read_text(encoding="utf-8", errors="replace")
    return f"\n# Design {rel}\n{SOURCE_FENCE}\n{text}{'' if text.endswith(chr(10)) else chr(10)}{SOURCE_FENCE}\n"


def source_section(rel, root=None):
    """One key source file as a section of the seed context: its root-relative path over its text in a fence."""
    path = Path(root or syngatelib.ROOT) / rel
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return f"\n# Source {rel}\n(file not found)\n"
    if not text.endswith("\n"):
        text += "\n"
    return f"\n# Source {rel}\n{SOURCE_FENCE}\n{text}{SOURCE_FENCE}\n"


def referenced(items, text, contained=()):
    """Complete views of the items named `@UID` in `text` whose UIDs are absent from `contained`."""
    found = [uid for uid in dict.fromkeys(REFERENCE_RE.findall(text)) if uid in items and uid not in contained]
    if not found:
        return ""
    children = syngatelib.children_map(items)
    return "".join(item_section(item_view(items, uid, children=children)) for uid in found)


def system_context(connection, items, uid, text, root=None, library=None, heavy=None):
    """The seed context for `connection`, with heavy files held back and any missing item views named in `text` appended."""
    seed = seed_context(items, uid, root=root, head=seed_head(connection, library), heavy=heavy)
    full, _ = seed_items(items, uid)
    return seed + referenced(items, text, full)


def read_text(root, rel):
    """The text of the project file `rel` under `root`, None when it is no readable file."""
    try:
        return (Path(root or syngatelib.ROOT) / rel).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def file_digest(root, rel):
    """The digest of the project file `rel` under `root`, None when it is no readable file."""
    try:
        return hashlib.sha1((Path(root or syngatelib.ROOT) / rel).read_bytes()).hexdigest()
    except OSError:
        return None


def selection_files(items, selection):
    """The files the items of a selection name, key sources and linked designs, each once in order."""
    return list(dict.fromkeys(rel for selected in selection for rel in tiering.item_files(items, selected)))


def measure_seed(items, uid, message, root=None, budget=FILE_BUDGET, embed=None, rerank=None, activity=None, weights=None):
    """Measure files of the complete views alone, taking the anchor and direct parents' files outside the budget."""
    full, _ = seed_items(items, uid)
    rankings = tiering.signals(items, full, message, embed=embed, rerank=rerank, activity=activity)
    contents = {rel: read_text(root, rel) for rel in selection_files(items, full)}
    return tiering.measure(items, full, message, uid, rankings, contents, budget, weights, required=required_seed_files(items, uid))


def new_keep(context, items, uid, measured, root=None):
    """The kept system prompt, full statements, descendant titles, and references and digests for files of the full views."""
    _, outline = seed_items(items, uid)
    return {"context": context, "statements": dict(measured.statements), "outline": {selected: items[selected].title for selected in outline},
            "heavy": dict(measured.heavy), "hashes": {rel: file_digest(root, rel) for rel in measured.files}}


def refresh_keep(keep, root=None, paths=None):
    """Take the files as they are now for the session's own: the `paths` among those the session holds, else all of them."""
    hashes = keep.get("hashes")
    if isinstance(hashes, dict):
        for rel in list(hashes) if paths is None else [os.path.normpath(path) for path in paths if os.path.normpath(path) in hashes]:
            hashes[rel] = file_digest(root, rel)


def absorb(keep, items, anchor, uids):
    """Record the session's own item edits in the form each item now takes in its seed."""
    held = keep.get("statements")
    if not isinstance(held, dict) or anchor not in items:
        return
    full, descendants = seed_items(items, anchor)
    outline = keep.setdefault("outline", {})
    for uid in uids:
        held.pop(uid, None)
        outline.pop(uid, None)
        if uid in full:
            held[uid] = items[uid].description
        elif uid in descendants:
            outline[uid] = items[uid].title


def context_update(keep, items, uid, text, measured, root=None, told=()):
    """(update, kept) of a session since it started: the update heading its next prompt -- an item added, a statement edited, a heavy or new file
    the message `measured` now brings in whole, the files held back, a file changed by someone other than the session named and not resent, the
    statements `text` names -- \"\" when nothing changed; and the state kept, the system prompt in it untouched and no file taken back.
    The focus and its ancestors are told in full, a descendant as one line with its title; only their files count.
    A file the measurement now takes whole is brought in; an edit of an item in `told` is told elsewhere and left out."""
    selection, outline = seed_items(items, uid)
    held, heavy, hashes = keep.get("statements") or {}, dict(keep.get("heavy") or {}), keep.get("hashes") or {}
    titles = keep.get("outline")  # a session kept before the compact format holds no outline: its descendants are no news
    parts = []
    for selected in selection:
        description = items[selected].description
        if selected not in held:
            parts.append("\nItem added:" + statement_section(selected, description))
        elif held[selected] != description and selected not in told:
            parts.append("\nStatement edited, it now reads:" + statement_section(selected, description))
    for selected in outline:
        title = items[selected].title
        if titles is None or selected in told:
            continue
        if selected not in titles and selected not in held:
            parts.append("\nDescendant added: " + outline_line(selected, title))
        elif selected in titles and titles[selected] != title:
            parts.append("\nDescendant retitled: " + outline_line(selected, title))
    files = selection_files(items, selection)
    digests = {rel: file_digest(root, rel) for rel in files}
    contents = {rel: read_text(root, rel) for rel in files if rel in heavy or rel not in hashes}
    whole = [rel for rel in measured.whole if contents.get(rel) is not None]
    still = [rel for rel in measured.heavy if contents.get(rel) is not None and rel not in heavy]
    sources = {rel for selected in selection for rel in items[selected].sources}
    for rel in whole:
        parts.append("\nFile brought in whole:" + (source_section(rel, root) if rel in sources else design_section(rel, root)))
    parts += ["\n" + HELD_BACK.format(reference=tiering.reference(rel, contents[rel])) for rel in still if rel not in heavy]
    parts += [f"\nFile changed by someone else, not resent -- read it with the files tool: {rel}\n"
              for rel in files if rel in hashes and rel not in heavy and hashes[rel] != digests[rel]]
    if named := referenced(items, text, selection):
        parts.append("\nItems you were pointed to:" + named)
    kept = {**keep, "statements": {selected: items[selected].description for selected in selection},
            "outline": {selected: items[selected].title for selected in outline},
            "heavy": {**{rel: ref for rel, ref in heavy.items() if rel in files and rel not in whole},
                      **{rel: tiering.reference(rel, contents[rel]) for rel in still}}, "hashes": digests}
    return (CONTEXT_UPDATE + "".join(parts) if parts else ""), kept


def transcript(history, text):
    """The user's text headed by the kept messages of an exchange that has no session to resume."""
    if not history:
        return text
    lines = [f"{message.get('role') if message.get('role') in ('user', 'harness') else 'assistant'}: {message.get('text') or ''}" for message in history]
    return HISTORY_PREAMBLE + "\n".join(lines) + "\n\n" + text


def rounds_left(left):
    """The line closing a results prompt once `left` rounds or fewer remain of the turn, "" before."""
    return ROUNDS_LEFT.format(left=left) if left <= ROUNDS_WARNING else ""


def item_view(items, uid, *, children=None):
    """The item as the AI reads it back: its fields, its children in sibling order, and its own test binding names ("" for the default) and setup where declared."""
    if uid not in items:
        raise syngatelib.unknown_uid(f"unknown UID '{uid}'")
    item = items[uid]
    children = syngatelib.children_map(items) if children is None else children
    return {"uid": uid, "description": item.description, "parents": item.parents, "sources": list(item.sources),
            "children": syngatelib.sorted_children(items, children, uid),
            **({} if item.tests is None else {"tests": [name or "" for name in item.tests]}),
            **({} if item.setup is None else {"setup": dict(item.setup)})}


def content_items(items, uid, depth=None):
    """[(uid, level)] of an item's content as the content panel lays it out: the item at level 0, then its descendants depth first in sibling
    order, each once under a parent on its shortest path from the item, down to `depth` levels below it -- all of them without one."""
    if uid not in items:
        raise syngatelib.unknown_uid(f"unknown UID '{uid}'")
    if isinstance(depth, float) and depth.is_integer():
        depth = int(depth)
    if depth is not None and (isinstance(depth, bool) or not isinstance(depth, int) or depth < 0):
        raise syngatelib.tree_error("depth must be a whole number of levels, 0 or more")
    children, levels, frontier = syngatelib.children_map(items), {uid: 0}, [uid]
    while frontier:  # each item's shortest distance from the addressed one
        reached = []
        for node in frontier:
            for child in syngatelib.sorted_children(items, children, node):
                if child not in levels:
                    levels[child] = levels[node] + 1
                    reached.append(child)
        frontier = reached
    selected, placed = [], set()

    def down(node):
        selected.append((node, levels[node]))
        placed.add(node)
        if depth is None or levels[node] < depth:
            for child in syngatelib.sorted_children(items, children, node):
                if child not in placed and levels[child] == levels[node] + 1:
                    down(child)

    down(uid)
    return selected

def content(items, uid, depth=None):
    """An item's content as the AI reads it: the `@UID` section of the query view of every item `content_items` selects, in its order."""
    children = syngatelib.children_map(items)
    return "".join(item_section(item_view(items, selected, children=children)) for selected, _ in content_items(items, uid, depth))

def is_query(call):
    return call["tool"] in QUERIES


def is_run(call):
    return call["tool"] in RUNS


def is_delegation(call):
    return call["tool"] in DELEGATIONS


def is_git(call):
    return call["tool"] in GITS


def is_grep(call):
    return call["tool"] in GREPS


def is_surf(call):
    return call["tool"] in SURFS


def is_patch(call):
    return call["tool"] in PATCHES


def is_shell(call):
    return call["tool"] in SHELLS


def is_file(call):
    return call["tool"] in FILES


def is_log(call):
    return call["tool"] in LOGS


def is_setup(call):
    return call["tool"] in SETUPS


class setup_error(ValueError):
    """A setup call naming a connection, a model or an effort the models listing does not hold."""


def models_listing(connectors, current=None):
    """The models a chat may run on, one entry per model of every (name, connector) of `connectors` that tells its settings: its `connection`
    and `model`, the `family`, `tier` and `strengths` its settings give it, its `efforts`, and `current` on the model of the chat's own
    setup, `current` being its (connection, model)."""
    return [{"connection": name, "model": model["id"], **{field: model[field] for field in ("family", "tier", "strengths", "media") if field in model},
             "efforts": list(model.get("efforts") or ()), **({"current": True} if current == (name, model["id"]) else {})}
            for name, connector in connectors if hasattr(connector, "settings") for model in connector.settings().get("models") or ()]


def models_report(listing):
    """The listing as the AI reads it back: one JSON line per model under a heading line."""
    return "\n".join(["- models:", *(json.dumps(entry, ensure_ascii=False) for entry in listing)]) if listing else "- models: none"


def recommend_setup(listing, call):
    """The line reporting the recommendation a setup call makes: the connection and model it names must be an entry of `listing`, and the
    effort it names, when it names one, one that entry lists; anything else raises `setup_error`."""
    chosen = next((entry for entry in listing if (entry["connection"], entry["model"]) == (call["connection"], call["model"])), None)
    if chosen is None:
        raise setup_error(f"{call['model']} of {call['connection']} is not in the models listing — call models and name one of its entries")
    effort = call.get("effort") or None
    if effort is not None and effort not in chosen["efforts"]:
        raise setup_error(f"{call['model']} of {call['connection']} lists no effort '{effort}' — its efforts: {', '.join(chosen['efforts']) or 'none'}")
    return f"- setup {call['connection']} {call['model']}{f' at {effort}' if effort else ''}: {' '.join(str(call['reason']).split())}"


def requirement_key(entry):
    """(argv, output) of a well-formed requirement -- a mapping of a `command` that is a non-empty list of words and an optional `output`
    text --, None of any other entry."""
    if not isinstance(entry, dict):
        return None
    command, output = entry.get("command"), entry.get("output")
    if not (isinstance(command, list) and command and all(isinstance(word, str) for word in command)) or not (output is None or isinstance(output, str)):
        return None
    return tuple(command), output


def probe(root, command, output=None, timeout=None):
    """Whether a requirement is met: `command` run in `root` without a shell or stdin exits 0 within `timeout` seconds (`PROBE_TIMEOUT`)
    and, where `output` is named, prints it on its stdout or stderr."""
    try:
        done = subprocess.run(list(command), cwd=root, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=PROBE_TIMEOUT if timeout is None else timeout)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    return done.returncode == 0 and (output is None or output in done.stdout or output in done.stderr)


class requirement_probes:
    """The outcomes of the requirements probed in one server's run for the project `root`, keyed by command and output: each probed once,
    at its first need, and kept for every later read."""

    def __init__(self, root=None):
        self.root, self.outcomes, self.lock = Path(root or syngatelib.ROOT), {}, threading.Lock()

    def met(self, entry):
        """Whether the requirement `entry` is met, a malformed one never."""
        key = requirement_key(entry)
        if key is None:
            return False
        with self.lock:
            if key not in self.outcomes:
                self.outcomes[key] = probe(self.root, *key)
            return self.outcomes[key]


def offer(library, probes):
    """The offered part of `library`, in its order: every prompt whose requirements `probes` finds met, and of the prompts naming one feature
    only the first by rank -- a lower one first, an unranked one after every ranked, ties by name -- whose requirements are, the others
    of the feature probed no further."""
    taken, offered = set(), set()
    for entry in sorted(library.values(), key=lambda entry: (entry.rank is None, entry.rank or 0, entry.name)):
        if entry.feature is not None and entry.feature in taken:
            continue
        if all(probes.met(requirement) for requirement in entry.requires):
            offered.add(entry.name)
            if entry.feature is not None:
                taken.add(entry.feature)
    return {name: entry for name, entry in library.items() if name in offered}


def offered_library(root=None, library=None, probes=None):
    """The library a chat on the project `root` is offered: the `offer` of `library` -- the shipped one by default -- under `probes`, those of
    one server's run, a new set without them; a live view taking the prompt files as they are at every access, a requirement once probed
    not run again."""
    probes = requirement_probes(root) if probes is None else probes
    return live_mapping(lambda: offer(read_library(library), probes))


def run_report(items, targets, records, output=()):
    """The outcome of a run as the AI reads it back: one line per addressed leaf binding -- `targets` being (uid, binding|None),
    None standing for every binding of the leaf -- with pass/fail, a binding without a record having failed, then the captured
    output of every failed routine; a failed binding no routine output tells of -- one the runner could not run or address --
    shows the lines of the run's `output` naming its item, else the run's last lines."""
    lines, logs = [], []
    for uid, name in targets:
        declared = [name] if name else list(items[uid].tests) if uid in items and items[uid].is_leaf else []
        for binding in declared or [found for found_uid, found in records if found_uid == uid] or [None]:
            found = list({record["name"]: record for record in records.get((uid, binding), [])}.values())
            label = f"{uid}:{binding}" if binding else uid
            passed = bool(found) and all(record["passed"] for record in found)
            lines.append(f"- {label}: {'pass' if passed else 'fail'}")
            told = [record["log"] for record in found if not record["passed"] and record["log"]]
            if not passed and not told:
                told = ["\n".join([line for line in output if uid in line] or list(output)[-RUN_TAIL:]) or "the run left no record and no output"]
            logs += [f"{label} output:\n{log}" for log in told]
    return "\n".join(lines + logs)


class connection_error(Exception):
    pass


class query_error(ValueError):
    pass


class protocol_error(ValueError):
    pass


# The phases a turn passes, by the name its failure is told with (ORCHESTRATOR-FAILURE-PHASE).
PREPARATION, MATCH, MEASURING, QUERY, FORMAT, SCAN, EXECUTION = PHASES = (
    "turn preparation", "agent match", "file measuring", "LLM query", "answer format", "security scan", "tool execution")


class turn_failure(Exception):
    """A fault the chat's model cannot be told within the turn, which ends at `phase` with the `diagnosis` (ORCHESTRATOR-FAILURE-PHASE)."""

    def __init__(self, phase, diagnosis):
        self.phase, self.diagnosis = phase, str(diagnosis) or "no diagnosis"
        super().__init__(self.diagnosis)


class malformed_answer(str):
    """A carrier's raw answer retained for the log, with the reason the parser must refuse it."""

    def __new__(cls, content, reason):
        answer = super().__new__(cls, content)
        answer.reason = reason
        return answer

    def __getnewargs__(self):
        """The raw answer and its refusal reason, both needed to reconstruct the string subclass."""
        return str(self), self.reason


def call_target(anchor, call):
    """What a call addresses, as its refusal names it: the item, `@` standing for the anchored one, or the skill."""
    if "uid" not in call:
        return call["name"]
    return anchor if call["uid"] == "@" else call["uid"]

def run_targets(anchor, call):
    """The items a test call addresses, each once in order: its `uid` or every one of a list of them, `@` standing for the anchored item."""
    return list(dict.fromkeys(anchor if uid == "@" else uid for uid in (call["uid"] if isinstance(call["uid"], list) else [call["uid"]])))


FENCE_LINE_RE = re.compile(r'^ {0,3}(`{3,}|~{3,})([^\n]*)$', re.MULTILINE)


def plain_blocks(reply):
    """The text and top-level syngate blocks of a plain answer; a fence shown inside another fence is documentation."""
    fence, start, body, cursor, blocks, text = None, None, 0, 0, [], []
    for line in FENCE_LINE_RE.finditer(reply):
        mark, info = line.group(1), line.group(2).strip()
        if fence is None:
            fence = mark
            if mark == '```' and info == 'syngate':
                start, body = line.start(), line.end()
        elif not info and mark.startswith(fence):
            if start is not None:
                text.append(reply[cursor:start])
                blocks.append(reply[body:line.start()])
                cursor, start = line.end(), None
            fence = None
    if start is not None:
        raise protocol_error("tree calls are cut off before their closing fence")
    return ''.join([*text, reply[cursor:]]), blocks


def call_shape_error(raw):
    """The format mistake of standalone call-shaped JSON on the plain carrier, or None for ordinary text."""
    if not raw.startswith(('{', '[')):
        return None
    try:
        value, end = json.JSONDecoder().raw_decode(raw)
    except ValueError:
        return BROKEN_ANSWER if CALL_SHAPE_RE.match(raw) else None
    rest = raw[end:].lstrip()
    if rest and not CALL_SHAPE_RE.match(rest) and not rest.startswith('```syngate'):
        return None  # e.g. a JSON example followed by an explanation
    if isinstance(value, dict):
        if 'tool' in value:
            return BARE_CALL
        if 'kind' in value or 'calls' in value:
            return BROKEN_ANSWER
    elif isinstance(value, list) and any(isinstance(call, dict) and 'tool' in call for call in value):
        return BARE_CALL
    return None


def split_reply(reply):
    """(text, calls) of an answer: the text said beside its calls, "" when none, and the calls -- None for a plain text answer. A structured
    answer carries them as its `calls` and `text` fields; a plain one as the `syngate` blocks, which join in order, the prose around them
    being its text with leaked tool markup taken out. Malformed JSON in a block is refused, and so are calls written as native tool-use
    markup with no block, which would otherwise end the turn as text. A structured `kind: calls` answer leaving `calls` out carries
    the empty list, so it is refused as a calls answer giving none rather than ending the turn on its text."""
    if isinstance(reply, malformed_answer):
        raise protocol_error(reply.reason)
    if isinstance(reply, dict):
        if "tool" in reply:
            raise protocol_error(BARE_CALL)
        if (reply.get("kind") not in ("text", "calls") or reply.keys() - {'kind', 'calls', 'text'}
                or reply.get('text') is not None and not isinstance(reply['text'], str)):
            raise protocol_error(BROKEN_ANSWER)
        calls = reply.get("calls")
        if reply.get("kind") == "text" and (calls is None or calls == []):
            return reply.get("text") or "", None
        return reply.get("text") or "", [] if calls is None and reply.get("kind") == "calls" else calls
    if not isinstance(reply, str):
        raise protocol_error(BARE_CALL if isinstance(reply, list) else BROKEN_ANSWER)
    raw = reply.lstrip()
    if error := call_shape_error(raw):
        raise protocol_error(error)
    text, blocks = plain_blocks(reply)
    if not blocks:
        if LEAKED_CALL_RE.match(raw):
            # a model trained on native tool use may write its calls that way: ending the turn on them as text would leave them unrun
            raise protocol_error(LEAKED_CALL)
        return reply, None
    calls = []
    for block in blocks:
        try:
            parsed = json.loads(block)
        except ValueError as exc:
            raise protocol_error(f"tree calls are not valid JSON: {exc}") from None
        if not isinstance(parsed, list):
            raise protocol_error("tree calls must be a non-empty JSON list of objects")
        calls += parsed
    return TOOL_MARKUP_RE.sub("", text).strip(), calls


def field_error(value, schema, path):
    """The first mismatch against the library's call schema vocabulary, naming the field to correct."""
    if schema is True:
        return None
    if schema is False:
        return f"{path}: unexpected field"
    unsupported = schema.keys() - {'anyOf', 'enum', 'const', 'type', 'required', 'properties', 'items', 'additionalProperties',
                                   'description', 'title', 'default', 'examples', '$comment'}
    if unsupported:
        return f"{path}: unsupported schema keyword {min(unsupported)}"
    if 'anyOf' in schema and all(field_error(value, shape, path) for shape in schema['anyOf']):
        return f"{path}: does not match any allowed shape"
    for choices in ([schema['const']] if 'const' in schema else None, schema.get('enum')):
        if choices is not None and not any(value == choice and isinstance(value, bool) == isinstance(choice, bool) for choice in choices):
            return f"{path}: value not allowed"
    kind = schema.get('type')
    types = {'string': str, 'array': list, 'object': dict, 'boolean': bool, 'integer': int, 'number': (int, float), 'null': type(None)}
    def matches(name):
        if name == 'integer' and isinstance(value, float):
            return value.is_integer()
        return isinstance(value, types.get(name, ())) and not (name in ('integer', 'number') and isinstance(value, bool))

    if kind and not any(matches(name) for name in (kind if isinstance(kind, list) else [kind])):
        return f"{path}: expected {kind}"
    if isinstance(value, list) and 'items' in schema:
        for index, item in enumerate(value):
            if error := field_error(item, schema['items'], f'{path}[{index}]'):
                return error
    if isinstance(value, dict):
        for key in schema.get('required', ()):
            if key not in value:
                return f"{path}: missing {key}"
        for key, item in value.items():
            shape = schema.get('properties', {}).get(key, schema.get('additionalProperties', True))
            if error := field_error(item, shape, f'{path}.{key}'):
                return error
    return None


def parse_reply(reply, known=None, *, schemas=None, has_media=False):
    """("chat", text) for a plain answer, ("calls", [call, ...]) for the tree calls of an answer, the text said beside them split off by
    `split_reply` (`query` hands it to the chat as a message). Every call is checked against `known`, the calls the answer may carry with
    their required fields, those of the tool library by default; a blank answer needs media kept from this dispatch."""
    text, calls = split_reply(reply)
    if calls is None:
        if not has_media and not text.strip():
            raise protocol_error(EMPTY_ANSWER)
        return "chat", text
    if isinstance(calls, list) and not calls:
        raise protocol_error(NO_CALLS)
    if not isinstance(calls, list) or not all(isinstance(call, dict) for call in calls):
        raise protocol_error("tree calls must be a non-empty JSON list of objects")
    if known is None:
        if schemas is None:
            schemas = call_schemas(load_prompts())
        known = {tool: [field for field in shape['required'] if field != 'tool'] for tool, shape in schemas.items()}
    for call in calls:
        tool = call.get("tool")
        if not isinstance(tool, str) or tool not in known:
            raise protocol_error(f"unknown tree call {tool!r}")
        listed = tool in RUNS and isinstance(call.get("uid"), list)
        missing = [name for name in known[tool] if not (isinstance(call.get(name), str) and call[name].strip() or listed and name == "uid")]
        if missing:
            raise protocol_error(f"{tool}: missing {', '.join(missing)}")
        if listed and not (call["uid"] and all(isinstance(uid, str) and uid.strip() for uid in call["uid"])):
            raise protocol_error("test: uid must be a UID, a glob or a non-empty list of them")
        if listed and "name" in call:
            raise protocol_error(TEST_LIST_NAMED)
        if tool == "agent" and "name" in call:
            raise protocol_error(AGENT_NAME_REFUSED)
        if tool == "agent" and not any(isinstance(call.get(field), str) and call[field].strip() for field in ("uid", "session")):
            raise protocol_error("agent: missing uid or session")
        if "wait" in call and not isinstance(call["wait"], bool):
            raise protocol_error(f"{tool}: wait must be true or false")
        if "background" in call and not isinstance(call["background"], bool):
            raise protocol_error(f"{tool}: background must be true or false")
        if tool == "context" and "label" in call and not (isinstance(call["label"], str) and call["label"].strip()):
            raise protocol_error("context: label must be a line of text")
        if tool == "context" and "for" in call and not (isinstance(call["for"], str) and call["for"].strip()):
            raise protocol_error("context: for must be a line of text")
        if tool == "edit" and not ((isinstance(call.get("description"), str) and call["description"].strip())
                                   or any(isinstance(call.get(field), list) for field in ("sources", "tests"))
                                   or "setup" in call and (call["setup"] is None or isinstance(call["setup"], dict))):
            raise protocol_error(f"edit: missing {' or '.join(EDITABLE)}")
        if schemas is not None and (error := field_error(call, schemas[tool], tool)):
            raise protocol_error(error)
    return "calls", calls


def apply_call(items, anchor, call, syngate_dir=None, measure=None, library=None, *, connection=None):
    """Perform one parsed Syngate API call against the loaded tree, `@` standing for the
    anchored item. -> the line reporting what it did, or what a query read; a refusal raises
    `syngatelib.tree_error`.

    No call passes `clear`: a stamp an AI answer moves is deliberately left
    standing over the changed content, so the user meets a violated review
    rather than a silently unreviewed item.

    A `context` call uses `library` in the connection's delivery mode. `measure`, when supplied, maps the item's UID and the call's `for`
    text to file references. A `skill` call reads from the same library, which defaults to the shipped one."""
    at = lambda value: anchor if value == "@" else value
    tool, uid = call["tool"], at(call.get("uid"))
    if tool in RUNS or tool in DELEGATIONS or tool in GITS or tool in GREPS or tool in SURFS or tool in PATCHES or tool in SHELLS or tool in FILES or tool in LOGS or tool in SETUPS:
        raise syngatelib.tree_error(f"{tool} runs through the page's harness, not against the tree")
    if tool == "skill":
        skill = skills_of(read_library(library)).get(call["name"])
        if skill is None:
            raise syngatelib.tree_error(f"unknown skill '{call['name']}'")
        return f"- skill {call['name']}:\n{skill.text}"
    if tool == "query":
        if call.get("uid") == "@":
            raise syngatelib.tree_error(QUERY_ANCHOR_REFUSED)
        return f"- {uid}: {json.dumps(item_view(items, uid), ensure_ascii=False)}"
    if tool == "context":
        heavy = measure(uid, call.get("for")) if measure and uid in items else None
        root = Path(syngate_dir).parent if syngate_dir else None
        seed = seed_context(items, uid, root=root, head=seed_head(connection, library), label=call.get("label"), heavy=heavy)
        return f"- context of {uid}:\n{seed}"
    if tool == "content":
        return f"- content of {uid}:\n{content(items, uid, call.get('depth'))}"
    if tool == "add":
        parent = at(call.get("parent") or "@")
        family = syngatelib.sorted_children(items, syngatelib.children_map(items), parent) if parent in items else []
        last = items[family[-1]] if family else items.get(parent)
        syngatelib.add_item(items, uid, [parent], description=call["description"], tests=call.get("tests"),
                            folder=last.folder if last else None, order=last.order + 10 if family else 0,
                            sources=call.get("sources"), syngate_dir=syngate_dir)
        return f"- added {uid} under {parent}"
    if tool == "edit":
        syngatelib.edit_item(items, uid, {field: call[field] for field in EDITABLE if field in call})
        return f"- edited {uid}"
    if tool == "remove":
        syngatelib.delete_item(items, uid)
        return f"- removed {uid}"
    if tool == "rename":
        syngatelib.rename_item(items, uid, call["new_uid"])
        return f"- renamed {uid} to {call['new_uid']}"
    if tool != "move":
        raise syngatelib.tree_error(f"{tool} is not a call of the tree")
    source, target, link = at(call.get("from")), at(call["to"]), bool(call.get("link"))
    if source is None and uid in items and len(items[uid].parents) == 1:
        source = items[uid].parents[0]
    if source is None and uid in items and not link:
        raise syngatelib.tree_error(f"{uid} has several parents; name the one to re-point in 'from' or pass 'link'")
    syngatelib.move_item(items, uid, target, before=at(call.get("before")), source=source, link=link)
    return f"- moved {uid} under {target}"


def squeezed(text):
    """The text with every run of whitespace turned into one space, the ends stripped: how two reports of one message are compared."""
    return " ".join(str(text).split())


def query(connectors, items, uid, text, connector, model, effort, modes=(), session=None, history=(), root=None, on_step=None, stopped=None,
          library=None, images=(), agent=None, context=None, on_open=None):
    """(reply text, session id) of one exchange anchored at `uid` -- or, for an off-context `agent`, started from its chat above the agent's
    prompt alone, without seed context, the agent handed to the dispatch -- sent through the named connection with the exact model, effort and call modes,
    every step of the turn reaching `on_step` as it happens; `stopped` tells the connection whether the turn was stopped meanwhile.
    The `images` -- each `{media_type, data}`, the data in base64 -- go with the text, handed to the dispatch only when there are any; one the
    model does not take (`media_refusal`) raises `query_error` before anything is prepared.
    The seed context -- its key sources read from `root` -- grows by the statements the text references; without a session to resume,
    the kept `history` heads the text. The prompt `library` (the shipped one by default) heads the seed context as the default prompt, or,
    for a connection with native library delivery, only by its default skills; it is handed to the dispatch of every connection that
    declares its library delivery. The text said beside the calls of the answer becomes a message step only when the connection has not
    streamed it already -- as a message of its own or within one, whitespace aside -- so a text is one block however it was reported.
    A model listing no efforts goes with the effort None. A `context` given -- the system prompt a session
    composed once -- is sent as it stands in place of one composed now. `on_open` goes to the dispatch of a connection taking mid-round
    input (`deliver`), which calls it once its round can take it."""
    connection = connectors.get(connector)
    if agent is None and uid not in items:
        raise query_error(f"unknown UID '{uid}'")
    if connection is None:
        raise query_error(f"unknown connector '{connector}'")
    if model not in connection.models or effort not in (*connection.efforts, None):
        raise query_error(f"unknown model '{model}' or effort '{effort}'")
    if not set(modes) <= set(connection.modes):
        raise query_error(f"unknown mode in {sorted(modes)}")
    if not text.strip():
        raise query_error("empty input")
    for part in images:  # a part the model does not take fails the turn before its message is prepared
        if (refusal := media_refusal(part, connection, model)) is not None:
            raise query_error(refusal)
    library = read_library(library)
    if agent is not None:
        context = agent_prompt(agent, library, getattr(connection, "library_delivery", "text"))
    elif context is None:
        context = system_context(connection, items, uid, text, root, library)
    streamed = []

    def hear(step):
        if step.get("kind") == "message":
            streamed.append(squeezed(step.get("text")))
        if on_step:
            on_step(step)

    sent = text if session else transcript(history, text)
    asked = None if agent is None else wirelog.record("request", f"agent {agent.name}", agent_target(agent, connector, model),
                                                      {"model": model, "effort": effort, "modes": list(modes), "session": session,
                                                       "system": context, "text": sent, **({"images": list(images)} if images else {})})
    try:
        answer, session = connection.dispatch(context, sent, model=model, effort=effort, modes=modes,
                                              session=session, on_step=hear if on_step else None, **({"stopped": stopped} if stopped else {}),
                                              **({"library": library} if hasattr(connection, "library_delivery") else {}),
                                              **({"images": list(images)} if images else {}), **({"agent": agent} if agent is not None else {}),
                                              **({"on_open": on_open} if on_open and hasattr(connection, "deliver") else {}))
    except connection_error as err:
        if agent is not None:
            wirelog.failure(f"agent {agent.name}", err, answers=asked)
        raise
    if agent is not None:
        wirelog.record("response", agent_target(agent, connector, model), f"agent {agent.name}", {"answer": answer, "session": session}, answers=asked)
    try:
        beside, calls = split_reply(answer)
    except protocol_error:
        beside, calls = "", None  # the turn refuses the malformed calls itself
    said = squeezed(beside)
    if on_step and calls is not None and said and not any(said in earlier for earlier in streamed):
        on_step({"kind": "message", "text": beside})
    return answer, session


def verdict(connectors, agent, data, connector, model, effort=None, library=None):
    """Send fenced data to an orchestrator agent in a fresh exchange using its own prompt and schema.
    Return the JSON object to the harness or raise `protocol_error` for an invalid response."""
    connection = connectors.get(connector)
    if connection is None:
        raise query_error(f"unknown connector '{connector}'")
    library = read_library(library)
    context, message = agent_prompt(agent, library), f"{SOURCE_FENCE}\n{data}\n{SOURCE_FENCE}"
    stage, target = f"agent {agent.name}", agent_target(agent, connector, model)
    asked = wirelog.record("request", stage, target, {"model": model, "effort": effort, "system": context, "text": message})
    try:
        answer, _ = connection.dispatch(context, message, model=model, effort=effort, agent=agent,
                                        **({"library": library} if hasattr(connection, "library_delivery") else {}))
    except connection_error as err:
        wirelog.failure(stage, err, answers=asked)
        raise
    wirelog.record("response", target, stage, answer, answers=asked)
    if isinstance(answer, str):
        try:
            answer = json.loads(answer)
        except ValueError:
            wirelog.failure(stage, f"the {agent.name} agent answered no JSON", answers=asked, payload=answer)
            raise protocol_error(f"the {agent.name} agent answered no JSON") from None
    if not isinstance(answer, dict):
        wirelog.failure(stage, f"the {agent.name} agent answered no JSON object", answers=asked, payload=answer)
        raise protocol_error(f"the {agent.name} agent answered no JSON object")
    return answer


def agent_target(agent, connector, model):
    """The role of an agent with the locator its call went to, as the wire log names it: `agents.commit → local/qwen`."""
    return f"agents.{agent.name} → {connector}/{model}"


def read_json(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_jsonl(path):
    try:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    entries = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    return entries


# The kind of a media part by its media type: an exact type, else a `kind/` prefix.
MEDIA_KINDS = {"application/pdf": "document", "image/": "image", "audio/": "audio", "video/": "video"}


def media_kind(media_type):
    """The kind of a media type -- image, document, audio or video --, None for any other type or none."""
    kind = str(media_type or "").strip().lower()
    if "/" not in kind or not kind.split("/", 1)[1]:
        return None
    return MEDIA_KINDS.get(kind) or MEDIA_KINDS.get(kind.split("/", 1)[0] + "/")


def part_kind(part):
    """The kind of a media part `{media_type, data, name}`, read from its media type alone."""
    return media_kind(part.get("media_type") if isinstance(part, dict) else None)


# The input types of a model whose connection's settings declare no `media` for it: the images every connection carries today.
IMAGE_TYPES = ("image/png", "image/jpeg", "image/gif", "image/webp")
MEDIA_TYPE_RE = re.compile(r"[a-z0-9][a-z0-9.+-]*/[a-z0-9][a-z0-9.+-]*")
# The line a WebSurf result gets for a screenshot the model takes no input of.
IMAGE_WITHHELD = "The image is withheld, not attached: {model} takes no {media_type}."


def model_inputs(connection, model):
    """The media types `model` of `connection` takes as input -- each an exact type or a `kind/*` pattern -- as the `media` of its entry in the
    connection's settings declares them; `IMAGE_TYPES` for a model declaring none."""
    settings = connection.settings() if hasattr(connection, "settings") else {}
    entry = next((entry for entry in settings.get("models") or () if isinstance(entry, dict) and entry.get("id") == model), {})
    inputs = entry["media"].get("input") if isinstance(entry.get("media"), dict) else None
    return tuple(str(media_type).strip().lower() for media_type in inputs) if isinstance(inputs, (list, tuple)) else IMAGE_TYPES


def media_refusal(part, connection, model):
    """None where `model` of `connection` accepts the media part -- its exact media type one of the model's input types, or matched by a `kind/*`
    pattern of them -- else the refusal naming the part, its media type, the model and the types it takes; an unreadable type is refused as unknown."""
    takes, given = model_inputs(connection, model), part if isinstance(part, dict) else {}
    raw = given.get("media_type")
    media_type = raw.strip().lower() if isinstance(raw, str) and MEDIA_TYPE_RE.fullmatch(raw.strip().lower()) else None
    if media_type is not None and (media_type in takes or media_type.split("/", 1)[0] + "/*" in takes):
        return None
    name = str(given.get("name") or "").strip() or "a part"
    return f"{name}: {media_type or 'an unknown media type'} is not accepted by {model} — it takes {', '.join(takes) or 'none'}"


def media_split(parts, connection, model):
    """(accepted, refused) of the media `parts` for `model` of `connection`, each in order."""
    refused = [part for part in parts if media_refusal(part, connection, model) is not None]
    return [part for part in parts if all(part is not other for other in refused)], refused


# Native tool-use markup a model trained on it may leak around a fenced call block when its tools come as text.
TOOL_MARKUP_RE = re.compile(r"</?(?:antml:)?(?:function_calls|invoke|parameter)\b[^>]*>")
# Such markup naming a tool with no call block beside it: the calls the model meant, written where the harness does not read them.
LEAKED_CALL_RE = re.compile(r"<(?:[｜|]DSML[｜|]\s*|antml:)?(?:invoke\s+name\s*=|function_calls\b)", re.I)
CALL_SHAPE_RE = re.compile(r'\[?\s*\{\s*"(?:tool|kind|calls)"\s*:')
CALL_GUIDANCE = 'use one answer object such as {"kind":"text","text":"Done."}, or put the JSON call list in its calls field with kind "calls"; in plain delivery use one ```syngate block'
LEAKED_CALL = "native tool-use markup is not a call carrier: " + CALL_GUIDANCE
BARE_CALL = "bare tool calls have no answer envelope: " + CALL_GUIDANCE
BROKEN_ANSWER = "expected one valid answer object: " + CALL_GUIDANCE


# The Claude Code connector lives in `claude_code.py`; its names are read here as they are there, the prompt files' live views alone staying
# this module's own. `CONNECTORS` stays the registry of the built-in connections; the OpenAI-compatible API connections come from the server
# settings (`api_connection`).
_MOVED = ("CLAUDE_EFFORTS", "CLAUDE_MODEL_EFFORTS", "CLAUDE_MODELS", "CLAUDE_MEDIA", "AGENT_TOOLS", "WORKFLOW_TOOL", "ANSWER_TOOL",
          "claude_code_connector", "turn_steps", "live_round", "wire_chunks", "claude_transcripts_dir", "message_content",
          "write_skill_plugin", "gateway_scrubber")


def __getattr__(name):
    """A name of the Claude Code connector, read in `claude_code.py`."""
    from . import claude_code
    if name == "CONNECTORS":
        return {"claude_code": claude_code.claude_code_connector}
    if name in _MOVED:
        return getattr(claude_code, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
