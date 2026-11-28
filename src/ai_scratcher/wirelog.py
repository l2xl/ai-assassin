# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The wire log (SYNTHETIC-WIRE): the append-only record of every API-level exchange of an item's chat, one JSON line per entry in
`assassin_wire/<UID>.jsonl`, payloads past a size limit kept once by digest in `assassin_wire/blobs/`, credentials redacted, and a
recording that never changes the exchange it records (`design/synthetic/wire_log.md`)."""

import hashlib
import json
import os
import re
import sys
import threading
import time
from pathlib import Path
from typing import NamedTuple

WIRE_DIR = "assassin_wire"
BLOBS = "blobs"
# The ignore file the store keeps in its folder, so git ignores the folder in every project without the project's own ignore files.
IGNORE = ".gitignore"
# Bytes past which a payload is kept as a blob, referenced by its digest.
BLOB_LIMIT = 4096
KINDS = ("message", "decision", "dispatch", "request", "chunk", "response", "answer", "failure", "reply")
# The kinds that answer an earlier entry, naming it in `answers`.
ANSWERING = ("chunk", "response", "failure")
REDACTED = "redacted"
# Header and JSON keys whose value is a credential, compared lower-cased with `-` read as `_`.
CREDENTIAL_KEYS = {"authorization", "proxy_authorization", "api_key", "apikey", "x_api_key", "token", "access_token", "auth_token",
                   "refresh_token", "bearer", "secret", "client_secret", "password"}
BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+")
# A known key shorter than this is redacted only where it stands as a whole value, never inside a text.
SECRET_MIN = 8
UID_RE = re.compile(r"[A-Za-z0-9_-]+")
DIGEST_RE = re.compile(r"[0-9a-f]{64}")


def named(value):
    """The value a binding field stands for: what a callable one gives at this moment, else the value itself."""
    return value() if callable(value) else value


def credential_key(name):
    return isinstance(name, str) and name.strip().lower().replace("-", "_") in CREDENTIAL_KEYS


def redact_text(text, secrets=()):
    """The text with every bearer or basic credential and every known key of `secrets` in it standing as `redacted`."""
    if text in secrets:
        return REDACTED
    for secret in secrets:
        if len(secret) >= SECRET_MIN:
            text = text.replace(secret, REDACTED)
    return BEARER_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", text)


def redact(value, secrets=()):
    """A copy of `value` with credentials out: the value of every credential key -- a mapping's, or a `[name, value]` header pair's -- as
    `redacted`, and every text redacted by `redact_text`; anything else unchanged."""
    secrets = tuple(secret for secret in secrets if isinstance(secret, str) and secret)
    if isinstance(value, dict):
        return {key: REDACTED if credential_key(key) and value[key] not in (None, "") else redact(value[key], secrets) for key in value}
    if isinstance(value, (list, tuple)):
        if len(value) == 2 and credential_key(value[0]) and isinstance(value[1], str):
            return [value[0], REDACTED]
        return [redact(item, secrets) for item in value]
    if isinstance(value, str):
        return redact_text(value, secrets)
    return value


def encoded(payload):
    """(bytes, type) of a payload as a blob holds it: a text as `text`, a list of texts as `lines` -- one per line --, anything else as `json`."""
    if isinstance(payload, str):
        return payload.encode("utf-8", "surrogateescape"), "text"
    if isinstance(payload, (list, tuple)) and payload and all(isinstance(line, str) for line in payload):
        return "\n".join(payload).encode("utf-8", "surrogateescape"), "lines"
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8", "surrogateescape"), "json"


def decoded(data, kind):
    """The payload a blob of `kind` holds, as `encoded` took it in."""
    text = data.decode("utf-8", "surrogateescape")
    return text if kind == "text" else text.split("\n") if kind == "lines" else json.loads(text)


def is_blob(payload):
    return isinstance(payload, dict) and set(payload) == {"blob", "size", "type"} and isinstance(payload["blob"], str)


def report_once(told):
    """The reporter of recording failures: one line on the server's error output per (chat, cause) until a write of the chat succeeds again."""
    def report(uid, err):
        cause = (uid, type(err).__name__)
        if cause not in told:
            told.add(cause)
            print(f"assassin: wire log of {uid} not written: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
    return report


class store:
    """The wire log of the project `root`: one append-only file of entries per chat and the blobs they share. `secrets()` gives the keys
    to redact beside the credential keys; `report(uid, error)` hears a recording that failed, the error never raised."""

    def __init__(self, root, limit=BLOB_LIMIT, secrets=None, report=None):
        self.folder = Path(root) / WIRE_DIR
        self.limit = limit
        self.secrets = secrets or (lambda: ())
        self.told = set()
        self.report = report or report_once(self.told)
        self.numbers, self.locks, self.lock = {}, {}, threading.Lock()
        self.pending = {}  # digest -> the appends in flight whose entry names that blob: a sweep spares them
        self.changed = threading.Condition()

    def path(self, uid):
        if not (isinstance(uid, str) and UID_RE.fullmatch(uid)):
            raise ValueError(f"no chat UID: {uid!r}")
        return self.folder / f"{uid}.jsonl"

    def blob_path(self, digest):
        if not (isinstance(digest, str) and DIGEST_RE.fullmatch(digest)):
            raise ValueError(f"no blob digest: {digest!r}")
        return self.folder / BLOBS / digest

    def made(self, folder):
        """The `folder` of the store, created with the store's ignore file in its top folder where it is missing."""
        folder.mkdir(parents=True, exist_ok=True)
        if not (self.folder / IGNORE).exists():
            (self.folder / IGNORE).write_text("*\n", encoding="utf-8")
        return folder

    def chat_lock(self, uid):
        with self.lock:
            return self.locks.setdefault(uid, threading.Lock())

    def append(self, uid, turn, kind, origin, target, payload=None, answers=None, stage=None, at=None):
        """Record one entry of the chat `uid` -> its number; None where it could not be written, the failure reported and never raised. A
        callable `uid` or `turn` is read as the entry is written, under the chat's lock: a chat renamed meanwhile is written under its new
        UID, and one the callable `uid` names as None -- dropped -- not at all."""
        chat = uid
        try:
            if kind not in KINDS:
                raise ValueError(f"no entry kind {kind!r}")
            secrets = tuple(self.secrets() or ())
            payload = self.kept(redact(payload, secrets))
        except Exception as err:
            try:
                self.report(chat if isinstance(chat, str) else repr(chat), err)
            except Exception:
                pass
            return None
        try:
            while True:
                chat = named(uid)
                if chat is None:
                    return None
                path = self.path(chat)
                with self.chat_lock(chat):
                    if named(uid) != chat:
                        continue  # renamed or dropped while the lock was awaited
                    number = self.write(chat, path, named(turn), kind, origin, target, payload, answers, stage, at, secrets)
                break
            self.told.difference_update({cause for cause in self.told if cause[0] == chat})
        except Exception as err:
            try:
                self.report(chat if isinstance(chat, str) else repr(chat), err)
            except Exception:
                pass
            return None
        finally:
            self.settled(payload)
        with self.changed:
            self.changed.notify_all()
        return number

    def write(self, uid, path, turn, kind, origin, target, payload, answers, stage, at, secrets):
        """Append the entry as one whole line, the chat's lock held -> its number."""
        number = self.next_number(uid, path)
        entry = {"n": number, "at": round(time.time() if at is None else at, 3), "turn": turn, "kind": kind,
                 "origin": redact(origin, secrets), "target": redact(target, secrets),
                 "answers": answers if kind in ANSWERING else None, "stage": stage if kind == "failure" else None, "payload": payload}
        line = json.dumps(entry, ensure_ascii=False, default=str) + "\n"
        self.made(path.parent)
        with open(path, "a", encoding="utf-8", errors="surrogateescape") as out:
            out.write(line)
            out.flush()
        self.numbers[uid] = number
        return number

    def next_number(self, uid, path):
        """The number the next entry of the chat takes: one past its last whole entry, read from its file at the first need -- a torn last line
        closed off so the next entry starts a line of its own."""
        if uid not in self.numbers:
            last = 0
            if path.exists():
                raw = path.read_bytes()
                if raw and not raw.endswith(b"\n"):
                    with open(path, "ab") as out:
                        out.write(b"\n")
                for entry in parsed(raw.decode("utf-8", "surrogateescape")):
                    last = max(last, entry["n"])
            self.numbers[uid] = last
        return self.numbers[uid] + 1

    def kept(self, payload):
        """The payload as the entry holds it: itself below the limit, else the reference to its blob, written first unless it is there."""
        if payload is None:
            return None
        data, kind = encoded(payload)
        if len(data) <= self.limit:
            return payload
        digest = hashlib.sha256(data).hexdigest()
        path = self.blob_path(digest)
        with self.lock:
            self.pending[digest] = self.pending.get(digest, 0) + 1
        if not path.exists():
            self.made(path.parent)
            draft = path.with_name(f".{digest}.{os.getpid()}.{threading.get_ident()}.tmp")
            draft.write_bytes(data)
            os.replace(draft, path)
        return {"blob": digest, "size": len(data), "type": kind}

    def settled(self, payload):
        """Release the blob the payload of an append references once its entry is written or given up."""
        if is_blob(payload):
            with self.lock:
                left = self.pending.get(payload["blob"], 0) - 1
                if left > 0:
                    self.pending[payload["blob"]] = left
                else:
                    self.pending.pop(payload["blob"], None)

    def entries(self, uid, after=0):
        """The whole entries of the chat numbered past `after`, in order; a torn line skipped, a chat without a log none."""
        try:
            text = self.path(uid).read_text(encoding="utf-8", errors="surrogateescape")
        except (OSError, ValueError):
            return []
        return [entry for entry in parsed(text) if entry["n"] > after]

    def last(self, uid):
        """The number of the chat's last entry, 0 without one."""
        found = self.entries(uid)
        return found[-1]["n"] if found else 0

    def blob(self, digest):
        """The bytes of the blob `digest`, None for an unknown or malformed one."""
        try:
            return self.blob_path(digest).read_bytes()
        except (OSError, ValueError):
            return None

    def payload(self, entry):
        """The payload of an entry as it was recorded, its blob read back; None where the blob is gone."""
        held = entry.get("payload")
        if not is_blob(held):
            return held
        data = self.blob(held["blob"])
        return None if data is None else decoded(data, held["type"])

    def rename(self, uid, new_uid, then=None):
        """Move the log of the chat `uid` to `new_uid`, as the chat follows its item's rename -- nothing to move for a chat without a log --,
        then call `then`, both chats' locks held throughout: a running turn's entry is written wholly before the move or after it, under the
        UID `then` gives its chat."""
        old, new = self.path(uid), self.path(new_uid)
        first, second = sorted((uid, new_uid))
        with self.chat_lock(first), self.chat_lock(second):
            if old.exists():
                self.made(new.parent)
                os.replace(old, new)
            self.numbers.pop(new_uid, None)
            if uid in self.numbers:
                self.numbers[new_uid] = self.numbers.pop(uid)
            if then is not None:
                then()

    def drop(self, uid, then=None):
        """Delete the log of the chat `uid`, dropped with its item -- calling `then` under the chat's lock, which drops the chat so no entry
        of a turn still running follows --, then the blobs no other log references."""
        with self.chat_lock(uid):
            if then is not None:
                then()
            try:
                self.path(uid).unlink()
            except FileNotFoundError:
                pass
            self.numbers.pop(uid, None)
        self.sweep()

    def sweep(self):
        """Delete every blob no log of the folder references, but one an append in flight is about to name; a failure reported, never raised."""
        try:
            held = set()
            for path in self.folder.glob("*.jsonl"):
                held |= {entry["payload"]["blob"] for entry in parsed(path.read_text(encoding="utf-8", errors="surrogateescape")) if is_blob(entry.get("payload"))}
            for blob in (self.folder / BLOBS).glob("*"):
                try:
                    with self.lock:
                        spared = blob.name in self.pending
                    if blob.name not in held and not spared:
                        blob.unlink()
                except OSError:
                    pass
        except Exception as err:
            try:
                self.report(BLOBS, err)
            except Exception:
                pass


def parsed(text):
    """The whole entries of a log's text in order: every line that is a JSON object with a number."""
    found = []
    for line in text.split("\n"):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and type(entry.get("n")) is int:
            found.append(entry)
    return found


class binding(NamedTuple):
    """What the recording of a thread is bound to: the store, the chat's UID and the turn address -- each of the two a value, or a callable
    giving it as an entry is written, so the entries of a turn follow its chat through a rename."""
    store: object
    uid: str
    turn: str


_local = threading.local()


def current():
    """The binding of the calling thread, the innermost one; None while it is bound to none."""
    stack = getattr(_local, "stack", None)
    return stack[-1] if stack else None


class bind:
    """Bind the recording of the calling thread to the turn `turn` of the chat `uid` in `store` while the block runs, the binding before it
    standing again after it."""

    def __init__(self, store, uid, turn):
        self.binding = binding(store, uid, turn)

    def __enter__(self):
        if not hasattr(_local, "stack"):
            _local.stack = []
        _local.stack.append(self.binding)
        return self.binding

    def __exit__(self, *exc):
        _local.stack.pop()
        return False


def carry(function, bound=None):
    """`function` running under the binding of the calling thread -- or `bound` -- whatever thread calls it: the binding a thread started
    for the turn carries over."""
    bound = bound or current()

    def carried(*args, **kwargs):
        if bound is None:
            return function(*args, **kwargs)
        with bind(*bound):
            return function(*args, **kwargs)
    return carried


def record(kind, origin, target, payload=None, answers=None, stage=None):
    """Record one entry under the binding of the calling thread -> its number; None while the thread is bound to none or the entry could
    not be written. Never raises."""
    try:
        bound = current()
        if bound is None:
            return None
        return bound.store.append(bound.uid, bound.turn, kind, origin, target, payload, answers, stage)
    except Exception:
        return None


def failure(stage, message, answers=None, payload=None, **detail):
    """Record a failure entry of `stage` -- the layer and step that raised it -- with its message, the `detail` fields given and, where given,
    what was received."""
    return record("failure", stage, "orchestrator", {"message": str(message), **detail, **({"received": payload} if payload is not None else {})},
                  answers, stage)
