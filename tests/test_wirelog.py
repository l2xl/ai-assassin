# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-ENTRY, -STORE, -BLOB, -REDACT, -HARMLESS: the wire log recorder, its entries, store, blobs, redaction and harmless failure."""

import json
import threading

import pytest

import assassin_ui
import wirelog
from ai_scratcher import filelib, greplib
from test_assassin_ui import app  # noqa: F401 -- the app fixture
from test_grep import at_hand

ITEM, TURN = "ITEM/1", "ITEM/1:1"  # a session of the item ITEM by its address, and its first turn


@pytest.mark.syngate("SYNTHETIC-WIRE-ENTRY")
def test_an_entry_is_numbered_in_its_session_and_holds_time_turn_kind_origin_target_payload_and_the_request_it_answers(tmp_path):
    log = wirelog.store(tmp_path)
    with wirelog.bind(log, ITEM, "ITEM/1:3"):
        asked = wirelog.record("request", "connection api", "POST https://x/v1/chat/completions", {"model": "m"})
        part = wirelog.record("chunk", "POST https://x/v1/chat/completions", "connection api", ["data: {}"], answers=asked)
        answered = []
        thread = threading.Thread(target=wirelog.carry(lambda: answered.append(wirelog.record("response", "x", "connection api", {"status": 200}, answers=asked))))
        thread.start()
        thread.join()
        failed = wirelog.failure("orchestrator parse", "no JSON", answers=asked, payload="garbage")
    with wirelog.bind(log, "ITEM/2", "ITEM/2:1"):  # another session of the same item numbers its own entries
        other = wirelog.record("message", "user", "orchestrator", "hello", answers=99)
    with wirelog.bind(log, "explore/7", "explore/7:1"):  # and so does an off-context one
        off = wirelog.record("message", "user", "orchestrator", "where?")
    assert (asked, part, answered, failed, other, off) == (1, 2, [3], 4, 1, 1)
    entries = log.entries(ITEM)
    assert [entry["n"] for entry in entries] == [1, 2, 3, 4]
    first = entries[0]
    assert set(first) == {"n", "at", "turn", "kind", "origin", "target", "answers", "stage", "payload"}
    assert first["turn"] == "ITEM/1:3" and first["kind"] == "request" and first["origin"] == "connection api" and first["payload"] == {"model": "m"}
    assert isinstance(first["at"], float) and first["answers"] is None
    assert [entry["answers"] for entry in entries[1:]] == [1, 1, 1]
    assert entries[3]["kind"] == "failure" and entries[3]["stage"] == "orchestrator parse" and entries[3]["payload"] == {"message": "no JSON", "received": "garbage"}
    assert log.entries("ITEM/2")[0]["answers"] is None and log.entries("ITEM/2")[0]["turn"] == "ITEM/2:1"  # a message answers nothing
    assert log.entries("explore/7")[0]["turn"] == "explore/7:1"
    assert log.entries(ITEM, after=2) == entries[2:]
    assert wirelog.record("request", "a", "b") is None  # no binding, nothing recorded
    with wirelog.bind(log, ITEM, "ITEM/1:3"):
        assert wirelog.record("gossip", "a", "b") is None
    assert log.last(ITEM) == 4


