# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Media: the parts of an exchange and their kinds -- [SYNTHETIC-MEDIA]."""

import json
import sys

import pytest

import synthetic
import syngatelib
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests
from test_assassin_ui_api import calls, turn
from test_synthetic import STUB_CLAUDE
from test_websurf import JPEG, ON, ORIGIN, Seeing, attached, surf, text

TYPES = ["image/png", "image/jpeg", "image/gif", "image/webp"]


@pytest.mark.syngate("SYNTHETIC-MEDIA-PART")
def test_media_part_kind():
    """A part's kind is read from its media type alone: image, document, audio, video, else none."""
    part = {"media_type": "image/png", "data": "iVBORw0KGgo=", "name": "shot.png"}
    assert synthetic.part_kind(part) == "image"
    assert [synthetic.media_kind(media_type) for media_type in ("image/heic", "application/pdf", "audio/wav", "video/mp4")] == [
        "image", "document", "audio", "video"]
    assert [synthetic.media_kind(media_type) for media_type in ("text/plain", "application/zip", "image", "", None)] == [None] * 5
    assert synthetic.media_kind("Image/PNG") == "image"
    assert synthetic.part_kind({"data": "AAAA"}) is None
    assert synthetic.part_kind({"media_type": "audio/mpeg", "data": "AAAA"}) == "audio"


@pytest.mark.syngate("SYNTHETIC-MEDIA-CLAUDE")
def test_claude_code_media(tmp_path):
    """Every model declares the four image input types and no output; each such part goes as an image block of the user message,
    and a part of any other type fails the dispatch as a connection error."""
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(tmp_path / "claude_stub.py")), cwd=tmp_path)
    models = connector.settings()["models"]
    assert models and all(model["media"] == {"input": TYPES, "output": []} for model in models)
    assert all("application/pdf" not in model["media"]["input"] for model in models)
    (tmp_path / "claude_stub.py").write_text(STUB_CLAUDE)
    parts = [{"media_type": media_type, "data": "QUJD", "name": "p"} for media_type in TYPES]
    sent = json.loads(connector.dispatch("", "Look.", images=parts)[0])["prompt"]
    assert sent == [{"type": "text", "text": "Look."},
                    *({"type": "image", "source": {"type": "base64", "media_type": media_type, "data": "QUJD"}} for media_type in TYPES)]
    for media_type in ("image/heic", "application/pdf", "audio/wav", "video/mp4", "text/plain", ""):  # any other type fails the dispatch
        with pytest.raises(synthetic.connection_error, match="not taken by Claude Code"):
            connector.dispatch("", "Look.", images=[{"media_type": media_type, "data": "QUJD", "name": "x"}])


def part(media_type, name="diagram"):
    return {"media_type": media_type, "data": "QUJD", "name": name}


class Declaring:
    """A connection whose one model declares `inputs` as the media it takes -- none declared when None --, keeping the parts each dispatch is handed."""
    label, models, efforts, modes = "Declaring", ("model-a",), ("low",), ()

    def __init__(self, inputs=None):
        self.inputs, self.sent = inputs, []

    def settings(self):
        media = {} if self.inputs is None else {"media": {"input": list(self.inputs), "output": []}}
        return {"label": self.label, "models": [{"id": "model-a", "name": "model-a", **media}], "efforts": list(self.efforts), "modes": []}

    def dispatch(self, context, text, images=(), **kwargs):
        self.sent.append(list(images))
        return {"kind": "text", "text": "Seen."}, "session-1"


class Declared(Seeing):
    """A seeing scripted connection whose model declares `inputs` as the media types it takes."""

    def __init__(self, inputs, *answers):
        super().__init__(*answers)
        self.inputs = inputs

    def settings(self):
        settings = super().settings()
        return {**settings, "models": [{**model, "media": {"input": list(self.inputs), "output": []}} for model in settings["models"]]}


