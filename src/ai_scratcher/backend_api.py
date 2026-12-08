# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The backend API's transport (ASSASSIN-BACKEND-API, design/ui/ui_api.md): the hub the server's components plug into -- their REST
snapshots under `/api/<component>/…`, their socket at `/api/<component>/ws` with its commands, its versioned events and the
subscriptions narrowing them -- and the upload store. It adds addressing, versioning and delivery only: what a route, a command or a
snapshot does is the component's own. `client` is the page's end of a component socket, for the tools that reach a running server
(`assassin-status`) and for the tests.

A component plugs in once, as the server starts, with `hub.register`:

    def plug(hub):
        hub.register("runtime",
                     routes={r"jobs": lambda ctx, query: {"jobs": ctx.app.jobs.listing()}},       # GET /api/runtime/jobs
                     commands={"cancel": lambda ctx, message: ctx.app.cancel_job(message["job"])},
                     snapshot=lambda ctx, args: {"lines": ctx.app.jobs.get(args["job"]).lines},
                     match=lambda args, kind, keys: args.get("job") == keys.get("job"))
        ...
    hub.publish("runtime", "output", {"lines": lines, "offset": offset}, job=job.id)   # whenever the state changes

A route, a command and a snapshot raise `ApiError(status, message, **extra)` to refuse; anything else raised answers status 500.
Commands run on the socket's reader thread in arrival order: one that waits on something long starts it and returns, its outcome
going out as events. `match` runs under the hub's lock and must only compare."""

import base64
import collections
import hmac
import itertools
import json
import os
import re
import secrets
import socket as sockets
import struct
import threading
import time
from typing import Any, NamedTuple

from . import websurf

# A component name, the second segment of its routes; `upload` is the upload route's own.
COMPONENT_RE = re.compile(r"[a-z][a-z_]*")
UPLOAD_PATH = "/api/upload"
# The events a component keeps for subscriptions renewed from an older version; one older than the oldest kept gets a snapshot.
EVENTS_KEPT = 1000
# The replies and events a socket holds unsent; an event beyond them drops its subscription's pending ones for one snapshot event.
SEND_QUEUE = 256
# The sockets a component holds at once; one more is closed with TRY_AGAIN.
MAX_SOCKETS = 64
# Seconds between a socket's pong and its next ping, and the seconds a ping waits for its pong before the socket is closed as abandoned.
PING_INTERVAL = 20.0
PING_TIMEOUT = 20.0
# The largest message a component socket takes: larger content goes up by upload.
MESSAGE_LIMIT = 1 << 20
# The largest upload, and the seconds an upload is kept under its handle unless a command takes it first.
UPLOAD_LIMIT = 64 << 20
UPLOAD_TTL = 600.0
GOING_AWAY, TRY_AGAIN = 1001, 1013
# The message keys a subscription's arguments never include.
ENVELOPE = ("op", "id", "since")


class ApiError(Exception):
    """A refusal with its HTTP-style status; the `extra` fields go out beside the error, over REST and over a socket alike."""

    def __init__(self, status, message, **extra):
        super().__init__(message)
        self.status = status
        self.extra = extra


class context(NamedTuple):
    """What a route, a command and a snapshot of a component are handed: the server app, the hub, the component's name and the
    socket the command came over (None over REST)."""
    app: Any
    hub: Any
    component: str
    socket: Any


def matches(args, kind, keys):
    """Whether an event of `kind` published with `keys` is one a subscription of `args` asks: every argument equal to the key of its name."""
    return all(keys.get(name) == value for name, value in args.items())


def _event(kind, version, *fields):
    """The event message of `kind` at `version`, carrying `fields` -- dicts merged in order -- under its own two names."""
    merged = {name: value for part in fields for name, value in part.items() if name not in ("event", "version")}
    return {"event": kind, "version": version, **merged}


def _failure(rid, err):
    """The reply of command `rid` refused by `err`: an ApiError's status, message and extra fields, anything else a 500."""
    if isinstance(err, ApiError):
        return {**err.extra, "re": rid, "ok": False, "error": str(err), "status": err.status}
    return {"re": rid, "ok": False, "error": f"{type(err).__name__}: {err}", "status": 500}


