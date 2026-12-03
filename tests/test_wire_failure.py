# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-ERROR: every failure of a recorded exchange is a failure entry of its stage and message, one surfacing late joining its turn."""

import threading

import pytest

import services
import synthetic
from ai_scratcher import pruning
import wirelog
from test_assassin_ui import app  # noqa: F401 -- the app fixture
from test_assassin_ui_api import SETUP, Scripted


def turn_of(app, uid, text):
    key = app.start_turn({**SETUP, "uid": uid, "text": text})["turn"]
    outcome = app.turn_snapshot(key, wait=10)
    assert not outcome["running"], outcome
    return key, outcome


def failures(app, uid):
    """The failure entries of the wire log of the session `uid` names: an address, or an item's UID for its live session."""
    return [entry for entry in app.wire.entries(app.chats[uid].address) if entry["kind"] == "failure"]


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "parse")
def test_a_malformed_answer_is_a_parse_failure_answering_its_dispatch_with_the_answer_as_received(app):
    malformed = "```syngate\n[{broken\n```"
    app.connectors = {"echo": Scripted(malformed, {"kind": "text", "text": "fine"})}
    key, outcome = turn_of(app, "LEAF-001", "Answer.")
    assert outcome["reply"] == "fine"
    failed, = failures(app, "LEAF-001")
    dispatch = next(entry for entry in app.wire.entries("LEAF-001/1") if entry["kind"] == "dispatch")
    assert (failed["stage"], failed["turn"], failed["answers"]) == ("orchestrator parse", key, dispatch["n"])
    payload = app.wire.payload(failed)
    assert "not valid JSON" in payload["message"] and payload["received"] == malformed


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "interrupted")
def test_a_harness_bug_ending_the_turn_is_an_interrupted_failure_ahead_of_its_reply(app, monkeypatch):
    def broken(exchange, turn):
        raise RuntimeError("a bug")
    monkeypatch.setattr(app, "chat", broken)
    key, outcome = turn_of(app, "LEAF-001", "Go.")
    failed, = failures(app, "LEAF-001")
    assert failed["stage"] == "orchestrator interrupted" and failed["turn"] == key
    assert "RuntimeError: a bug" in app.wire.payload(failed)["message"]
    assert app.wire.entries("LEAF-001/1")[-1]["kind"] == "reply" and app.wire.entries("LEAF-001/1")[-1]["n"] > failed["n"]


def stopped_turn(app, stop):
    entered, gate = threading.Event(), threading.Event()
    app.connectors = {"echo": Scripted(lambda on_step: (entered.set(), gate.wait(10), {"kind": "text", "text": "late"})[2])}
    key = app.start_turn({**SETUP, "uid": "LEAF-001", "text": "Wait."})["turn"]
    assert entered.wait(10)
    stop(key)
    gate.set()
    outcome = app.turn_snapshot(key, wait=10)
    assert not outcome["running"] and "stopped" in outcome["error"]
    return key


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "stop")
def test_a_turn_stopped_by_the_user_is_a_stop_failure_and_one_stopped_by_an_engine_restart_a_restart_failure(app, monkeypatch):
    key = stopped_turn(app, app.stop_turn)
    failed, = failures(app, "LEAF-001")
    assert (failed["stage"], failed["turn"]) == ("orchestrator stop", key) and "stopped" in app.wire.payload(failed)["message"]
    monkeypatch.setattr(app, "relaunch", ["assassin"])
    monkeypatch.setattr(app, "execv", lambda *args: None, raising=False)
    monkeypatch.setattr(app, "check_engine", lambda: False)
    key = stopped_turn(app, lambda key: app.request_restart(stop=True))
    app.engine["requested"] = False
    assert [(entry["stage"], entry["turn"]) for entry in failures(app, "LEAF-001")][-1] == ("orchestrator restart", key)


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "service")
def test_a_model_service_failing_in_a_turn_is_a_service_failure_naming_the_locator_moved_to_or_none(tmp_path):
    first, second = {"connection": "a", "model": "m"}, {"connection": "b", "model": "m"}
    passing = {"b"}

    def probe(role, locator):
        if locator["connection"] not in passing:
            raise services.service_error("refused")
    log = wirelog.store(tmp_path)
    health = services.health(lambda: [("embed", [first, second])], probe)
    with wirelog.bind(log, "ITEM/1", "ITEM/1:1"):
        assert health.failed("embed", services.service_error("timed out")) == second
        passing.clear()
        assert health.failed("embed", services.service_error("down")) is None
    health.failed("embed", services.service_error("unbound"))  # no turn bound: no chat's failure
    moved, failed = log.entries("ITEM/1")
    assert [entry["stage"] for entry in (moved, failed)] == ["service embed", "service embed"]
    assert log.payload(moved) == {"message": "timed out", "locator": first, "moved_to": second}
    assert log.payload(failed) == {"message": "down", "locator": second, "moved_to": None}


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "verdict")
def test_a_verdict_agent_that_cannot_be_run_or_read_is_an_agent_failure(tmp_path, app):
    judge = synthetic.prompt("prune", "agent", "", False, "# Prune\n", schema={"type": "object"})

    class Answers:
        def dispatch(self, context, text, **rest):
            return "no json", None
    with wirelog.bind(app.wire, app._numbered(app._chat("LEAF-001")).address, "LEAF-001/1:1"):
        with pytest.raises(synthetic.protocol_error):
            synthetic.verdict({"api": Answers()}, judge, "data", "api", "m", library={})
        with pytest.raises(Exception):
            app.run_verdict("no-such-agent", "data")
    unreadable, unknown = failures(app, "LEAF-001")
    assert unreadable["stage"] == "agent prune" and app.wire.payload(unreadable)["received"] == "no json"
    assert unknown["stage"] == "agent no-such-agent" and unknown["turn"] == "LEAF-001/1:1"


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "late")
def test_a_pruning_failure_swallowed_after_the_reply_joins_the_entries_of_its_turn(app, monkeypatch):
    class Spanless(Scripted):
        def turn_span(self, session, rounds):
            raise OSError("no transcript")

    def broken(name, data):
        raise RuntimeError("the judge broke")
    monkeypatch.setattr(synthetic, "agent_locator", lambda section, name: {"connection": "echo", "model": "model-a"} if name == pruning.AGENT else None)
    monkeypatch.setattr(app, "_run_verdict", broken)
    app.connectors = {"echo": Spanless({"kind": "text", "text": "a reply worth judging"})}
    key, _ = turn_of(app, "LEAF-001", "Say something.")
    app.chats["LEAF-001"].turn.pruning.join(10)
    reply = next(entry for entry in app.wire.entries("LEAF-001/1") if entry["kind"] == "reply")
    span, judge = failures(app, "LEAF-001")
    assert (span["stage"], judge["stage"]) == ("orchestrator prune", "agent " + pruning.AGENT)
    assert "no transcript" in app.wire.payload(span)["message"] and "the judge broke" in app.wire.payload(judge)["message"]
    assert {span["turn"], judge["turn"]} == {key} and reply["n"] < span["n"] < judge["n"]