@pytest.mark.syngate("SYNTHETIC-MEDIA-CHECK", "decision")
def test_media_check_decision():
    """A part is accepted by its exact type, or a `kind/*` pattern, among the model's declared input types; a model declaring none takes
    the four image types; a refusal names the part, its type, the model and what it takes; an unreadable type is refused as unknown."""
    exact, pattern, blind, silent = Declaring(["image/png", "application/pdf"]), Declaring(["audio/*"]), Declaring([]), Declaring()
    refusal = lambda given, connection: synthetic.media_refusal(given, connection, "model-a")
    assert [refusal(part(media_type), exact) for media_type in ("image/png", "application/pdf", "Image/PNG")] == [None] * 3
    assert refusal(part("image/heic", "diagram.heic"), exact) == "diagram.heic: image/heic is not accepted by model-a — it takes image/png, application/pdf"
    assert refusal(part("image/jpeg"), exact) == "diagram: image/jpeg is not accepted by model-a — it takes image/png, application/pdf"  # no kind
    assert refusal(part("audio/wav"), pattern) is None and refusal(part("audio/mpeg"), pattern) is None
    assert refusal(part("video/mp4"), pattern) == "diagram: video/mp4 is not accepted by model-a — it takes audio/*"
    assert refusal(part("image/png"), blind) == "diagram: image/png is not accepted by model-a — it takes none"
    assert [refusal(part(media_type), silent) for media_type in TYPES] == [None] * 4
    assert refusal(part("application/pdf"), silent) == f"diagram: application/pdf is not accepted by model-a — it takes {', '.join(TYPES)}"
    for unreadable in ("", "image", "image/", "/png", None, 7):
        assert refusal(part(unreadable, "x.bin"), exact) == "x.bin: an unknown media type is not accepted by model-a — it takes image/png, application/pdf"
    assert refusal({"data": "QUJD"}, pattern) == "a part: an unknown media type is not accepted by model-a — it takes audio/*"
    assert synthetic.media_split([part("image/png", "a"), part("image/gif", "b")], exact, "model-a") == ([part("image/png", "a")], [part("image/gif", "b")])


@pytest.mark.syngate("SYNTHETIC-MEDIA-CHECK", "message")
def test_a_message_with_a_refused_part_fails_before_any_dispatch(syngate_tree, monkeypatch):
    """A message carrying a part the model does not take fails as a turn that could not be prepared: no context composed, nothing dispatched."""
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    connection, composed = Declaring(["image/png"]), []
    monkeypatch.setattr(synthetic, "system_context", lambda *args, **kwargs: composed.append(args) or "context")
    ask = lambda *parts: synthetic.query({"decl": connection}, items, "ROOT", "Listen.", "decl", "model-a", "low", images=list(parts))
    with pytest.raises(synthetic.query_error, match="^clip.wav: audio/wav is not accepted by model-a — it takes image/png$"):
        ask(part("image/png", "a.png"), part("audio/wav", "clip.wav"))
    assert connection.sent == [] and composed == []
    assert ask(part("image/png", "a.png")) == ({"kind": "text", "text": "Seen."}, "session-1")
    assert connection.sent == [[part("image/png", "a.png")]] and len(composed) == 1


@pytest.mark.syngate("SYNTHETIC-MEDIA-CHECK", "screenshot")
def test_a_screenshot_the_model_does_not_take_is_answered_without_its_image(server):
    """A screenshot whose type the model takes no input of goes without its image, the result line telling it was withheld; one it takes goes."""
    base, app = server
    browser = attached(base, app)
    app.connectors = {"echo": (blind := Declared([], calls(surf("screenshot", origin=ORIGIN)), text("Seen nothing.")))}
    assert turn(base, app, "LEAF-001", "Look.", modes=ON)["reply"] == "Seen nothing."
    assert blind.images == [[], []]
    assert blind.heard[1]["text"].endswith("\n" + synthetic.IMAGE_WITHHELD.format(model="model-a", media_type="image/jpeg"))
    app.connectors = {"echo": (seeing := Declared(["image/*"], calls(surf("screenshot", origin=ORIGIN)), text("Seen.")))}
    assert turn(base, app, "LEAF-001", "Look again.", modes=ON)["reply"] == "Seen."
    assert seeing.images == [[], [{"media_type": "image/jpeg", "data": JPEG}]] and "withheld" not in seeing.heard[1]["text"]
    browser.close()