@pytest.mark.syngate("SYNTHETIC-WIRE-STORE", "file")
def test_the_store_keeps_each_session_in_a_file_beside_the_tree_written_as_it_happens_read_in_order_moved_on_rename_and_dropped_with_it(tmp_path):
    log = wirelog.store(tmp_path)
    log.append(ITEM, TURN, "message", "user", "orchestrator", "one")
    path = tmp_path / wirelog.WIRE_DIR / "ITEM" / "1.jsonl"
    assert path.read_text().count("\n") == 1  # on disk at once, no write pending
    assert not (tmp_path / "assassin_chats.json").exists()
    log.append(ITEM, TURN, "reply", "orchestrator", "user", "two")
    restarted = wirelog.store(tmp_path)  # a new server run reads back what was recorded and numbers on
    assert [entry["payload"] for entry in restarted.entries(ITEM)] == ["one", "two"]
    with open(path, "a") as out:
        out.write('{"n": 3, "at": 1, "tu')  # a crash in the middle of a line
    torn = wirelog.store(tmp_path)
    assert [entry["n"] for entry in torn.entries(ITEM)] == [1, 2]
    assert torn.append(ITEM, "ITEM/1:2", "message", "user", "orchestrator", "three") == 3
    assert [entry["payload"] for entry in torn.entries(ITEM)] == ["one", "two", "three"]
    assert torn.append("ITEM/2", "ITEM/2:1", "message", "user", "orchestrator", "apart") == 1  # another session of the item: a file of its own
    assert (path.parent / "2.jsonl").exists() and torn.sessions("ITEM") == ["ITEM/1", "ITEM/2"] and torn.last(ITEM) == 3
    # a file of the earlier per-item layout is the item's legacy log: read, listed, never appended to
    legacy = tmp_path / wirelog.WIRE_DIR / "ITEM.jsonl"
    legacy.write_text(json.dumps({"n": 1, "at": 1.0, "turn": "ITEM:1", "kind": "message", "payload": "before"}) + "\n")
    assert [entry["payload"] for entry in torn.entries("ITEM/legacy")] == ["before"] and torn.legacy() == ["ITEM"]
    assert torn.sessions("ITEM") == ["ITEM/1", "ITEM/2", "ITEM/legacy"]
    assert torn.append("ITEM/legacy", "ITEM:2", "message", "user", "orchestrator", "more") is None and legacy.read_text().count("\n") == 1
    assert torn.append("ITEM", "ITEM:2", "message", "user", "orchestrator", "more") is None  # a bare UID addresses no session
    torn.rename("ITEM", "RENAMED")  # the files of the item's sessions move with it
    assert not path.exists() and not legacy.exists() and torn.entries(ITEM) == []
    assert torn.sessions("RENAMED") == ["RENAMED/1", "RENAMED/2", "RENAMED/legacy"]
    assert torn.append("RENAMED/1", "RENAMED/1:3", "message", "user", "orchestrator", "four") == 4
    torn.drop("RENAMED/2")  # a session erased: its file alone
    assert torn.sessions("RENAMED") == ["RENAMED/1", "RENAMED/legacy"] and torn.last("RENAMED/1") == 4
    torn.drop("RENAMED")  # the item removed: every file of it
    assert torn.sessions("RENAMED") == [] and torn.last("RENAMED/1") == 0 and torn.legacy() == []


@pytest.mark.syngate("SYNTHETIC-WIRE-STORE", "reach")
@pytest.mark.parametrize("program", list(greplib.PROGRAMS))
def test_the_store_is_out_of_reach_of_the_files_and_grep_tools_and_of_git(tmp_path, program):
    log = wirelog.store(tmp_path)
    log.append(ITEM, TURN, "request", "connection api", "POST u", "needle " + "x" * 5000)
    log.append(ITEM, TURN, "message", "user", "orchestrator", "needle")
    (tmp_path / "a.py").write_text("needle\n")
    secret, wire = assassin_ui.UNREADABLE, wirelog.WIRE_DIR
    assert wire in secret
    assert filelib.listing(tmp_path, depth=5, secret=secret) == "a.py  7"
    for rel in (wire, f"{wire}/ITEM/1.jsonl", f"{wire}/ITEM", f"{wire}/{wirelog.BLOBS}", f"./{wire}/ITEM/1.jsonl"):
        with pytest.raises(filelib.refused, match="not readable"):
            filelib.read(tmp_path, rel, secret=secret)
        with pytest.raises(filelib.refused):
            filelib.listing(tmp_path, rel, secret=secret)
        with pytest.raises(greplib.refused):
            greplib.guard(tmp_path, f"needle {rel}", program, secret)
    assert (tmp_path / wire / wirelog.IGNORE).read_text() == "*\n"  # git ignores it in every project
    if not at_hand(program):
        pytest.skip(f"no {program} on this machine")
    if program == "git":
        for args in (["init", "-q"], ["add", "-A"]):
            assassin_ui.subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
        status = assassin_ui.subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=tmp_path, capture_output=True, text=True).stdout
        assert status.split() == ["A", "a.py"]  # nothing of the wire log is untracked or staged
    widened = {"rg": "--hidden --no-ignore -uuu -g '*' -g 'assassin_wire/**' needle", "gnu": "--include=* -a needle", "git": "--untracked needle"}[program]
    found = greplib.run(tmp_path, greplib.guard(tmp_path, widened, program, secret))
    assert found.startswith("exit 0") and "a.py" in found and wire not in found


