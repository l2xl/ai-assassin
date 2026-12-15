# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""API connection media: what an OpenAI-compatible model declares, the content parts its input goes as and its native replies --
[SYNTHETIC-MEDIA-API], [MEDIA-NATIVE-OUTPUT]. Every dispatch goes to the fake OpenAI-compatible server of the connection tests."""

import base64
import json

import pytest

import synthetic
from test_api_connection import chunk, connection, fake  # noqa: F401 -- the fake server and the connection set up against it

IMAGES = ["image/png", "image/jpeg", "image/gif", "image/webp"]


def audio_chunk(data, transcript):
    """One `data:` payload of the stream carrying a piece of the answer's audio, its bytes in base64, and of its transcript."""
    return {"id": "chatcmpl-1", "object": "chat.completion.chunk",
            "choices": [{"index": 0, "delta": {"audio": {"id": "audio-1", "data": base64.b64encode(data).decode(), "transcript": transcript}}}]}


@pytest.mark.syngate("SYNTHETIC-MEDIA-API-DECLARED")
def test_api_model_media_is_its_own_declaration_else_the_connections_else_the_image_types_and_a_bad_one_fails_the_dispatch(connection):
    fake, connector, entry = connection
    entry["models"] = ["plain", {"id": "texty", "media": {"input": []}}, {"id": "voice", "media": {"input": ["audio/wav"], "output": ["audio/wav"]}}]
    media = lambda: {model["id"]: model["media"] for model in connector.settings()["models"]}
    assert media() == {"plain": {"input": IMAGES, "output": []}, "texty": {"input": [], "output": []},
                       "voice": {"input": ["audio/wav"], "output": ["audio/wav"]}}
    entry["media"] = {"input": ["image/*", "application/pdf"]}
    assert media()["plain"] == {"input": ["image/*", "application/pdf"], "output": []} and media()["texty"]["input"] == []
    entry["models"] = [{"id": "painter", "media": {"output": ["image/png"]}}, {"id": "film", "media": {"input": ["video/mp4"]}},
                       {"id": "movie", "media": {"output": ["video/*"]}}]
    with pytest.raises(synthetic.connection_error, match="settings"):
        connector.dispatch("seed", "Hi.", model="film")
    assert fake.chats() == []
    for model, kind in (("painter", "image"), ("movie", "video")):
        assert connector.dispatch("seed", "Hi.", model=model)[0] == "Hello."
        assert fake.chats()[-1]["body"]["modalities"] == ["text", kind]


@pytest.mark.syngate("SYNTHETIC-MEDIA-API-PARTS")
def test_api_input_parts_go_as_the_content_parts_of_their_kind_and_a_part_none_carries_fails_the_dispatch(connection):
    fake, connector, entry = connection
    parts = [{"media_type": "image/png", "data": "iVBORw0KGgo=", "name": "shot.png"},
             {"media_type": "application/pdf", "data": "JVBERi0=", "name": "spec.pdf"},
             {"media_type": "audio/wav", "data": "UklGRg==", "name": "note.wav"},
             {"media_type": "audio/mpeg", "data": "SUQz", "name": "talk.mp3"}]
    connector.dispatch("seed", "Look.", model="gpt-5.5", images=parts)
    assert fake.chats()[-1]["body"]["messages"][-1] == {"role": "user", "content": [
        {"type": "text", "text": "Look."},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}},
        {"type": "file", "file": {"filename": "spec.pdf", "file_data": "data:application/pdf;base64,JVBERi0="}},
        {"type": "input_audio", "input_audio": {"data": "UklGRg==", "format": "wav"}},
        {"type": "input_audio", "input_audio": {"data": "SUQz", "format": "mp3"}}]}
    for part in ({"media_type": "video/mp4", "data": "AAAA", "name": "clip.mp4"}, {"media_type": "audio/ogg", "data": "AAAA", "name": "song.ogg"},
                 {"media_type": "text/plain", "data": "AAAA", "name": "notes.txt"}):
        with pytest.raises(synthetic.connection_error, match=part["name"]):
            connector.dispatch("seed", "Look.", model="gpt-5.5", images=[part])
    assert len(fake.chats()) == 1


