# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Turn pruning of the Orchestrator (ORCHESTRATOR-PRUNE, design/orchestrator/turn_pruning.md): what the user marks of a turn, cut out of the
session and leaving a stub line in its place -- nothing judged when a turn ends, no model asked what to keep. Pure: no chat, no connection
and no file is touched; the page keeps the state `new_state` makes with its chat log and does the sending, the log and the page marks."""

import json
import re

LINE_LIMIT = 120  # characters of the line one call of a pruned batch keeps
CACHE_TTL = 300  # seconds a provider keeps the cache of a request's prefix: a session last asked longer ago is sent uncached anyway
REPLY = "reply"  # the step part of the key of the turn's closing text, which is no step


class refused(Exception):
    """A switch the pruning does not allow."""


def key(turn, number):
    """The key of a step -- or of the `REPLY` -- of a turn in the state and in the verdicts."""
    return f"{turn}:{number}"


def new_state():
    """The pruning state of one conversation, kept with its chat log and dropped with its reset: the switches the user set, those the running
    session holds and those its next one will, the stubs not yet carried and, by turn, the span each of its turns left in the session its
    connection keeps. Nothing else is judged: a turn that ends adds no verdict. Every value is JSON."""
    return {"applied": {}, "switches": {}, "stubs": [], "spans": {}}


def renumbered(state, turns):
    """A copy of a kept pruning state with every turn it names by its number -- the keys of the verdicts and switches, the spans, the stub
    lines -- renumbered by `turns`, old number -> new; what names a turn `turns` lacks is left out, a part that is not of the state's shape
    left as it is."""
    def key(found):
        turn, _, step = str(found).partition(":")
        return f"{turns[int(turn)]}:{step}" if turn.isdigit() and int(turn) in turns else None

    def told(value):
        if isinstance(value, str):
            return re.sub(r"\[turn (\d+) ", lambda found: f"[turn {turns.get(int(found[1]), found[1])} ", value)
        if isinstance(value, list):
            return [told(each) for each in value]
        return {name: told(each) for name, each in value.items()} if isinstance(value, dict) else value

    moved = dict(state)
    for bucket in ("applied", "switches"):
        if isinstance(state.get(bucket), dict):
            moved[bucket] = {key(found): told(value) for found, value in state[bucket].items() if key(found)}
    if isinstance(state.get("spans"), dict):
        moved["spans"] = {str(turns[int(turn)]): span for turn, span in state["spans"].items() if str(turn).isdigit() and int(turn) in turns}
    if isinstance(state.get("stubs"), list):
        moved["stubs"] = told(state["stubs"])
    return moved


def prunable(step):
    """Whether a step may be pruned at all: what the user wrote never is."""
    return step.get("kind") != "user"


def first_line(text):
    """The first line of `text` that holds anything, cut at `LINE_LIMIT` characters."""
    line = next((line.strip() for line in str(text or "").splitlines() if line.strip()), "")
    return line if len(line) <= LINE_LIMIT else line[:LINE_LIMIT - 1] + "…"


def stub_line(turn, number, what):
    """The one line a pruned step leaves in the session: its turn, its step and what it was."""
    return f"[turn {turn} {REPLY if number == REPLY else f'step {number}'}: {what} — read with log]"


def describe(step):
    """What a step was, in a few words: the stub of one pruned by hand, and the stubs handed to the prune agent."""
    kind = step.get("kind") or "step"
    if kind == "tool":
        given = step.get("input") if isinstance(step.get("input"), dict) else {}
        what = next((given[field] for field in ("file_path", "path", "pattern", "query", "url", "command") if isinstance(given.get(field), str)), "")
        return first_line(f"tool {step.get('name')} {what}")
    if kind == "calls":
        told = [named(call) for given in step.get("inputs") or () for call in given_calls(given)]
        return first_line(", ".join(told)) if told else f"calls {', '.join(step.get('tools') or ())}".strip()
    if kind == "agent":
        return "agent" + (f" @{step['uid']}" if step.get("uid") else "")
    return {"user": "user message", "message": "AI text", "diff": "file changes"}.get(kind, kind)


def named(call):
    """A call by what it reads or does: its tool and the item, file or pattern it names."""
    tool = str(call.get("tool"))
    what = next((call[field] for field in ("uid", "path", "command", "search", "name") if isinstance(call.get(field), str) and call[field].strip()), "")
    return f"{tool} {what}".strip()


def given_calls(given):
    """The calls a calls step records as the input of one result: a call, the list of calls a run joins, or nothing."""
    return [call for call in (given if isinstance(given, list) else [given]) if isinstance(call, dict)]


def form(verdict):
    """What the session holds in place of the pruned step: one line for each call of an applied batch, else the stub."""
    return list(verdict["lines"]) if verdict.get("lines") else [verdict["stub"]]


def switch(state, turn, number, step, pruned):
    """Set by hand whether the message `number` of `turn` -- the `step` itself handed -- is pruned: it returns a pruned one to the session or
    cuts a kept one, in the conversation's next session; the running one is not changed. What the user wrote is never cut."""
    if not prunable(step):
        raise refused("a user message is never pruned")
    state["switches"][key(turn, number)] = {"rule": "hand", "stub": stub_line(turn, number, describe(step))} if pruned else None
    return state


