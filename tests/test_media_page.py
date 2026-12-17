# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-MEDIA-PAGE: the `send` command takes the files of the reply line by upload handle into the media store, the message holding
their references and the model their parts; the parts an API reply's `media` step returns are kept the same way; the page's reply line takes
files as chips, holds the send on a refused one and the log shows a message's parts."""

import base64
import hashlib
import json
from types import SimpleNamespace

import pytest

from ai_scratcher import synthetic_api
from ai_scratcher.backend_api import ApiError
from test_assassin_ui import EchoConnector, app, call, chrome, live_chat, open_chat, send, server  # noqa: F401 -- the server fixtures of the page tests
from test_assassin_ui_api import SETUP, Scripted, turn

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")
WAV = b"RIFF" + b"w" * 64
PNG_ONLY = {"input": ["image/png"], "output": []}


def reference(data, media_type, name):
    return {"media_type": media_type, "name": name, "size": len(data), "digest": hashlib.sha256(data).hexdigest()}


class Seeing(Scripted):
    """A scripted connection whose model takes PNG images alone, keeping the parts every dispatch was handed."""

    def __init__(self, *answers):
        super().__init__(*answers)
        self.parts = []

    def settings(self):
        settings = super().settings()
        return {**settings, "models": [{**model, "media": PNG_ONLY} for model in settings["models"]]}

    def dispatch(self, context, text, images=(), **given):
        self.parts.append(list(images))
        return super().dispatch(context, text, **given)


def sent(app, text, *media):
    """The answer of the synthetic `send` command of `text` to LEAF-001 naming the `media` entries."""
    return synthetic_api._send(SimpleNamespace(app=app), {**SETUP, "uid": "LEAF-001", "text": text, "media": list(media)})


def awaited(base, app, started):
    return call(base, app, f"/api/turn/{started['turn']}?wait=10")[1]


@pytest.mark.syngate("SYNTHETIC-MEDIA-PAGE", "send")
def test_the_send_command_takes_the_uploads_it_names_by_handle_into_the_media_store_the_message_holding_them_the_model_their_parts(server):
    base, app = server
    connection = Seeing()
    app.connectors = {"echo": connection}
    handle = app.hub.upload(PNG)
    assert awaited(base, app, sent(app, "Look", {"handle": handle, "media_type": "image/png", "name": "shot.png"})).get("reply") == "done"
    ref = reference(PNG, "image/png", "shot.png")
    assert [m for m in live_chat(base, app, "LEAF-001")["log"] if m["role"] == "user"] == [{"role": "user", "text": "Look", "media": [ref]}]
    assert app.media.read(ref["digest"]) == (PNG, "image/png")  # the bytes in the store, the message holding the reference alone
    assert connection.parts == [[{"media_type": "image/png", "data": base64.b64encode(PNG).decode(), "name": "shot.png"}]]
    for media, status in (({"handle": handle}, 404), ({"name": "shot.png"}, 400)):  # a handle is taken once; an entry names one
        with pytest.raises(ApiError) as refused:
            sent(app, "Again", media)
        assert refused.value.status == status
    # no type told: the name's suffix tells it; a type the model does not take fails the turn under the logged message, nothing dispatched
    awaited(base, app, sent(app, "Hear this", {"handle": app.hub.upload(WAV), "media_type": "", "name": "talk.wav"}))
    *_, message, error = live_chat(base, app, "LEAF-001")["log"]
    assert message["text"] == "Hear this" and message["media"][0]["name"] == "talk.wav" and message["media"][0]["media_type"].startswith("audio/")
    assert error["role"] == "error" and "talk.wav: audio/" in error["text"] and "is not accepted by model-a" in error["text"]
    assert len(connection.parts) == 1


@pytest.mark.syngate("SYNTHETIC-MEDIA-PAGE", "reply")
def test_the_parts_an_api_reply_media_step_returns_are_kept_in_the_media_store_and_the_reply_holds_them(server):
    base, app = server

    def speaking(on_step):
        on_step({"kind": "media", "parts": [{"media_type": "audio/wav", "data": base64.b64encode(WAV).decode(), "name": "reply.wav"}]})
        return {"kind": "text", "text": "Hello"}
    app.connectors = {"echo": Scripted(speaking)}
    turn(base, app, "LEAF-001", "Say hello")
    ref = reference(WAV, "audio/wav", "reply.wav")
    reply = live_chat(base, app, "LEAF-001")["log"][-1]
    assert reply["role"] == "ai" and reply["text"] == "Hello" and reply["media"] == [ref]
    assert [step["parts"] for step in reply["steps"] if step["kind"] == "media"] == [[ref]]  # the step holds the reference, never the bytes
    assert app.media.read(ref["digest"]) == (WAV, "audio/wav")


def picture(on_step):
    on_step({"kind": "media", "parts": [{"media_type": "image/png", "data": base64.b64encode(PNG).decode(), "name": "reply.png"}]})
    return {"kind": "text"}


@pytest.mark.syngate("MEDIA-ONLY-REPLY")
def test_only_stored_media_of_this_round_can_complete_a_blank_reply(server):
    base, app = server
    ref = reference(PNG, "image/png", "reply.png")

    def earlier(on_step):
        picture(on_step)
        return {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}

    def broken(on_step):
        on_step({"kind": "media", "parts": [{"media_type": "image/png", "data": "!"}, {**ref, "digest": "0" * 64}]})
        return ""

    connection = Scripted(earlier, " ", broken, picture)
    app.connectors = {"echo": connection}
    assert turn(base, app, "LEAF-001", "Draw")["reply"] == ""
    assert len(connection.heard) == 4
    assert all("carries no text" in request["text"] for request in connection.heard[2:])
    reply = live_chat(base, app, "LEAF-001")["log"][-1]
    assert reply["role"] == "ai" and reply["text"] == "" and reply["media"] == [ref, ref]
    assert app.media.read(ref["digest"]) == (PNG, "image/png")