@pytest.mark.syngate("SYNTHETIC-WIRE-BLOB")
def test_a_payload_past_the_limit_is_kept_once_by_its_digest_and_referenced_by_every_entry_holding_it(tmp_path):
    log = wirelog.store(tmp_path, limit=100)
    seed = {"messages": [{"role": "system", "content": "x" * 5000}]}
    for session in ("A/1", "A/1", "B/1"):
        log.append(session, f"{session}:1", "request", "connection api", "POST u", seed)
    log.append("A/1", "A/1:1", "chunk", "u", "connection api", ["data: " + "y" * 200], answers=1)
    log.append("A/1", "A/1:1", "response", "u", "connection api", {"status": 200}, answers=1)
    blobs = sorted((tmp_path / wirelog.WIRE_DIR / wirelog.BLOBS).iterdir())
    assert len(blobs) == 2
    held = [entry["payload"] for entry in log.entries("A/1")[:2] + log.entries("B/1")]
    assert held[0] == held[1] == held[2] and held[0]["type"] == "json" and held[0]["size"] == len(json.dumps(seed).encode())
    assert log.payload(log.entries("B/1")[0]) == seed
    assert log.payload(log.entries("A/1")[2]) == ["data: " + "y" * 200]
    assert log.entries("A/1")[3]["payload"] == {"status": 200}  # below the limit it stays inline
    assert log.blob(held[0]["blob"]) == json.dumps(seed).encode() and log.blob("0" * 64) is None and log.blob("../x") is None
    log.drop("A/1")
    assert [blob.name for blob in (tmp_path / wirelog.WIRE_DIR / wirelog.BLOBS).iterdir()] == [held[0]["blob"]]  # B still holds the seed


@pytest.mark.syngate("SYNTHETIC-WIRE-REDACT")
def test_keys_tokens_and_authorization_headers_stand_as_redacted_the_exchange_otherwise_unchanged(tmp_path):
    key = "sk-live-0123456789abcdef"
    log = wirelog.store(tmp_path, limit=200, secrets=lambda: [key])
    body = {"headers": {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "x-api-key": "other"},
            "pairs": [["Proxy-Authorization", "Basic abc"], ["Accept", "text/event-stream"]],
            "config": {"api_key": "k", "api_key_env": "MIXROUTE_KEY", "max_tokens": 32000},
            "usage": {"prompt_tokens": 5, "completion_tokens": 2},
            "text": f"curl -H 'Authorization: Bearer abc.def' with {key} inside", "long": "z" * 300 + key}
    log.append(ITEM, TURN, "request", f"connection {key}", "POST u", body)
    entry = log.entries(ITEM)[0]
    seen = log.payload(entry)
    assert seen["headers"] == {"Authorization": "redacted", "Content-Type": "application/json", "x-api-key": "redacted"}
    assert seen["pairs"] == [["Proxy-Authorization", "redacted"], ["Accept", "text/event-stream"]]
    assert seen["config"] == {"api_key": "redacted", "api_key_env": "MIXROUTE_KEY", "max_tokens": 32000}
    assert seen["usage"] == {"prompt_tokens": 5, "completion_tokens": 2}
    assert seen["text"] == "curl -H 'Authorization: Bearer redacted' with redacted inside"
    assert seen["long"] == "z" * 300 + "redacted" and entry["origin"] == "connection redacted"
    on_disk = b"".join(path.read_bytes() for path in (tmp_path / wirelog.WIRE_DIR).rglob("*") if path.is_file())
    assert key.encode() not in on_disk and b"abc.def" not in on_disk  # blob included
    assert wirelog.redact(["Accept", "x"]) == ["Accept", "x"] and wirelog.redact(7) == 7


