# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The backend API's `synthetic` component (SYNTHETIC-API, design/ui/ui_api.md): the chats -- their logs, setups, queues and turns --, the
wire log of every session and the model services, read as REST snapshots and followed and driven over the component's socket. Every query
and command is a translation onto the app's own operation (`chats_snapshot`, `chat_snapshot`, `services_state`, `wire_entries`, `wire_blob`,
`start_turn`, `stop_turn`, `release`, `update_chat`, `health.retry`); the component adds addressing, versioning and delivery alone.

REST, `GET /api/synthetic/…`, each stamped with the synthetic `version`:
    chats                      every session as `chats_snapshot` tells it: {chats, live[, legacy][, setup]}
    chat/<UID>/<n>             one session whole (`chat_snapshot`), the running turn's `steps` so far included
    services                   the model services' state and alert (`services_state`)
    wire/<UID>/<n>?after=<n>   {entries, last}: the session's wire log entries numbered past `after`, read at once -- `<UID>/legacy` too
    wire/blob/<sha256>         {blob, json} or {blob, text}: a payload blob by its digest, as JSON where it parses as JSON
    media/<sha256>             a message part's bytes by digest under its media type, from the media store -- served by the server itself, not as JSON

Subscriptions: `{}` gets the `chat` events of every session, `{"session": <address>}` the `chat`, `step` and `wire` events of that session;
either gets the `services` events. Every event but `services` carries the `session` address it is of.
    chat      {session, chat: {…the session as `chat_snapshot` tells it but its `log` and `steps`, live, messages[, log_from, log]}} on
              every change of the session -- `chat.session` being its connector session, as in the snapshot; `log`, the messages from index
              `log_from` on, only where the log changed, the page keeping `log[:log_from] + log` of `messages` messages; {session, gone: true}
              once no session stands at that address (erased, moved with its item's rename, dropped with its item)
    step      {session, turn, index, step}: the step at `index` of the running `turn`, appended or replaced
    wire      {session, entries}: entries the session's wire log appended, as the wire read gives them
    services  the model services' state as `services_state` tells it with the step of the first setup under way as `setup` (None when
              none runs): on a change of the alert or of that step, and once a `services-retry` ends
A subscription's snapshot event holds {chats, live, services} for `{}`, {chat: the session whole or null, wire: its last entry number} for a session.