def test_media_only_reply_is_visible_in_the_chat(server, chrome):
    page = open_chat(server, chrome, echo=Scripted(picture))
    send(page, "LEAF-001", "Draw")
    page.wait(f"{BLOCK}.querySelector('.chat-msg.ai:not(.interim) img.media-part')?.naturalWidth === 1")
    assert page.eval(f"{BLOCK}.querySelectorAll('.chat-log img.media-part').length") == 1


class SeeingEcho(EchoConnector):
    """The page tests' connection with models taking PNG images alone, keeping the parts every dispatch was handed."""

    def __init__(self):
        super().__init__()
        self.parts = []

    def settings(self):
        settings = super().settings()
        return {**settings, "models": [{**model, "media": PNG_ONLY} for model in settings["models"]]}

    def dispatch(self, context, text, images=(), **given):
        self.parts.append(list(images))
        return {"kind": "text", "text": "Seen."}, "session-1"


BLOCK = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"]')"
CHIPS = f"[...{BLOCK}.querySelectorAll('.reply-media .media-chip')].map((chip) => [chip.textContent, chip.classList.contains('refused'), chip.title])"


def files(*named):
    """The script of a DataTransfer holding the files (name, media type, bytes)."""
    added = "".join(f"files.items.add(new File([new Uint8Array({json.dumps(list(data))})], {json.dumps(name)}, {{ type: {json.dumps(kind)} }}));"
                    for name, kind, data in named)
    return f"const files = new DataTransfer(); {added}"


@pytest.mark.syngate("SYNTHETIC-MEDIA-PAGE", "page")
def test_the_reply_line_takes_files_as_chips_holds_the_send_on_a_refused_one_and_the_log_shows_the_parts(server, chrome):
    base, app = server
    connection = SeeingEcho()
    page = open_chat(server, chrome, echo=connection)
    page.wait(f"{BLOCK}.querySelector('.reply-media') && {BLOCK}.querySelector('.reply-attach')")
    # Firefox's synthetic ClipboardEvent does not retain the supplied files; give the bubbling event the transfer directly.
    page.eval(f"(() => {{ {files(('shot.png', 'image/png', PNG))} const paste = new Event('paste', {{ bubbles: true, cancelable: true }}); "
              f"Object.defineProperty(paste, 'clipboardData', {{ value: files }}); {BLOCK}.querySelector('.chat-input').dispatchEvent(paste); }})()")
    page.wait(f"{CHIPS}.length === 1")
    page.eval(f"(() => {{ {files(('clip.heic', 'image/heic', b'heic'))} {BLOCK}.querySelector('.block-chat').dispatchEvent("
              "new DragEvent('drop', { dataTransfer: files, bubbles: true, cancelable: true })); })()")  # dropped
    page.wait(f"{CHIPS}.length === 2")
    page.eval(f"(() => {{ const pick = {BLOCK}.querySelector('.reply-file'); pick.click = () => {{ window.picked = true; }}; "
              f"{BLOCK}.querySelector('.reply-attach').click(); {files(('pick.png', '', PNG))} pick.files = files.files; "
              "pick.dispatchEvent(new Event('change', { bubbles: true })); })()")  # picked through the attach mark, its type told by the suffix
    page.wait(f"{CHIPS}.length === 3")
    assert page.eval("window.picked") is True
    chips = page.eval(CHIPS)
    assert [("shot.png" in text, refused) for text, refused, _ in chips] == [(True, False), (False, True), (False, False)] and "pick.png" in chips[2][0]
    assert "clip.heic: image/heic is not accepted by" in chips[1][2] and "image/png" in chips[1][2]
    send(page, "LEAF-001", "Look")  # held: nothing goes while a refused chip stands
    assert len(page.eval(CHIPS)) == 3 and page.eval(f"{BLOCK}.querySelector('.chat-input').value") == "Look"
    assert connection.parts == [] and not any(chat.log for chat in app._sessions())
    page.eval(f"{BLOCK}.querySelectorAll('.reply-media .media-chip')[1].querySelector('.chip-drop').click()")
    page.wait(f"{CHIPS}.length === 2")
    page.eval(f"{BLOCK}.querySelector('.chat-send').click()")
    shown = f"[...{BLOCK}.querySelectorAll('.chat-log .chat-msg.user img.media-part')]"
    page.wait(f"{shown}.length === 2 && {shown}.every((img) => img.complete && img.naturalWidth === 1)")  # served by digest under the token
    digest = hashlib.sha256(PNG).hexdigest()
    assert all(f"/api/synthetic/media/{digest}?token=" in src for src in page.eval(f"{shown}.map((img) => img.getAttribute('src'))"))
    assert page.eval(f"{CHIPS}.length") == 0
    page.wait(f"{BLOCK}.querySelector('.chat-msg.ai')?.textContent.includes('Seen.')")  # loaded log images do not imply dispatch
    assert [[(part["name"], part["media_type"]) for part in parts] for parts in connection.parts] == [[("shot.png", "image/png"), ("pick.png", "image/png")]]
    assert live_chat(base, app, "LEAF-001")["log"][0]["media"] == [reference(PNG, "image/png", "shot.png"), reference(PNG, "image/png", "pick.png")]