@pytest.mark.syngate("SYNTHETIC-WIRE-HARMLESS")
def test_a_wire_log_that_cannot_be_written_is_reported_on_the_error_output_and_never_raises(tmp_path, capsys):
    (tmp_path / wirelog.WIRE_DIR).write_text("a file where the folder should be")
    log = wirelog.store(tmp_path)
    with wirelog.bind(log, ITEM, TURN):
        assert wirelog.record("request", "a", "b", {"x": 1}) is None
        assert wirelog.record("request", "a", "b", {"x": 2}) is None
        assert wirelog.failure("connection api", "refused") is None
    err = capsys.readouterr().err
    assert err.count("wire log of ITEM/1 not written") == 1  # told once per session and cause
    (tmp_path / wirelog.WIRE_DIR).unlink()
    assert log.append(ITEM, TURN, "request", "a", "b") == 1  # writes again once it can
    (tmp_path / wirelog.WIRE_DIR / "ITEM" / "1.jsonl").unlink()
    (tmp_path / wirelog.WIRE_DIR / "ITEM" / "1.jsonl").mkdir()
    assert log.append(ITEM, TURN, "request", "a", "b") is None
    assert "wire log of ITEM/1 not written" in capsys.readouterr().err  # told again after the write that succeeded

    def broken(uid, err):
        raise RuntimeError("the reporter itself fails")
    silent = wirelog.store(tmp_path / "elsewhere", secrets=lambda: 1 / 0, report=broken)
    with wirelog.bind(silent, ITEM, TURN):
        assert wirelog.record("request", "a", "b", object()) is None
    with wirelog.bind(object(), ITEM, TURN):  # not even a store
        assert wirelog.record("request", "a", "b") is None
    sent = {"model": "m", "messages": [1]}
    with wirelog.bind(wirelog.store(tmp_path / "ok", limit=1), ITEM, TURN):
        wirelog.record("request", "a", "b", sent)
    assert sent == {"model": "m", "messages": [1]}  # the exchange's own payload is never touched


class Posted:
    """An API connection named `name` whose server answers `answer` to every post."""
    models, efforts, modes = ("m",), (), {}

    def __init__(self, name, answer):
        self.name, self.answer = name, answer

    def read_config(self):
        return {}

    def base_url(self, config):
        return "http://127.0.0.1:1/v1"

    def api_key(self, config):
        return None

    def auth(self, key):
        return {}

    def open(self, request, timeout, config):
        import io
        return io.BytesIO(json.dumps(self.answer).encode())

    def dispatch(self, context, text, model=None, effort=None, agent=None, **rest):
        return self.answer, None


@pytest.mark.syngate("SYNTHETIC-WIRE-SERVICE")
def test_a_service_exchange_is_recorded_with_its_role_locator_request_and_raw_result_an_embedding_as_count_and_dimension(tmp_path):
    import services
    import synthetic
    log = wirelog.store(tmp_path)
    vectors = {"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}, {"index": 1, "embedding": [0.4, 0.5, 0.6]}]}
    scores = {"results": [{"index": 0, "relevance_score": 0.9}]}
    judge = synthetic.prompt("prune", "agent", "", False, "# Prune\n", schema={"type": "object"})
    worker = synthetic.prompt("worker", "agent", "", False, "# Worker\n")
    with wirelog.bind(log, ITEM, "ITEM/1:2"):
        assert services.embedder(Posted("local", vectors), "bge-m3")(["a", "b"]) == [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]]
        assert services.reranker(Posted("local", scores), "rr")("q", ["d"]) == [0.9]
        assert synthetic.verdict({"api": Posted("api", '{"keep": true}')}, judge, "data", "api", "m", library={}) == {"keep": True}
        answer, _ = synthetic.query({"api": Posted("api", "done")}, {"ITEM": None}, "ITEM", "go", "api", "m", None, agent=worker, library={})
    assert answer == "done"
    entries = log.entries(ITEM)
    assert [(entry["kind"], entry["origin"], entry["target"]) for entry in entries] == [
        ("request", "service embed", "embed → local/bge-m3"), ("response", "embed → local/bge-m3", "service embed"),
        ("request", "service rerank", "rerank → local/rr"), ("response", "rerank → local/rr", "service rerank"),
        ("request", "agent prune", "agents.prune → api/m"), ("response", "agents.prune → api/m", "agent prune"),
        ("request", "agent worker", "agents.worker → api/m"), ("response", "agents.worker → api/m", "agent worker")]
    assert all(entry["turn"] == "ITEM/1:2" for entry in entries)
    assert [entry["answers"] for entry in entries[1::2]] == [entry["n"] for entry in entries[0::2]]
    assert entries[0]["payload"]["body"] == {"model": "bge-m3", "count": 2, "input": ["a", "b"]}
    assert entries[1]["payload"] == {"count": 2, "dimension": 3}  # the vectors never
    assert entries[2]["payload"] == {"url": "POST http://127.0.0.1:1/v1/rerank", "body": {"model": "rr", "query": "q", "documents": ["d"]}}
    assert entries[3]["payload"] == scores
    assert entries[4]["payload"]["system"] == "# Prune\n" and entries[4]["payload"]["text"] == "````\ndata\n````"
    assert entries[5]["payload"] == '{"keep": true}'  # raw, before parsing
    assert entries[6]["payload"]["system"].startswith("# Worker\n") and entries[6]["payload"]["text"] == "go"
    assert entries[7]["payload"] == {"answer": "done", "session": None}
    services.embedder(Posted("local", vectors), "bge-m3")(["c"])  # no binding: the exchange is no chat's
    assert log.last(ITEM) == 8


