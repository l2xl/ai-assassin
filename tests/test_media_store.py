# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-MEDIA-STORE: the parts of a message kept once by digest beside the chats store, served by digest under the session token, out
of reach of the files and grep tools, and named by one line where a session started anew from the log carries them."""

import base64
import hashlib
import threading
import urllib.error
import urllib.request

import pytest

import assassin_ui
import synthetic
from ai_scratcher import filelib, greplib, medialib

DATA = b"\x89PNG\r\n\x1a\n" + b"x" * 100
PART = {"media_type": "image/png", "data": base64.b64encode(DATA).decode(), "name": "shot.png"}


@pytest.mark.syngate("SYNTHETIC-MEDIA-STORE", "keep")
def test_a_part_is_kept_once_by_its_digest_beside_the_chats_store_and_out_of_reach_of_the_files_and_grep_tools(tmp_path):
    store = medialib.store(tmp_path)
    ref = store.keep(PART)
    digest = hashlib.sha256(DATA).hexdigest()
    assert ref == {"media_type": "image/png", "name": "shot.png", "size": len(DATA), "digest": digest}  # what the message holds
    folder = tmp_path / medialib.MEDIA_DIR
    assert folder.parent == (tmp_path / assassin_ui.CHATS_FILE).parent and (folder / digest).read_bytes() == DATA
    again = store.keep({**PART, "name": "copy.png"})  # the same bytes under another name: kept once
    assert again == {**ref, "name": "copy.png"}
    assert sorted(path.name for path in folder.iterdir()) == sorted([medialib.IGNORE, digest, digest + medialib.TYPE_SUFFIX])
    assert store.read(digest) == (DATA, "image/png") and store.part(again) == {**PART, "name": "copy.png"}
    assert store.read("0" * 64) is None and store.read("../" + digest) is None and store.part({"digest": "nope"}) is None
    for broken in ({"media_type": "image/png", "data": "not base64!"}, {"media_type": "image/png", "data": ""}, {"media_type": "image/png"}):
        with pytest.raises(medialib.media_error):
            store.keep(broken)
    assert (folder / medialib.IGNORE).read_text() == "*\n"  # git ignores it in every project
    (tmp_path / "a.py").write_text("needle\n")
    secret, media = assassin_ui.UNREADABLE, medialib.MEDIA_DIR
    assert media in secret and filelib.listing(tmp_path, depth=5, secret=secret) == "a.py  7"
    for rel in (media, f"{media}/{digest}", f"./{media}/{digest}"):
        with pytest.raises(filelib.refused, match="not readable"):
            filelib.read(tmp_path, rel, secret=secret)
        for program in greplib.PROGRAMS:
            with pytest.raises(greplib.refused):
                greplib.guard(tmp_path, f"needle {rel}", program, secret)


@pytest.fixture
def served(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n", parents=())
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir, cli_prefix=["true"])
    httpd = assassin_ui.make_server(app, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", app
    httpd.shutdown()
    thread.join()


def get(base, path, token=None):
    request = urllib.request.Request(base + path, headers={"X-Assassin-Token": token} if token else {})
    with urllib.request.urlopen(request) as response:
        return response.status, response.headers, response.read()


def refused(base, path, token=None):
    with pytest.raises(urllib.error.HTTPError) as err:
        get(base, path, token)
    return err.value.code


@pytest.mark.syngate("SYNTHETIC-MEDIA-STORE", "serve")
def test_the_server_serves_a_parts_bytes_by_digest_under_its_media_type_to_a_request_carrying_the_session_token(served):
    base, app = served
    ref = app.media.keep(PART)
    assert (app.root / medialib.MEDIA_DIR / ref["digest"]).is_file()  # the app's store stands beside its chats store
    status, headers, body = get(base, f"/api/synthetic/media/{ref['digest']}", app.token)
    assert status == 200 and headers["Content-Type"] == "image/png" and body == DATA
    assert "sandbox" in headers["Content-Security-Policy"]  # no part runs on the page's origin, an SVG's script neither
    assert get(base, f"/api/synthetic/media/{ref['digest']}?token={app.token}")[2] == DATA  # the token of an <img> source
    assert refused(base, f"/api/synthetic/media/{ref['digest']}") == 401
    assert refused(base, f"/api/synthetic/media/{ref['digest']}", "wrong") == 401
    assert refused(base, "/api/synthetic/media/" + "0" * 64, app.token) == 404


@pytest.mark.syngate("SYNTHETIC-MEDIA-STORE", "head")
def test_a_session_started_anew_from_the_log_carries_each_part_as_one_line_naming_it_never_its_bytes(tmp_path):
    store = medialib.store(tmp_path)
    ref = store.keep(PART)
    named = medialib.line(ref)
    assert named == f"[attached image: shot.png, image/png, {len(DATA)} bytes]"
    pdf = store.keep({"media_type": "application/pdf", "data": base64.b64encode(b"%PDF-1.7").decode()})
    chat = assassin_ui.Chat("ROOT")
    chat.log = [{"role": "user", "text": "Look at this", "media": [ref]}, {"role": "ai", "text": "A chart."},
                {"role": "user", "text": "", "media": [pdf]}, {"role": "ai", "text": "A paper."}]
    expected = [{"role": "user", "text": "Look at this\n" + named}, {"role": "ai", "text": "A chart."},
                {"role": "user", "text": "[attached document: application/pdf, 8 bytes]"}, {"role": "ai", "text": "A paper."}]
    assert chat.head() == expected and chat.kept() == expected
    sent = synthetic.transcript(chat.head(), "And now?")
    assert named in sent and PART["data"] not in sent and base64.b64encode(b"%PDF-1.7").decode() not in sent