class _component:
    """A registered component: its routes, commands, snapshot and filter, its version, its kept events and its open sockets."""

    def __init__(self, name, routes, commands, snapshot, match):
        self.name = name
        self.routes = [(re.compile(pattern), route) for pattern, route in (routes or {}).items()]
        self.commands = dict(commands or {})
        self.snapshot = snapshot
        self.match = match or matches
        self.version = 0
        self.log = collections.deque(maxlen=EVENTS_KEPT)
        self.sockets = set()

    def kept(self, since):
        """Whether every event after version `since` is still kept."""
        return since == self.version or (since < self.version and bool(self.log) and self.log[0][0] <= since + 1)


class _subscription:
    def __init__(self, args):
        self.args = args
        self.key = json.dumps(args, sort_keys=True)
        # The version of the last snapshot sent: its events up to it are covered and not sent.
        self.floor = -1


class hub:
    """The components of the backend API by name, their versions, events and sockets, and the uploads kept under their handles.
    Serves `app.token` and `app.boot` to the sockets' hello and hands `app` to every route, command and snapshot."""

    def __init__(self, app):
        self.app = app
        self.lock = threading.Lock()
        self.components = {}
        self.uploads = {}

    def register(self, name, routes=None, commands=None, snapshot=None, match=None):
        """Plug component `name` in. `routes` maps a regex fullmatching the path after `/api/<name>/` to `route(context, query, *groups)`
        -> dict, `query` as parse_qs gives it; `commands` maps an op to `command(context, message)` -> the JSON result; `snapshot(context,
        args)` -> dict is the whole state a subscription of `args` needs, sent when its version is no longer kept or its reader fell behind;
        `match(args, kind, keys)` -> whether a subscription of `args` gets an event of `kind` published with `keys`, `matches` by default."""
        if not COMPONENT_RE.fullmatch(name) or name == "upload":
            raise ValueError(f"not a component name: {name!r}")
        with self.lock:
            if name in self.components:
                raise ValueError(f"component {name} is registered already")
            self.components[name] = _component(name, routes, commands, snapshot, match)

    def version(self, name):
        """The current version of component `name`: the version of its last event, 0 before any."""
        with self.lock:
            return self.components[name].version

    def publish(self, name, kind, payload=None, **keys):
        """Publish an event of component `name` -> its version: `{"event": kind, "version": n, **keys, **payload}` kept among the last
        EVENTS_KEPT and queued on every socket holding a subscription `match` lets it through, once per socket. The payload is the new
        state, never a bare change notice; `keys` are what subscriptions narrow by (a session, a job)."""
        component = self.components[name]
        with self.lock:
            component.version += 1
            event = _event(kind, component.version, keys, payload or {})
            component.log.append((component.version, kind, keys, event))
            for socket in component.sockets:
                socket.offer(kind, keys, component.version, event)
            return component.version

    def get(self, name, path, query):
        """The REST snapshot of component `name` at `path` (after `/api/<name>/`), stamped with the version current before it was read."""
        component = self.components[name]
        for pattern, route in component.routes:
            if (match := pattern.fullmatch(path)):
                version = self.version(name)
                return {**(route(context(self.app, self, name, None), query, *match.groups()) or {}), "version": version}
        raise ApiError(404, f"no route for GET /api/{name}/{path}")

    def serve(self, name, link):
        """Serve the upgraded connection `link` (a websurf.peer) of component `name` on the calling thread until it closes; one beyond
        MAX_SOCKETS is closed at once with TRY_AGAIN."""
        component = self.components[name]
        socket = _socket(self, component, link)
        with self.lock:
            full = len(component.sockets) >= MAX_SOCKETS
            if not full:
                component.sockets.add(socket)
        if full:
            link.close(TRY_AGAIN, f"the server holds {MAX_SOCKETS} {name} sockets already: try again later")
            return
        try:
            socket.run()
        finally:
            with self.lock:
                component.sockets.discard(socket)

    def upload(self, data):
        """Keep `data` for UPLOAD_TTL seconds -> the handle a command names to take it."""
        now, handle = time.monotonic(), secrets.token_urlsafe(18)
        with self.lock:
            self._expire(now)
            self.uploads[handle] = (now + UPLOAD_TTL, bytes(data))
        return handle

    def take_upload(self, handle):
        """The content kept under `handle`, given once: a handle taken, expired or unknown is an ApiError 404."""
        with self.lock:
            self._expire(time.monotonic())
            kept = self.uploads.pop(handle, None) if isinstance(handle, str) else None
        if kept is None:
            raise ApiError(404, "no upload under this handle: it was taken, it expired or it never was")
        return kept[1]

    def _expire(self, now):
        for handle in [handle for handle, (until, _) in self.uploads.items() if until <= now]:
            del self.uploads[handle]