def pruned_next(state):
    """The verdicts the next session will hold, by key: those applied and those waiting, the switches set by hand over them."""
    settled = {**state["applied"], **state["switches"]}
    return {found: verdict for found, verdict in settled.items() if verdict}


def settle(state, upto=None):
    """Bring the running session to the pruning its next session would hold -- the switches set by hand applied, their stubs left for the
    next message to carry -- as a replay of its turns does: every one, or with `upto` those of the turns up to it; its spans stay."""
    settled = pruned_next(state)
    moved = {found: verdict for found, verdict in state["switches"].items() if upto is None or int(found.split(":", 1)[0]) <= upto}
    held = {found: verdict for found, verdict in settled.items() if found in state["applied"] or found in moved}
    standing = {verdict["stub"] for verdict in held.values()}  # a stub not yet carried of a step switched back stays out
    state["stubs"] = [stub for stub in state["stubs"] if stub in standing] + [verdict["stub"] for found, verdict in held.items() if found not in state["applied"]]
    state["applied"] = {**{found: verdict for found, verdict in state["applied"].items() if found not in moved}, **held}
    for found in moved:
        del state["switches"][found]
    return state


def new_session(state):
    """Start the conversation's next session: `settle`, the old session's spans dropped with it."""
    settle(state)
    state["spans"] = {}
    return state


def changed_turn(state):
    """The earliest turn holding a step or reply the next session would hold otherwise than the running one -- a switch set by hand either
    way -- None while there is none."""
    changed = set(state["applied"]) ^ set(pruned_next(state))
    return min((int(found.split(":", 1)[0]) for found in changed), default=None)


def note_span(state, turn, span):
    """Keep the `span` the ended `turn` left in its connection's transcript, its last request's tokens being the size of the session; a turn
    the transcript does not show -- None -- leaves both as they were."""
    if span:
        state["spans"][str(turn)] = span
        if type(span.get("tokens")) is int:
            state["size"] = span["tokens"]
    return state


def worth(cut, sent, last, now):
    """Whether bringing a verdict on a turn ahead of the tail into the running session pays: the provider's cache of the session expired --
    its last request `CACHE_TTL` seconds ago or more, or not known -- or the tokens it `cut` are at least those it `sent` again uncached."""
    return last is None or now - last >= CACHE_TTL or (cut > 0 and cut >= sent)


def tokens(messages):
    """The tokens the session `messages` cost, at four characters to a token."""
    return sum(len(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)) for content in (m.get("content") for m in messages)) // 4


def head(turn, steps, reply, verdicts):
    """The answered `turn` as a new session's head holds it, {role, text} each in order: the user's messages queued into it, its AI texts, the
    result of every step no verdict cut -- a batch of calls, a tool of the connection's own, a subagent's report -- as the harness's, the
    form of every cut one in its place, and its reply or the reply's stub."""
    said = []
    for number, step in enumerate(steps, 1):
        kind, verdict = step.get("kind"), verdicts.get(key(turn, number))
        if kind == "user":
            said.append({"role": "user", "text": str(step.get("text") or "")})
        elif verdict:
            said.append({"role": "harness", "text": "\n".join(form(verdict))})
        elif kind == "message":
            said.append({"role": "ai", "text": str(step.get("text") or "")})
        elif kind == "calls":
            said.append({"role": "harness", "text": "\n".join(str(line) for line in step.get("lines") or ())})
        elif kind == "tool":
            said.append({"role": "harness", "text": f"{describe(step)}\n{step.get('result') or ''}"})
        elif kind == "agent":
            said.append({"role": "harness", "text": f"{describe(step)}: {step.get('report') or ''}"})
    stub = verdicts.get(key(turn, REPLY))
    said.append({"role": "harness", "text": stub["stub"]} if stub else {"role": "ai", "text": str(reply or "")})
    return [entry for entry in said if entry["text"].strip()]


def take_stubs(state):
    """The stubs of the steps pruned since the last message, taken once."""
    stubs, state["stubs"] = state["stubs"], []
    return stubs


