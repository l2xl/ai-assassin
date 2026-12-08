# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-READ: the server's read routes of the wire log -- a session's entries past a number and a blob by its digest -- and the
`wire` events that tell a subscription of the session its new entries in place of a wait."""

import hashlib
import json
import threading
import urllib.error
import urllib.request

import pytest

import assassin_ui
from wsclient import Socket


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


def get(base, path, token):
    request = urllib.request.Request(base + path)
    if token:
        request.add_header("X-Assassin-Token", token)
    with urllib.request.urlopen(request) as response:
        return response.status, response.headers.get("Content-Type"), response.read()


def refused(base, path, token):
    with pytest.raises(urllib.error.HTTPError) as err:
        get(base, path, token)
    return err.value.code


@pytest.mark.syngate("SYNTHETIC-WIRE-READ")
def test_the_server_returns_a_chats_entries_after_a_number_and_a_blob_by_digest_under_the_session_token_a_new_entry_told_as_an_event(served):
    base, app = served
    token = app.token
    # a session without a log: no entries, last 0, at once; a bare UID names no session
    _, _, body = get(base, "/api/synthetic/wire/ROOT/1", token)
    assert json.loads(body) == {"entries": [], "last": 0, "version": app.hub.version("synthetic")}
    assert refused(base, "/api/synthetic/wire/ROOT", token) == 404

    big = "x" * (app.wire.limit + 10)
    for kind, payload in (("message", "hello"), ("dispatch", {"text": big}), ("reply", "done")):
        app.wire.append("ROOT/1", "ROOT/1:1", kind, "orchestrator", "connection x", payload)
    app.wire.append("ROOT/2", "ROOT/2:1", "message", "user", "orchestrator", "another session of the item")
    _, _, body = get(base, "/api/synthetic/wire/ROOT/1?after=1", token)
    read = json.loads(body)
    assert [entry["n"] for entry in read["entries"]] == [2, 3] and read["last"] == 3
    reference = read["entries"][0]["payload"]
    assert set(reference) == {"blob", "size", "type"}  # a blob payload comes as its reference

    # past the last entry: an empty answer at once, the next entry told to a subscription of the session as a `wire` event
    _, _, body = get(base, "/api/synthetic/wire/ROOT/1?after=3", token)
    assert {key: value for key, value in json.loads(body).items() if key != "version"} == {"entries": [], "last": 3}
    sock = Socket(served, "synthetic")
    assert sock.command("subscribe", since=sock.hello()["result"]["version"], session="ROOT/1")["ok"]
    threading.Timer(0.3, lambda: app.wire.append("ROOT/1", "ROOT/1:2", "message", "user", "orchestrator", "again")).start()
    event = sock.next_event(5)
    assert (event["event"], event["session"], [entry["n"] for entry in event["entries"]]) == ("wire", "ROOT/1", [4])
    _, _, body = get(base, "/api/synthetic/wire/ROOT/1?after=3", token)
    assert json.loads(body)["entries"] == event["entries"] and json.loads(body)["last"] == 4  # the event carries what the read gives
    # a log of the earlier per-item layout is read as the item's legacy log
    (app.wire.folder / "ROOT.jsonl").write_text(json.dumps({"n": 1, "at": 1.0, "turn": "ROOT:1", "kind": "message", "payload": "before"}) + "\n")
    _, _, body = get(base, "/api/synthetic/wire/ROOT/legacy", token)
    assert [entry["payload"] for entry in json.loads(body)["entries"]] == ["before"] and app.chats_snapshot()["legacy"] == ["ROOT"]

    # the blob by its digest, as JSON by its type; an unknown or malformed digest is 404
    status, kind, data = get(base, f"/api/synthetic/wire/blob/{reference['blob']}", token)
    assert status == 200 and kind.startswith("application/json") and json.loads(data)["json"] == {"text": big}
    assert hashlib.sha256(json.dumps({"text": big}).encode()).hexdigest() == reference["blob"]
    assert refused(base, "/api/synthetic/wire/blob/" + "0" * 64, token) == 404
    assert refused(base, "/api/synthetic/wire/blob/not-a-digest", token) == 404

    # the session token alone opens them
    for path in ("/api/synthetic/wire/ROOT/1", f"/api/synthetic/wire/blob/{reference['blob']}"):
        assert refused(base, path, None) == 401
        assert refused(base, path, "forged") == 401
