# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""API connection media: what an OpenAI-compatible model declares, the content parts its input goes as and the audio it answers with --
[SYNTHETIC-MEDIA-API]. Every dispatch goes to the fake OpenAI-compatible server of the connection tests."""

import base64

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
    for model in ("painter", "film", "movie"):
        with pytest.raises(synthetic.connection_error, match="settings"):
            connector.dispatch("seed", "Hi.", model=model)
    assert fake.chats() == []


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
