# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-TURN-PATH: the Orchestrator's part of the wire log -- a turn's message, decisions, dispatches, answers and reply, in order."""

import pytest

import assassin_ui
import synthetic
from ai_scratcher import pruning
import wirelog
from test_assassin_ui import app  # noqa: F401 -- the app fixture
from test_assassin_ui_api import SETUP, Scripted, calls


def turn_of(app, uid, text):
    key = app.start_turn({**SETUP, "uid": uid, "text": text})["turn"]
    outcome = app.turn_snapshot(key, wait=10)
    assert not outcome["running"], outcome
    return key, outcome


def path_of(app, uid, kinds=("message", "decision", "dispatch", "answer", "reply")):
    return [entry for entry in app.wire.entries(app.chats[uid].address) if entry["kind"] in kinds]  # `uid`: an address, or an item's UID for its live session


@pytest.mark.syngate("SYNTHETIC-WIRE-TURN-PATH", "order")
def test_a_turn_runs_in_the_wire_log_from_its_message_through_its_decisions_dispatches_and_raw_answers_to_its_reply(app):
    app.write_settings("orchestrator", {"rounds": 1})  # the second round is the closing one: a decision of the Orchestrator
    app.connectors = {"echo": Scripted(calls({"tool": "query", "uid": "@"}), {"kind": "text", "text": "closed"})}
    key, outcome = turn_of(app, "LEAF-001", "Look at yourself.")
    entries = [entry for entry in path_of(app, "LEAF-001") if not (entry["kind"] == "decision" and "match" in entry["payload"])]
    assert [entry["kind"] for entry in entries] == ["message", "dispatch", "answer", "decision", "dispatch", "answer", "reply"]
    assert {entry["turn"] for entry in entries} == {key}
    assert [entry["n"] for entry in entries] == sorted(entry["n"] for entry in entries)
    message, first, answered, closing, _, last, reply = (app.wire.payload(entry) for entry in entries)
    assert entries[0]["origin"] == "user" and message["text"] == "Look at yourself."
    assert entries[1]["target"] == "connection echo" and "It shall leaf." in first["system"] and first["text"].endswith("Look at yourself.")
    assert (first["model"], first["effort"], first["session"]) == ("model-a", "low", None)
    assert answered == {"reply": calls({"tool": "query", "uid": "@"}), "session": "session-1"}  # raw, before it is parsed
    assert closing == {"closing": "fuse", "rounds": 1}
    assert last["reply"] == {"kind": "text", "text": "closed"}
    assert entries[-1]["origin"] == "orchestrator" and entries[-1]["target"] == "user" and reply["reply"] == outcome["reply"]


@pytest.mark.syngate("SYNTHETIC-WIRE-TURN-PATH", "delegated")
def test_an_error_closes_the_turn_path_and_a_delegated_turn_runs_its_own_path_in_its_own_chat_sent_by_its_parent(app):
    app.connectors = {"echo": Scripted(calls({"tool": "agent", "uid": "LEAF-001"}), {"kind": "text", "text": "child done"},
                                        {"kind": "text", "text": "parent done"})}
    parent, _ = turn_of(app, "ROOT", "Delegate it.")
    assert "LEAF-001" not in app.chats  # the delegated session is a session of its own, never the item's live one
    child = app.chats["LEAF-001/1"].turn.id
    child_path = path_of(app, "LEAF-001/1", ("message", "dispatch", "answer", "reply"))
    assert [entry["kind"] for entry in child_path] == ["message", "dispatch", "answer", "reply"]
    assert child_path[0]["origin"] == parent and child_path[-1]["target"] == parent and {entry["turn"] for entry in child_path} == {child}
    assert [entry["kind"] for entry in path_of(app, "ROOT", ("message", "dispatch", "answer", "reply"))] == \
        ["message", "dispatch", "answer", "dispatch", "answer", "reply"]
    app.connectors = {"echo": Scripted(synthetic.connection_error("the service is down"))}
    failed, outcome = turn_of(app, "ROOT", "Again.")
    closing = path_of(app, "ROOT")[-1]
    assert closing["kind"] == "reply" and closing["turn"] == failed and app.wire.payload(closing)["error"] == outcome["error"]


@pytest.mark.syngate("SYNTHETIC-WIRE-TURN-PATH", "thread")
def test_a_thread_the_turn_starts_records_under_the_turns_binding(app, monkeypatch):
    heard = []

    def verdict(name, data):
        heard.append(wirelog.record("request", "orchestrator", f"agent {name}", data))
        return {"texts": []}
    monkeypatch.setattr(synthetic, "agent_locator", lambda section, name: {"connection": "echo", "model": "model-a"} if name == pruning.AGENT else None)
    monkeypatch.setattr(app, "run_verdict", verdict)
    app.connectors = {"echo": Scripted({"kind": "text", "text": "a reply worth judging"})}
    key, _ = turn_of(app, "LEAF-001", "Say something.")
    app.chats["LEAF-001"].turn.pruning.join(10)
    assert heard and heard[0] is not None
    judged = next(entry for entry in app.wire.entries("LEAF-001/1") if entry["n"] == heard[0])
    assert judged["turn"] == key and judged["target"] == "agent " + pruning.AGENT
    assert judged["n"] > path_of(app, "LEAF-001", ("reply",))[-1]["n"]  # after the reply, by the turn's address
    assert wirelog.current() is None  # the test's own thread was never bound
    assert isinstance(app.wire, wirelog.store) and assassin_ui.wirelog is wirelog