class _socket:
    """One component socket: the hello, the commands read and answered on the serving thread, the subscriptions, and the bounded send
    queue drained by a writer thread of its own, which also pings."""

    def __init__(self, hub, component, link):
        self.hub, self.component, self.link = hub, component, link
        self.context = context(hub.app, hub, component.name, self)
        self.cond = threading.Condition()
        self.queue = collections.deque()
        self.subscriptions = {}
        self.closed = False
        self.pinged, self.ping_at = None, time.monotonic() + PING_INTERVAL

    def run(self):
        # A reader or a writer blocked past a ping's whole cycle is on an abandoned socket: the socket timeout ends it.
        self.link.sock.settimeout(PING_INTERVAL + 2 * PING_TIMEOUT)
        threading.Thread(target=self._write, daemon=True, name=f"{self.component.name} socket writer").start()
        try:
            if self._greet():
                while (message := self._message()) is not None:
                    self._command(message)
        except websurf.protocol_error as err:
            self.link.close(err.code, str(err))
        finally:
            with self.cond:
                self.closed = True
                self.cond.notify_all()
            self.link.close(GOING_AWAY)

    def _message(self):
        """The next message as a dict ({} when it is no JSON object), control frames handled on the way; None once the socket ends."""
        while (frame := self.link.receive()) is not None:
            opcode, payload = frame
            if opcode == websurf.CLOSE:
                self.link.close(int.from_bytes(payload[:2], "big") if len(payload) >= 2 else websurf.NORMAL)
                return None
            if opcode == websurf.PING:
                self.link.send(websurf.PONG, payload)
            elif opcode == websurf.PONG:
                with self.cond:
                    self.pinged, self.ping_at = None, time.monotonic() + PING_INTERVAL
                    self.cond.notify_all()
            else:
                try:
                    message = json.loads(payload) if opcode == websurf.TEXT else None
                except ValueError:
                    message = None
                return message if isinstance(message, dict) else {}
        return None

    def _greet(self):
        """Whether the first message is a hello carrying the session token, answered with the server's boot id; the socket closed if not."""
        hello = self._message()
        if hello is None:
            return False
        if hello.get("op") != "hello" or not hmac.compare_digest(str(hello.get("token") or "").encode(), self.hub.app.token.encode()):
            self.link.close(websurf.POLICY, "a hello with the session token is expected first")
            return False
        self._reply({"re": hello.get("id"), "ok": True, "result": {"boot": self.hub.app.boot, "version": self.hub.version(self.component.name)}})
        return True

    def _command(self, message):
        """Answer `message` once, under its id: the subscription ops are the hub's, every other op the component's."""
        rid, op = message.get("id"), message.get("op")
        try:
            if not isinstance(op, str) or not op:
                raise ApiError(400, "a message is a JSON object naming its op")
            if rid is None:
                raise ApiError(400, "a command carries an id")
            if op == "hello":
                raise ApiError(400, "the socket is greeted already")
            if op == "subscribe":
                return self._subscribe(rid, message)
            if op == "unsubscribe":
                result = self._unsubscribe(message)
            elif (command := self.component.commands.get(op)) is None:
                raise ApiError(404, f"no command '{op}' on the {self.component.name} socket")
            else:
                result = command(self.context, message)
            reply = {"re": rid, "ok": True, "result": result}
        except Exception as err:
            reply = _failure(rid, err)
        self._reply(reply)

    def _subscribe(self, rid, message):
        """Subscribe the arguments of `message` past its `since`: answered with the current version, then the kept events after `since`,
        or one snapshot event when they are no longer kept, then every new one. Subscribing the same arguments again renews it."""
        since = message.get("since")
        if since is not None and (type(since) is not int or since < 0):
            raise ApiError(400, "'since' is the version of the snapshot held, a whole number")
        subscription = _subscription({name: value for name, value in message.items() if name not in ENVELOPE})
        component = self.component
        with self.hub.lock, self.cond:
            if (old := self.subscriptions.get(subscription.key)) is not None:
                self._drop(old)
            self.subscriptions[subscription.key] = subscription
            self.queue.append(("reply", None, {"re": rid, "ok": True, "result": {"version": component.version}}))
            if since is not None and component.kept(since):
                for version, kind, keys, event in component.log:
                    if version > since and component.match(subscription.args, kind, keys):
                        self._offer(subscription, version, event)
            else:
                self.queue.append(("snapshot", subscription, None))
            self.cond.notify_all()

    def _unsubscribe(self, message):
        key = _subscription({name: value for name, value in message.items() if name not in ENVELOPE}).key
        with self.cond:
            if (subscription := self.subscriptions.pop(key, None)) is None:
                raise ApiError(404, "no such subscription on this socket")
            self._drop(subscription)
        return {}

    def offer(self, kind, keys, version, event):
        """Queue a published event for the first subscription it matches (the hub's lock held)."""
        with self.cond:
            for subscription in self.subscriptions.values():
                if self.component.match(subscription.args, kind, keys):
                    self._offer(subscription, version, event)
                    self.cond.notify_all()
                    return

    def _offer(self, subscription, version, event):
        """Queue the event, or -- the queue full -- drop the subscription's pending events for one snapshot event of it (cond held)."""
        if len(self.queue) < SEND_QUEUE:
            self.queue.append(("event", subscription, (version, event)))
            return
        self._drop(subscription, snapshot=True)
        if not any(kind == "snapshot" and owner is subscription for kind, owner, _ in self.queue):
            self.queue.append(("snapshot", subscription, None))

    def _drop(self, subscription, snapshot=False):
        """Remove the subscription's pending events -- its pending snapshot too unless `snapshot` -- from the queue (cond held)."""
        kinds = ("event",) if snapshot else ("event", "snapshot")
        self.queue = collections.deque(item for item in self.queue if not (item[1] is subscription and item[0] in kinds))

    def _reply(self, message):
        with self.cond:
            self.queue.append(("reply", None, message))
            self.cond.notify_all()

    def _write(self):
        """Send the queue in order and ping, until the socket ends; a ping left unanswered PING_TIMEOUT seconds closes it."""
        while True:
            with self.cond:
                while True:
                    if self.closed:
                        return
                    now = time.monotonic()
                    if self.pinged is not None and now - self.pinged >= PING_TIMEOUT:
                        item = "timeout"
                        break
                    if self.pinged is None and now >= self.ping_at:
                        self.pinged, item = now, "ping"
                        break
                    if self.queue:
                        item = self.queue.popleft()
                        break
                    self.cond.wait((self.pinged + PING_TIMEOUT if self.pinged is not None else self.ping_at) - now)
            if item == "timeout":
                self.link.close(GOING_AWAY, "ping unanswered")
                return
            if not (self.link.send(websurf.PING, b"assassin") if item == "ping" else self._send(*item)):
                self.link.close(GOING_AWAY)
                return

    def _send(self, kind, subscription, data):
        """Write one queued item -> whether the socket took it; an event of a subscription ended or covered by its snapshot is skipped."""
        if kind == "reply":
            return self.link.send_json(data)
        with self.cond:
            if self.subscriptions.get(subscription.key) is not subscription:
                return True
        if kind == "event":
            version, event = data
            return version <= subscription.floor or self.link.send_json(event)
        version = self.hub.version(self.component.name)
        try:
            state = self.component.snapshot(self.context, dict(subscription.args)) if self.component.snapshot else {}
        except Exception as err:
            state = {"error": _failure(None, err)["error"]}
        subscription.floor = version
        return self.link.send_json(_event("snapshot", version, subscription.args, state or {}))