def carry(text, stubs):
    """The harness's next message `text` carrying the `stubs`: they stand ahead of it, never in an AI message."""
    return "\n".join([*stubs, "", text]) if stubs else text


def marked(turn, steps, verdicts):
    """The steps of the turn as the log keeps them: whole, each pruned one with the `pruned` mark added -- a state apart from the fold and
    drop marks, which stay as they were."""
    return [{**step, "pruned": True} if key(turn, number) in verdicts else dict(step) for number, step in enumerate(steps, 1)]


def log_view(message, state):
    """A message of the chat log as the page shows it: whole, every step and the reply of its turn the running session holds pruned carrying
    the `pruned` mark and, where the conversation's next session will hold it otherwise, `prune_next` telling how -- marks apart from the fold."""
    number, now, upcoming = message.get("turn"), state["applied"], pruned_next(state)
    if not isinstance(number, int) or not (now or upcoming):
        return dict(message)

    def marks(found):
        return {**({"pruned": True} if found in now else {}), **({"prune_next": found in upcoming} if (found in now) != (found in upcoming) else {})}
    steps = message.get("steps")
    return {**message, **(marks(key(number, REPLY)) if message.get("role") == "ai" else {}),
            **({"steps": [{**step, **marks(key(number, at))} for at, step in enumerate(steps, 1)]} if isinstance(steps, list) else {})}


def reply_pruned(message, state):
    """Whether the running session holds the closing reply of the logged `message` pruned."""
    return isinstance(message.get("turn"), int) and key(message["turn"], REPLY) in state["applied"]


def _replaced(message, old, new):
    """The session message with the first `old` of its text -- a string, or the text blocks of a list content -- made `new`."""
    content = message.get("content")
    if isinstance(content, str):
        return {**message, "content": content.replace(old, new, 1)}
    if isinstance(content, list):
        return {**message, "content": [{**block, "text": block["text"].replace(old, new, 1)} if isinstance(block, dict) and isinstance(block.get("text"), str) else block
                                        for block in content]}
    return message


def _unsaid(message, text=None):
    """The session's answer with the AI `text` said in it taken out -- its whole reply where `text` is None: the `text` field of a structured
    answer, else the text itself. Nothing is written in its place: the stub goes with the harness's next message."""
    content = message.get("content")
    if not isinstance(content, str):
        return message
    try:
        answer = json.loads(content)
    except ValueError:
        answer = None
    if isinstance(answer, dict):
        if text is None or str(answer.get("text") or "").strip() == str(text).strip():
            return {**message, "content": json.dumps({**answer, "text": ""}, ensure_ascii=False)}
        return message
    return {**message, "content": "" if text is None else content.replace(text, "", 1)}


def rewrite(messages, turn, steps, verdicts, rounds=None, start=None, was=None):
    """The messages of a session the harness writes with the `verdicts` on `turn` cut out of it: the turn is the `rounds` exchanges -- a user
    message and the answer to it each -- from message `start` on, the session's last ones without it; the results of a pruned batch made its
    `form` in the prompt that carried them, a pruned AI text taken out of the answer that said it, the closing reply out of the last answer.
    `was` being the verdicts the session holds the turn under, a batch pruned then and no longer is made whole again. The messages of the
    other turns stay as they were sent; a session not holding the turn's rounds there is left whole; without `rounds` the turn is taken
    for the one that last ended, its rounds those of its calls."""
    rounds = rounds if rounds is not None else sum(1 for step in steps if step.get("kind") == "calls") + 1
    start, out = len(messages) - 2 * rounds if start is None else start, list(messages)
    end = start + 2 * rounds
    if rounds < 1 or start < 0 or end > len(out):
        return out
    was, held = was or {}, 0  # the round whose answer the next AI text was said in
    for number, step in enumerate(steps, 1):
        verdict, before = verdicts.get(key(turn, number)), was.get(key(turn, number))
        if step.get("kind") == "calls":
            prompt, held = start + 2 * (held + 1), held + 1
            if (verdict or before) and prompt < end and step.get("lines"):
                whole = "\n".join(step["lines"])
                out[prompt] = _replaced(out[prompt], "\n".join(form(before)) if before else whole, "\n".join(form(verdict)) if verdict else whole)
        elif step.get("kind") == "message" and verdict and not before and start + 2 * held + 1 < end:
            out[start + 2 * held + 1] = _unsaid(out[start + 2 * held + 1], step.get("text"))
    if key(turn, REPLY) in verdicts and key(turn, REPLY) not in was:
        out[end - 1] = _unsaid(out[end - 1])
    return out