@pytest.mark.syngate("SYNTHETIC-MEDIA-API-REPLY")
def test_api_audio_output_is_asked_for_and_its_audio_reported_as_a_media_step_its_transcript_the_reply(connection):
    fake, connector, entry = connection
    entry["models"] = ["gpt-5.5", {"id": "voice", "media": {"input": [], "output": ["audio/wav"]}}]
    entry["audio"] = {"voice": "verse", "format": "wav"}
    fake.answer = [audio_chunk(b"RIFF", "Hello "), audio_chunk(b"WAVE", "there."), chunk(usage={"prompt_tokens": 5, "completion_tokens": 7})]
    steps = []
    reply, _ = connector.dispatch("seed", "Say hello.", model="voice", on_step=steps.append)
    body = fake.chats()[-1]["body"]
    assert body["modalities"] == ["text", "audio"] and body["audio"] == {"voice": "verse", "format": "wav"}
    assert reply == "Hello there."
    media = [step for step in steps if step["kind"] == "media"]
    assert len(media) == 1 and media[0]["parts"] == [{"media_type": "audio/wav", "data": base64.b64encode(b"RIFFWAVE").decode(), "name": "reply.wav"}]
    fake.answer = [chunk(content="Spoken."), audio_chunk(b"RIFF", "Said aloud.")]
    assert connector.dispatch("seed", "Again.", model="voice")[0] == "Spoken."
    fake.answer = [chunk(content="Hello.")]
    steps.clear()
    connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=steps.append)
    assert "modalities" not in fake.chats()[-1]["body"] and "audio" not in fake.chats()[-1]["body"]
    assert not [step for step in steps if step["kind"] == "media"]


@pytest.mark.syngate("MEDIA-NATIVE-OUTPUT")
def test_native_media_from_stream_and_complete_message_is_declared_valid_and_independent_of_text(connection):
    fake, connector, entry = connection
    entry["media"] = {"output": ["image/*", "application/pdf", "video/mp4", "audio/wav"]}
    image = {"type": "image_url", "image_url": {"url": "data:image/png;base64,YWJj"}}
    pdf = {"type": "file", "file": {"filename": "paper.pdf", "file_data": "data:application/pdf;base64,ZA=="}}
    video = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64,ZQ=="}}
    expected = [("image/png", "YWJj"), ("application/pdf", "ZA=="), ("video/mp4", "ZQ=="), ("audio/wav", "Zg==")]
    for complete in (True, False):
        message = {"images": [image], "audio": {"data": "Zg=="}}
        if complete:
            fake.answer = (200, json.dumps({"choices": [{"message": message}]}))
        else:
            fake.answer = [{"choices": [{"delta": message}]}]
        for mixed in (False, True):
            if mixed:
                message["content"] = [{"type": "text", "text": "Here."}, pdf, video]
                if complete:
                    fake.answer = (200, json.dumps({"choices": [{"message": message}]}))
            steps = []
            reply, session = connector.dispatch("seed", "Draw.", model="gpt-5.5", on_step=steps.append)
            assert reply == ("Here." if mixed else "") and connector.read_session(session)[-1]["content"] == reply
            parts = [part for step in steps if step["kind"] == "media" for part in step["parts"]]
            assert sorted((p["media_type"], p["data"]) for p in parts) == sorted(expected if mixed else expected[::3])
            if mixed:
                assert next(p for p in parts if p["media_type"] == "application/pdf")["name"] == "paper.pdf"
            assert steps[-1]["kind"] == "usage"
    fake.answer = [chunk(content=[image, {"media_type": "application/pdf", "data": "ZA=="}])]
    steps = []
    assert connector.dispatch("seed", "Draw.", model="gpt-5.5", on_step=steps.append)[0] == ""
    assert [p["media_type"] for s in steps if s["kind"] == "media" for p in s["parts"]] == ["image/png", "application/pdf"]
    for bad in ({"images": [{"image_url": {"url": "https://invalid.example/image"}}]},
                {"content": [image, {"type": "video_url", "video_url": "data:video/webm;base64,YWJj"}]},
                {"content": [{"type": "image_url", "image_url": "data:image/png;base64,!"}]},
                {"audio": {"data": ""}}, {"audio": {"data": 123}}, {"images": [image]}):
        if bad == {"images": [image]}:
            entry["media"]["output"] = []
        fake.answer = [chunk(content="Still invalid."), {"choices": [{"delta": bad}]}]
        steps = []
        with pytest.raises(synthetic.connection_error):
            connector.dispatch("seed", "Draw.", model="gpt-5.5", on_step=steps.append)
        assert not any(step["kind"] == "media" for step in steps)