Commands -- a session is named by `session`, its address, or by `uid`, the item whose live session it is:
    send            {session|uid, text[, media][, interrupt][, retry][, statement][, fresh][, name][, connector, model, effort, modes, recommendations]}
                    -> {session, turn} a turn started | {session, delivered: turn} written into the running round | {session, queued: n};
                    `name` begins an off-context session of that agent from the session -> {session, turn, from}; `media` names the
                    message's files by upload handle, [{handle, media_type, name}, …], each kept in the media store under the type told,
                    else the one its name's suffix tells
    stop            {turn[, send]} -> {ok[, unqueued: [text, …]]}: the queue withdrawn, or with `send` sent as the next turn
    release         {turn, answer} -> {ok}
    withdraw        {session|uid, index} -> {withdrawn: text}
    setup           {session|uid[, connector][, model][, effort][, modes][, recommendations][, new]} -> {session}
    cuts            {session|uid, index, cuts: [[from, to], …]} -> {session}
    remove          {session|uid, index} -> {session}
    reset           {session|uid} -> {session}
    erase           {session|uid} -> {erased, session: the item's new live session, null for a filed or off-context one}
    begin           {uid} -> {session}
    resume          {uid, session} -> {session}
    prune           {session|uid, turn, step, pruned} -> {session}: the step `step` -- or the reply, `reply` -- of the logged turn `turn` pruned
                    out of the session, or returned into it, from the chat's next message on
    services-retry  {} -> {} at once, the check's outcome a `services` event"""

import json
import mimetypes
import sys
import threading

from . import medialib, pruning
from .backend_api import ApiError

NAME = "synthetic"
SESSION = r"[A-Za-z0-9_\-]+/\d+"


def plug(hub):
    """Register the component on `hub`, its events published from the app's chats, wire log and services -> the `tracker` the app's chat
    changes go through."""
    app = hub.app
    track = tracker(app, hub)
    hub.register(NAME, routes={
        r"chats": lambda context, query: _unversioned(context.app.chats_snapshot()),
        rf"chat/({SESSION})": lambda context, query, address: _unversioned(context.app.chat_snapshot(address)),
        r"services": lambda context, query: context.app.services_state(),
        r"wire/blob/([0-9a-f]{64})": _blob,
        r"wire/([A-Za-z0-9_\-]+/(?:\d+|legacy))": _wire},
        commands={"send": _send, "stop": _stop, "release": _release, "withdraw": _withdraw, "setup": _setup, "cuts": _cuts, "remove": _remove,
                  "reset": lambda context, message: _updated(context, message, {"reset": True}), "erase": _erase, "begin": _begin,
                  "resume": _resume, "prune": _prune, "services-retry": lambda context, message: track.retry()},
        snapshot=track.snapshot, match=match)
    app.wire.appended = lambda address, entry: hub.publish(NAME, "wire", {"entries": [entry]}, session=address)
    return track


def match(args, kind, keys):
    """Whether a subscription of `args` gets the event: `services` every one, a session's events the subscription of that session, and the
    `chat` events of every session the subscription of none."""
    if kind == "services":
        return True
    if "session" in args:
        return keys.get("session") == args["session"]
    return kind == "chat"


def _unversioned(snapshot):
    """A snapshot of the app without the chats version of its own: the hub stamps the component's."""
    snapshot.pop("version", None)
    return snapshot


def _wire(context, query, address):
    try:
        after = int((query.get("after") or ["0"])[0])
    except ValueError:
        raise ApiError(400, "'after' must be a number") from None
    return context.app.wire_entries(address, after)


def _blob(context, query, digest):
    data, kind = context.app.wire_blob(digest)
    text = data.decode("utf-8", "replace")
    return {"blob": digest, **({"json": json.loads(text)} if kind.startswith("application/json") else {"text": text})}


def _named(message, key=None):
    """The session a command names: its `session` address, else the item `uid` whose live session it is -- `key` alone where given."""
    for name in (key,) if key else ("session", "uid"):
        if isinstance(message.get(name), str) and message[name]:
            return message[name]
    raise ApiError(400, f"name the session: '{key}'" if key else "name the session: 'session', its address, or 'uid', the item whose live session it is")


def _index(message):
    if type(message.get("index")) is not int:
        raise ApiError(400, "'index' must be a number")
    return message["index"]


def _turn(message):
    if not (isinstance(message.get("turn"), str) and message["turn"]):
        raise ApiError(400, "'turn' names the turn: <session>:<n>")
    return message["turn"]


def _setup_keys():
    from . import assassin_ui  # the app's own module, loaded before any app plugs the component in
    return assassin_ui.SETUP_KEYS


def _media(context, message):
    """The references of the parts the `send` command names by upload handle -- `media: [{handle, media_type, name}, …]` --, each taken from
    the uploads and kept in the media store under the media type told, else the one its name's suffix tells."""
    named = message.get("media") or []
    if not isinstance(named, list) or not all(isinstance(entry, dict) and isinstance(entry.get("handle"), str) for entry in named):
        raise ApiError(400, "'media' names the message's files by upload handle: [{handle, media_type, name}, …]")
    refs = []
    for entry in named:
        name = entry["name"] if isinstance(entry.get("name"), str) and entry["name"].strip() else None
        told = entry.get("media_type") if isinstance(entry.get("media_type"), str) and entry["media_type"].strip() else None
        data = context.app.hub.take_upload(entry["handle"])
        try:
            refs.append(context.app.media.put(data, told or mimetypes.guess_type(name or "")[0], name))
        except medialib.media_error as err:
            raise ApiError(400, f"{name or 'a file'}: {err}") from None
    return refs


def _send(context, message):
    """`send`: `start_turn` with the message and the parts it names by upload handle -- queued while a turn runs, `interrupt` stopping it --
    answered with where it went."""
    if not isinstance(message.get("text"), str):
        raise ApiError(400, "'text' is the message")
    _named(message)
    data = {key: message[key] for key in ("session", "uid", "text", "interrupt", "retry", "statement", "fresh", "name", *_setup_keys()) if key in message}
    media = _media(context, message)
    started = context.app.start_turn({**data, **({"media": media} if media else {}), "queue": True})
    chat = started.get("chat") or {}
    return {"session": started.get("session") or chat.get("address"),
            **{key: started[key] for key in ("turn", "delivered", "queued", "withdrawn", "from") if key in started}}


def _stop(context, message):
    return context.app.stop_turn(_turn(message), withdraw=not message.get("send"))


def _release(context, message):
    if message.get("answer") is None:
        raise ApiError(400, "'answer' is missing: the answer to what the held turn asks")
    return context.app.release(_turn(message), message["answer"])


def _updated(context, message, data, name=None):
    """`update_chat` of the session the message names with `data` -> {session}: the session's new state goes out as its `chat` event."""
    return {"session": context.app.update_chat(name or _named(message), data).get("address")}


def _withdraw(context, message):
    app, name, index = context.app, _named(message), _index(message)
    with app._chat_lock:  # the text read and the message withdrawn at once
        chat = app._session(name) if "/" in name else app.live.get(name)
        text = chat.queue[index]["text"] if chat is not None and 0 <= index < len(chat.queue) else None
        app.update_chat(name, {"unqueue": index})
    return {"withdrawn": text}


def _setup(context, message):
    return _updated(context, message, {key: message[key] for key in (*_setup_keys(), "new") if key in message})


def _cuts(context, message):
    return _updated(context, message, {"message": {"index": _index(message), "cuts": message.get("cuts")}})


def _remove(context, message):
    return _updated(context, message, {"message": {"index": _index(message), "remove": True}})


def _erase(context, message):
    app, name = context.app, _named(message)
    with app._chat_lock:  # the address read and the session erased at once
        erased = name if "/" in name else app._address(app._chat(name))
        done = app.update_chat(name, {"erase": True})
    return {"erased": done.get("erased", erased), "session": None if "erased" in done else done.get("address")}


def _begin(context, message):
    return _updated(context, message, {"begin": True}, _named(message, "uid"))


def _resume(context, message):
    return _updated(context, message, {"resume": _named(message, "session")}, _named(message, "uid"))


def _prune(context, message):
    return _updated(context, message, {"prune": {key: message[key] for key in ("turn", "step", "pruned") if key in message}})


def _prints(log):
    """What tells a change of each message of a log apart: the message itself, its fields, its cuts and its steps."""
    return [(m, len(m), str(m.get("cuts")), len(m.get("steps") or ())) for m in log]


def _marks(state):
    """The pruning marks the page's view of a log carries: the keys pruned in the running session and in the next."""
    return frozenset(state["applied"]), frozenset(pruning.pruned_next(state))


def _changed_from(chat, old, prints, marks):
    """The index of the first message of the session's log whose view changed since `old` (prints, marks) was published; None for none."""
    old_prints, old_marks = old
    start = next((at for at, (new, was) in enumerate(zip(prints, old_prints)) if new[0] is not was[0] or new[1:] != was[1:]), None)
    if start is None and len(prints) != len(old_prints):
        start = min(len(prints), len(old_prints))
    if marks != old_marks:
        turns = {key.partition(":")[0] for key in (marks[0] ^ old_marks[0]) | (marks[1] ^ old_marks[1])}
        marked = next((at for at, m in enumerate(chat.log) if str(m.get("turn")) in turns), None)
        if marked is not None:
            start = marked if start is None else min(start, marked)
    return start


class tracker:
    """What the component last published of the chats -- every session by its address with its state and the prints of its log, the steps of
    every running turn, the services' alert --, compared with the chats at every change of theirs (`changed`, the app's chats lock held)."""

    def __init__(self, app, hub):
        self.app, self.hub = app, hub
        self.sessions, self.steps, self.alert, self.setup, self.told = {}, {}, None, None, 0
        with app._chat_lock:
            self._compare(publish=False)

    def changed(self):
        """Publish what changed of the chats since the last call: a `chat` event per session changed or gone, a `step` event per step of a
        running turn appended or replaced, a `services` event on a change of the alert; a failure is told and never raised into the change."""
        try:
            self._compare()
        except Exception as err:
            print(f"assassin: synthetic events not published: {type(err).__name__}: {err}", file=sys.stderr, flush=True)

    def _publish(self, kind, payload, **keys):
        self.hub.publish(NAME, kind, payload, **keys)

    def _compare(self, publish=True):
        app, seen, steps = self.app, {}, {}
        for chat in app._sessions():
            address = app._address(chat)
            whole = chat.snapshot(address)
            log = whole.pop("log")
            whole.pop("steps", None)
            state = {**whole, **app.chat_state(chat), "live": chat.uid is not None and app.live.get(chat.uid) is chat, "messages": len(log)}
            prints, marks = _prints(chat.log), _marks(chat.prune)
            seen[address] = (chat, state, prints, marks)
            old = self.sessions.get(address)
            start = 0 if old is None or old[0] is not chat else _changed_from(chat, old[2:], prints, marks)
            if publish and (start is not None or state != old[1]):
                self._publish("chat", {"chat": {**state, **({"log_from": start, "log": log[start:]} if start is not None else {})}}, session=address)
            if chat.running:
                turn, held = chat.turn, list(chat.turn.steps)
                published = self.steps.get(turn.id, [])
                for index, step in enumerate(held):
                    if publish and (index >= len(published) or published[index] is not step):
                        self._publish("step", {"turn": turn.id, "index": index, "step": step}, session=address)
                steps[turn.id] = held
        for address in self.sessions.keys() - seen.keys():
            if publish:
                self._publish("chat", {"gone": True}, session=address)
        self.sessions, self.steps = seen, steps
        if app.services_asked != self.alert or app.setup_step != self.setup:
            self.alert, self.setup = app.services_asked, app.setup_step
            if publish:
                self._services()

    def _services(self):
        self.told += 1
        self._publish("services", {**self.app.services_state(), "setup": self.app.setup_step})

    def retry(self):
        """`services-retry`: check the failed model services again on a thread of its own -> {} at once; the outcome goes out as a `services`
        event -- the one its change of the alert published, else one of its own."""
        told = self.told

        def check():
            try:
                self.app.health.retry()
            except Exception as err:
                print(f"assassin: model services retry: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            with self.app._chat_lock:
                self._compare()
                if self.told == told:
                    self._services()
        threading.Thread(target=check, daemon=True, name="services retry").start()
        return {}

    def snapshot(self, context, args):
        """The whole state a subscription of `args` holds: every session with the services, or the one session whole with its wire log's last number."""
        app = self.app
        if "session" not in args:
            chats = app.chats_snapshot()
            return {"chats": chats["chats"], "live": chats["live"], "services": app.services_state()}
        address = str(args["session"])
        try:
            chat = _unversioned(app.chat_snapshot(address))
        except ApiError:
            chat = None
        try:
            last = app.wire.last(address)
        except ValueError:
            last = 0
        return {"chat": chat, "wire": last}
