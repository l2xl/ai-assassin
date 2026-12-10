# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The media store (SYNTHETIC-MEDIA-STORE, design/synthetic/media.md): the parts of the chats' messages kept once by the digest of their
bytes in `assassin_media/` beside the chats store, a message holding `{media_type, name, size, digest}` of each, and the one line naming a
part where its bytes do not travel -- the head of a session started anew from the log."""

import base64
import binascii
import hashlib
import os
import re
import threading
from pathlib import Path

from . import synthetic

MEDIA_DIR = "assassin_media"
# The ignore file the store keeps in its folder, so git ignores the folder in every project without the project's own ignore files.
IGNORE = ".gitignore"
# The file beside a part's bytes holding the media type it was first kept under, which the bytes are served with.
TYPE_SUFFIX = ".type"
DIGEST_RE = re.compile(r"[0-9a-f]{64}")
MEDIA_TYPE_RE = re.compile(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*")
UNKNOWN_TYPE = "application/octet-stream"


class media_error(ValueError):
    """A part the store cannot keep: no bytes, or bytes not in base64."""


def media_type_of(value):
    """The media type as the store keeps it -- lower-cased, its parameters dropped --, `UNKNOWN_TYPE` for none or a malformed one."""
    kind = str(value or "").split(";", 1)[0].strip().lower()
    return kind if MEDIA_TYPE_RE.fullmatch(kind) else UNKNOWN_TYPE


def is_reference(value):
    """Whether `value` is a part as a message holds it: a mapping naming a digest."""
    return isinstance(value, dict) and isinstance(value.get("digest"), str) and DIGEST_RE.fullmatch(value["digest"]) is not None


def line(ref):
    """The one line naming a part where its bytes do not travel: `[attached image: shot.png, image/png, 1204 bytes]`."""
    media_type = media_type_of(ref.get("media_type"))
    name, size = " ".join(str(ref.get("name") or "").split()), ref.get("size")
    told = [*([name] if name else []), media_type, *([f"{size} bytes"] if type(size) is int else [])]
    return f"[attached {synthetic.media_kind(media_type) or 'file'}: {', '.join(told)}]"


def lines(refs):
    """The lines naming the parts a message holds, in order; none for anything that is no list of them."""
    return [line(ref) for ref in refs if is_reference(ref)] if isinstance(refs, list) else []


def with_lines(text, refs):
    """A message's text followed by the lines naming its parts."""
    return "\n".join([*([text] if text else []), *lines(refs)])


class store:
    """The media store of the project `root`: every part's bytes once, in a file named by their sha256 digest, beside the media type they were
    first kept under."""

    def __init__(self, root):
        self.folder = Path(root) / MEDIA_DIR
        self.lock = threading.Lock()

    def path(self, digest):
        if not (isinstance(digest, str) and DIGEST_RE.fullmatch(digest)):
            raise ValueError(f"no media digest: {digest!r}")
        return self.folder / digest

    def put(self, data, media_type, name=None):
        """The reference `{media_type, name, size, digest}` of the bytes `data`, written under their digest unless they are there."""
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise media_error("a part holds no bytes")
        digest, media_type = hashlib.sha256(data).hexdigest(), media_type_of(media_type)
        path = self.path(digest)
        with self.lock:
            self.folder.mkdir(parents=True, exist_ok=True)
            if not (self.folder / IGNORE).exists():
                (self.folder / IGNORE).write_text("*\n", encoding="utf-8")
            for target, content in ((path, bytes(data)), (path.with_name(digest + TYPE_SUFFIX), media_type.encode())):
                if not target.exists():
                    draft = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
                    draft.write_bytes(content)
                    os.replace(draft, target)
        return {"media_type": media_type, "name": str(name) if name else None, "size": len(data), "digest": digest}

    def keep(self, part):
        """The reference of the part `{media_type, data, name}`, its base64 `data` kept as `put` keeps bytes."""
        try:
            data = base64.b64decode(str(part.get("data") or ""), validate=True)
        except (binascii.Error, ValueError) as err:
            raise media_error(f"a part's data is not base64: {err}") from None
        return self.put(data, part.get("media_type"), part.get("name"))

    def read(self, digest):
        """(bytes, media type) of the part `digest`, None for an unknown or malformed one."""
        try:
            path = self.path(digest)
            data = path.read_bytes()
        except (OSError, ValueError):
            return None
        try:
            media_type = media_type_of(path.with_name(digest + TYPE_SUFFIX).read_text(encoding="utf-8"))
        except OSError:
            media_type = UNKNOWN_TYPE
        return data, media_type

    def part(self, ref):
        """The part `{media_type, data, name}` a message's reference names, its bytes read back in base64; None where they are not kept."""
        found = self.read(ref.get("digest")) if is_reference(ref) else None
        if found is None:
            return None
        return {"media_type": media_type_of(ref.get("media_type") or found[1]), "data": base64.b64encode(found[0]).decode(), "name": ref.get("name")}