class client:
    """The page's end of a component socket, for the tools that reach a running server and for the tests: the upgrade on the loopback
    `port`, masked frames, the hello with `token`, commands awaited by their id and events kept in arrival order. `status` is the upgrade's
    HTTP status (101 once upgraded, else `body` holds the refusal), `close_code` the code of the close frame the server sent, `events` the
    events heard and not taken yet. Pings are answered unless `pong` is False; `host` and `origin` default to the server's own, `rcvbuf`
    shrinks the receive buffer."""

    def __init__(self, port, component, token=None, host=None, origin=None, pong=True, rcvbuf=None, timeout=5):
        self.sock = sockets.socket(sockets.AF_INET, sockets.SOCK_STREAM)
        if rcvbuf:
            self.sock.setsockopt(sockets.SOL_SOCKET, sockets.SO_RCVBUF, rcvbuf)
        self.sock.settimeout(timeout)
        self.sock.connect(("127.0.0.1", port))
        self.token, self.pong, self.timeout, self.buffer = token, pong, timeout, bytearray()
        self.close_code, self.events, self.ids = None, collections.deque(), itertools.count(1)
        key = base64.b64encode(os.urandom(16)).decode()
        lines = [f"GET /api/{component}/ws HTTP/1.1", f"Host: {host or f'127.0.0.1:{port}'}", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13", f"Origin: {origin or f'http://127.0.0.1:{port}'}"]
        self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
        head = self._read_until(b"\r\n\r\n").decode().split("\r\n")
        self.status = int(head[0].split()[1])
        self.headers = {name.strip().lower(): value.strip() for name, _, value in (line.partition(":") for line in head[1:] if line)}
        self.body = b""
        if self.status != 101:
            self.body = bytes(self._read(int(self.headers.get("content-length") or 0)))
        elif self.headers.get("sec-websocket-accept") != websurf.accept_key(key):
            raise ConnectionError("the server's upgrade answer does not match the key sent")

    def _fill(self, deadline):
        self.sock.settimeout(max(0.001, deadline - time.monotonic()) if deadline else None)
        try:
            data = self.sock.recv(1 << 16)
        except sockets.timeout:
            raise TimeoutError("no frame from the server in time") from None
        if not data:
            raise EOFError
        self.buffer += data

    def _read(self, count, deadline=None):
        while len(self.buffer) < count:
            self._fill(deadline)
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def _read_until(self, mark):
        while mark not in self.buffer:
            self._fill(time.monotonic() + self.timeout)
        data, _, rest = bytes(self.buffer).partition(mark)
        self.buffer = bytearray(rest)
        return data

    def send(self, payload, opcode=websurf.TEXT):
        """Send one masked frame: a dict as JSON text, bytes as they are."""
        data = json.dumps(payload).encode() if isinstance(payload, dict) else payload
        mask, length = os.urandom(4), len(data)
        size = (bytes([0x80 | length]) if length < 126 else bytes([0x80 | 126]) + struct.pack("!H", length) if length < 1 << 16
                else bytes([0x80 | 127]) + struct.pack("!Q", length))
        self.sock.sendall(bytes([0x80 | opcode]) + size + mask + bytes(byte ^ mask[i % 4] for i, byte in enumerate(data)))

    def frame(self, timeout=None):
        """(opcode, payload) of the server's next frame, raw; TimeoutError when none comes within `timeout`, None once the stream ends."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        try:
            head = self._peek(2, deadline)
            if head[1] & 0x80:
                raise ValueError("a server frame is never masked")
            length, skip = head[1] & 0x7F, 2
            if length == 126:
                length, skip = struct.unpack("!H", bytes(self._peek(4, deadline)[2:4]))[0], 4
            elif length == 127:
                length, skip = struct.unpack("!Q", bytes(self._peek(10, deadline)[2:10]))[0], 10
            data = self._read(skip + length, deadline)
        except (EOFError, ConnectionError):
            return None
        return data[0] & 0x0F, bytes(data[skip:])

    def _peek(self, count, deadline):
        while len(self.buffer) < count:
            self._fill(deadline)
        return self.buffer[:count]

    def message(self, timeout=None):
        """The next JSON message, pings answered on the way; None once the server closed, `close_code` then telling why."""
        while (frame := self.frame(timeout)) is not None:
            opcode, payload = frame
            if opcode == websurf.PING and self.pong:
                self.send(payload, websurf.PONG)
            elif opcode == websurf.CLOSE:
                self.close_code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                return None
            elif opcode == websurf.TEXT:
                return json.loads(payload)
        return None

    def hello(self, token=None):
        """Greet with the session token given (or `token`) -> the hello's reply, None when the server closed the socket instead."""
        self.send({"op": "hello", "id": 0, "token": self.token if token is None else token})
        return self.message()

    def command(self, op, timeout=None, **args):
        """Send command `op` with `args` under a fresh id -> its reply, the events arriving before it kept in `events`."""
        rid = next(self.ids)
        self.send({"op": op, "id": rid, **args})
        while (message := self.message(timeout)) is not None:
            if message.get("re") == rid:
                return message
            self.events.append(message)
        raise EOFError(f"the socket closed ({self.close_code}) before {op} was answered")

    def next_event(self, timeout=None):
        """The next event, a kept one first; TimeoutError when none comes within `timeout`, EOFError once the socket closed."""
        if self.events:
            return self.events.popleft()
        message = self.message(timeout)
        if message is None:
            raise EOFError(f"the socket closed ({self.close_code})")
        if "event" not in message:
            raise ConnectionError(f"an answer to no command pending: {message}")
        return message

    def closed(self, timeout=None):
        """The close code once the server closes the socket, every message before it dropped."""
        while self.message(timeout) is not None:
            pass
        return self.close_code

    def close(self):
        try:
            self.sock.shutdown(sockets.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()

    def __del__(self):
        try:
            self.sock.close()
        except (AttributeError, OSError):
            pass
