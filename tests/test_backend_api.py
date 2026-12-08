# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin backend API: the transport the server's components plug into -- the component socket with its hello and its commands
answered under their ids, the socket bound and the ping, the subscription from a version, the slow reader's snapshot and the upload --
[ASSASSIN-BACKEND-API], exercised through a `probe` component the tests register -- and the snapshots of the four components
[ASSASSIN-BACKEND-API-SNAPSHOT]."""

import json
import sys
import time
import urllib.error
import urllib.request

import pytest

import assassin_ui
import backend_api
import syngatelib
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests
from wsclient import Socket


def admitted(server, component):
    """A socket of `component` the server kept open, else None once it closed it at once (its close code then read)."""
    sock = Socket(server, component)
    try:
        sock.message(timeout=0.3)
    except TimeoutError:
        return sock
    sock.close()
    return None


@pytest.mark.syngate("ASSASSIN-BACKEND-API-SOCKET")
def test_a_component_socket_closes_without_the_token_first_then_answers_every_command_once_under_its_id(server):
    base, app = server

    def refuse(context, message):
        raise assassin_ui.ApiError(409, "taken", current=3)
    app.hub.register("probe", commands={"echo": lambda context, message: {"text": message["text"]}, "refuse": refuse,
                                        "crash": lambda context, message: 1 / 0})
    for first in ({"op": "echo", "id": 1, "text": "hi"}, {"op": "hello", "id": 1, "token": "forged"}, {"op": "hello", "id": 1}):
        sock = Socket(server, "probe")
        assert sock.status == 101
        sock.send(first)
        assert sock.closed() == 1008
        sock.close()
    assert Socket(server, "probe", host="evil.example").status == 403  # the loopback fence stands for the sockets too
    assert Socket(server, "probe", origin="https://evil.example").status == 403

    sock = Socket(server, "probe")
    assert sock.hello() == {"re": 0, "ok": True, "result": {"boot": app.boot, "version": 0}}
    for rid, op in enumerate(["echo", "refuse", "missing", "crash", "echo"], 10):
        sock.send({"op": op, "id": rid, "text": f"t{rid}"})
    sock.send({"op": "echo", "text": "no id"})
    assert [sock.message() for _ in range(6)] == [
        {"re": 10, "ok": True, "result": {"text": "t10"}},
        {"re": 11, "ok": False, "error": "taken", "status": 409, "current": 3},
        {"re": 12, "ok": False, "error": "no command 'missing' on the probe socket", "status": 404},
        {"re": 13, "ok": False, "error": "ZeroDivisionError: division by zero", "status": 500},
        {"re": 14, "ok": True, "result": {"text": "t14"}},
        {"re": None, "ok": False, "error": "a command carries an id", "status": 400}]
    with pytest.raises(TimeoutError):
        sock.message(timeout=0.3)  # each answered once: nothing more comes
    assert sock.command("echo", text="again")["result"] == {"text": "again"}


@pytest.mark.syngate("ASSASSIN-BACKEND-API-SOCKET-LIMIT")
def test_a_component_socket_beyond_the_bound_is_closed_with_1013_and_one_leaving_a_ping_unanswered_is_closed(server, monkeypatch):
    base, app = server
    monkeypatch.setattr(backend_api, "MAX_SOCKETS", 2)
    for name in ("probe", "other"):
        app.hub.register(name, commands={"echo": lambda context, message: {"text": message["text"]}})
    held = [Socket(server, "probe") for _ in range(2)]
    assert all(sock.hello()["ok"] for sock in held)
    extra = Socket(server, "probe")
    assert extra.status == 101 and extra.closed() == 1013
    assert Socket(server, "other").hello()["ok"]  # the bound is a component's own
    held.pop().close()
    deadline = time.monotonic() + 5
    while (again := admitted(server, "probe")) is None:  # the slot is free once the server saw its socket go
        assert time.monotonic() < deadline
    assert again.hello()["ok"]

    monkeypatch.setattr(backend_api, "PING_INTERVAL", 0.1)
    monkeypatch.setattr(backend_api, "PING_TIMEOUT", 0.4)
    deaf, live = Socket(server, "other", pong=False), Socket(server, "other")
    assert deaf.hello()["ok"] and live.hello()["ok"]
    started = time.monotonic()
    while time.monotonic() - started < 1.5:  # the live socket answers its pings while it talks
        assert live.command("echo", text="beat")["ok"]
        time.sleep(0.05)
    assert deaf.closed(timeout=1) == 1001
    assert live.command("echo", text="still here")["result"] == {"text": "still here"}


@pytest.mark.syngate("ASSASSIN-BACKEND-API-SUBSCRIBE")
def test_a_subscription_sends_the_events_after_the_version_held_or_a_snapshot_when_no_longer_kept_then_every_new_one(server, monkeypatch):
    base, app = server
    monkeypatch.setattr(backend_api, "EVENTS_KEPT", 3)
    items = []
    app.hub.register("probe", routes={"items": lambda context, query: {"items": list(items)}},
                     snapshot=lambda context, args: {"items": [item for item in items if item["session"] == args.get("session", item["session"])]})

    def publish(session, text):
        items.append({"session": session, "text": text})
        return app.hub.publish("probe", "item", {"text": text}, session=session)
    publish("a", "one")
    held = call(base, app, "/api/probe/items")[1]
    assert held == {"items": [{"session": "a", "text": "one"}], "version": 1}
    publish("a", "two")
    publish("b", "three")
    sock = Socket(server, "probe")
    sock.hello()
    assert sock.command("subscribe", since=held["version"]) == {"re": 1, "ok": True, "result": {"version": 3}}
    assert sock.next_event() == {"event": "item", "version": 2, "session": "a", "text": "two"}
    assert sock.next_event() == {"event": "item", "version": 3, "session": "b", "text": "three"}
    publish("b", "four")
    assert sock.next_event() == {"event": "item", "version": 4, "session": "b", "text": "four"}

    narrowed = Socket(server, "probe")
    narrowed.hello()
    assert narrowed.command("subscribe", since=2, session="b")["ok"]  # narrowed by the component's arguments
    assert [narrowed.next_event()["version"] for _ in range(2)] == [3, 4]
    publish("a", "five")
    publish("b", "six")
    assert narrowed.next_event() == {"event": "item", "version": 6, "session": "b", "text": "six"}

    late = Socket(server, "probe")
    late.hello()
    assert late.command("subscribe", since=1, session="a")["result"] == {"version": 6}  # 2 and 3 are no longer kept
    assert late.next_event() == {"event": "snapshot", "version": 6, "session": "a",
                                 "items": [{"session": "a", "text": text} for text in ("one", "two", "five")]}
    publish("a", "seven")
    assert late.next_event() == {"event": "item", "version": 7, "session": "a", "text": "seven"}
    with pytest.raises(TimeoutError):
        late.next_event(timeout=0.3)

    assert narrowed.command("unsubscribe", session="b")["ok"]
    publish("b", "eight")
    with pytest.raises(TimeoutError):
        narrowed.next_event(timeout=0.3)
    assert [sock.next_event()["version"] for _ in range(4)] == [5, 6, 7, 8]


@pytest.mark.syngate("ASSASSIN-BACKEND-API-SLOW-READER")
def test_a_socket_overflowing_its_send_queue_gets_one_snapshot_event_in_place_of_the_events_dropped(server, monkeypatch):
    base, app = server
    monkeypatch.setattr(backend_api, "SEND_QUEUE", 4)
    monkeypatch.setattr(backend_api, "EVENTS_KEPT", 8)
    count = [0]
    app.hub.register("probe", snapshot=lambda context, args: {"count": count[0]})
    sock = Socket(server, "probe", rcvbuf=4096)  # a tab reading nothing while the server publishes megabytes
    sock.hello()
    assert sock.command("subscribe", since=0)["ok"]
    bulk = "x" * 65536
    for _ in range(400):
        count[0] += 1
        app.hub.publish("probe", "bulk", {"count": count[0], "bulk": bulk})
    heard = [sock.next_event()]
    while heard[-1]["version"] < 400:
        heard.append(sock.next_event())
    assert len(heard) < 400 and any(message["event"] == "snapshot" for message in heard)
    for before, message in zip([{"version": 0}, *heard], heard):  # a gap is only ever where one snapshot stands in for the events dropped
        assert message["version"] == before["version"] + 1 or message["event"] == "snapshot"
    assert all(message == {"event": "snapshot", "version": message["version"], "count": message["version"]}
               for message in heard if message["event"] == "snapshot")
    count[0] += 1
    app.hub.publish("probe", "bulk", {"count": count[0]})
    assert sock.next_event() == {"event": "bulk", "version": 401, "count": 401}


@pytest.mark.syngate("ASSASSIN-BACKEND-API-UPLOAD")
def test_an_upload_is_kept_under_a_short_lived_handle_a_socket_command_names_instead_of_the_content(server, monkeypatch):
    base, app = server
    app.hub.register("probe", commands={"save": lambda context, message: {"saved": context.hub.take_upload(message["handle"]).decode()}})

    def upload(content, token=True):
        request = urllib.request.Request(base + "/api/upload", data=content, method="POST")
        if token:
            request.add_header("X-Assassin-Token", app.token)
        with urllib.request.urlopen(request) as response:
            return json.loads(response.read())
    with pytest.raises(urllib.error.HTTPError) as denied:
        upload(b"# Notes", token=False)
    assert denied.value.code == 401
    denied.value.close()
    content = "# Notes\n" + "a line of the new file\n" * 60_000
    assert len(content) > backend_api.MESSAGE_LIMIT  # too large to go up as one socket message
    handle = upload(content.encode())["handle"]
    sock = Socket(server, "probe")
    sock.hello()
    assert sock.command("save", handle=handle) == {"re": 1, "ok": True, "result": {"saved": content}}
    assert sock.command("save", handle=handle)["status"] == 404  # taken once

    monkeypatch.setattr(backend_api, "UPLOAD_TTL", 0.2)
    handle = upload(b"# Brief")["handle"]
    time.sleep(0.4)
    assert sock.command("save", handle=handle)["status"] == 404  # expired


@pytest.mark.syngate("ASSASSIN-BACKEND-API-SNAPSHOT")
def test_every_snapshot_of_the_four_components_is_served_under_its_prefix_stamped_with_its_components_version(server, tmp_path):
    base, app = server
    syngatelib.edit_item(syngatelib.load_tree(app.syngate_dir)[0], "LEAF-001", {"sources": ["GUIDE.md"]})
    (app.root / "GUIDE.md").write_text("# Guide\n")
    app.update_chat("LEAF-001", {"model": "model-a"})  # a session, its wire log holding a blob
    app.wire.append("LEAF-001/1", "LEAF-001/1:1", "dispatch", "orchestrator", "connection x", {"text": "x" * (app.wire.limit + 1)})
    blob = app.wire_entries("LEAF-001/1")["entries"][0]["payload"]["blob"]
    job = app.jobs.start([sys.executable, "-c", "print('one')"], cwd=tmp_path)
    list(job.stream())
    for count, name in enumerate(("frontend", "syngate", "synthetic", "runtime"), 1):  # the versions set apart, so each read shows whose it carries
        for _ in range(10 * count):
            app.hub.publish(name, "probe")
    reads = {"frontend": ["status"], "syngate": ["tree", "file?uid=LEAF-001&path=GUIDE.md"],
             "synthetic": ["chats", "chat/LEAF-001/1", "services", "wire/LEAF-001/1?after=0", f"wire/blob/{blob}"], "runtime": [f"job/{job.id}"]}
    versions = {name: app.hub.version(name) for name in reads}
    assert len(set(versions.values())) == 4
    for name, paths in reads.items():
        for path in paths:
            status, snapshot = call(base, app, f"/api/{name}/{path}")
            assert status == 200 and snapshot["version"] == versions[name] == app.hub.version(name), (name, path)
    with pytest.raises(urllib.error.HTTPError) as unknown:
        call(base, app, "/api/runtime/jobs")
    assert unknown.value.code == 404  # a path no route of the component names