@pytest.mark.syngate("SYNTHETIC-WIRE-STORE", "follow")
def test_the_log_follows_its_session_through_a_rename_the_running_turn_s_entries_included_and_goes_with_the_item_its_blobs_swept(app, tmp_path):
    from test_assassin_ui_api import SETUP, Scripted, calls
    app.connectors = {"echo": Scripted(calls({"tool": "rename", "uid": "@", "new_uid": "LEAF-NEW"}), {"kind": "text", "text": "renamed"})}
    old = app.wire.path("LEAF-001/1")
    key = app.start_turn({**SETUP, "uid": "LEAF-001", "text": "Rename yourself.", "modes": ["tree"]})["turn"]
    outcome = app.turn_snapshot(key, wait=10)
    assert key == "LEAF-001/1:1" and outcome["reply"] == "renamed" and "LEAF-NEW/1" in app.chats and "LEAF-001/1" not in app.chats
    assert not old.exists() and app.wire.entries("LEAF-001/1") == []  # nothing of the turn left behind, nor written after the move
    entries = app.wire.entries("LEAF-NEW/1")
    assert [entry["kind"] for entry in entries if entry["kind"] in ("message", "reply")] == ["message", "reply"]
    assert [entry["n"] for entry in entries] == list(range(1, len(entries) + 1))
    assert entries[-1]["turn"] == app.chats["LEAF-NEW"].turn.id == "LEAF-NEW/1:1"  # the turn's address follows too
    blobs = app.wire.folder / wirelog.BLOBS
    held = {entry["payload"]["blob"] for entry in entries if wirelog.is_blob(entry.get("payload"))}
    assert held and held <= {blob.name for blob in blobs.iterdir()}  # the seed context of the dispatch is a blob
    app.delete_item("LEAF-NEW")
    assert "LEAF-NEW" not in app.chats and "LEAF-NEW/1" not in app.chats and not app.wire.path("LEAF-NEW/1").exists()
    assert not (held & {blob.name for blob in blobs.iterdir()})  # no remaining log names them
    with wirelog.bind(app.wire, lambda: "LEAF-NEW/1" if "LEAF-NEW/1" in app.chats else None, "LEAF-NEW/1:9"):
        assert wirelog.record("reply", "orchestrator", "user", "late") is None  # a turn of a dropped session records nothing more
    assert not app.wire.path("LEAF-NEW/1").exists()
    swept_and_raced(tmp_path / "raced")


def swept_and_raced(root):
    """A sweep spares the blob of an append in flight, and a rename racing a running turn writes each of its entries wholly before or after the move."""
    log = wirelog.store(root, limit=10)
    log.append("A/1", "A/1:1", "request", "x", "y", "z" * 100)
    flying = log.kept("w" * 100)  # its blob written, its entry not yet
    orphan = log.folder / wirelog.BLOBS / ("0" * 64)
    orphan.write_bytes(b"orphan")
    log.sweep()
    assert log.blob(flying["blob"]) is not None and not orphan.exists() and len(list(orphan.parent.iterdir())) == 2
    log.settled(flying)
    log.sweep()
    assert log.blob(flying["blob"]) is None
    chat = {"uid": "A"}
    stop, written = threading.Event(), []

    def turn():
        with wirelog.bind(log, lambda: f"{chat['uid']}/1", lambda: f"{chat['uid']}/1:1"):
            while not stop.is_set():
                written.append(wirelog.record("chunk", "x", "y", ["line"]))
    thread = threading.Thread(target=turn)
    thread.start()
    log.rename("A", "B", then=lambda: chat.update(uid="B"))
    stop.set()
    thread.join()
    assert not log.path("A/1").exists() and None not in written
    assert [entry["n"] for entry in log.entries("B/1")] == list(range(1, len(written) + 2))
