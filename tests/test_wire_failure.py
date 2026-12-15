# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-ERROR: every failure of a recorded exchange is a failure entry of its stage and message, one surfacing late joining its turn."""

import threading

import pytest

import assassin_ui
import services
import synthetic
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
    faults = {"a": "timed out", "b": "down"}

    def call(locator):
        raise services.service_error(faults[locator["connection"]])
    log = wirelog.store(tmp_path)
    with wirelog.bind(log, "ITEM/1", "ITEM/1:1"):
        with pytest.raises(services.service_failure):
            services.serve("embed", [first, second], call)
    with pytest.raises(services.service_failure):
        services.serve("embed", [first], call)  # no turn bound: no chat's failure
    moved, failed = log.entries("ITEM/1")
    assert [entry["stage"] for entry in (moved, failed)] == ["service embed", "service embed"]
    assert log.payload(moved) == {"message": "timed out", "locator": first, "moved_to": second}
    assert log.payload(failed) == {"message": "down", "locator": second, "moved_to": None}


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "verdict")
def test_unreadable_and_unknown_orchestrator_agents_are_recorded_under_the_served_turn(app):
    chat = app._numbered(app._chat("LEAF-001"))
    turn = f"{chat.address}:1"

    class Answers:
        def dispatch(self, context, text, **rest):
            return "no json", None

    with wirelog.bind(app.wire, chat.address, turn):
        with pytest.raises(synthetic.protocol_error):
            synthetic.verdict({"api": Answers()}, synthetic.load_agents()["scan"], "data", "api", "m")
        with pytest.raises(assassin_ui.ApiError, match="unknown orchestrator agent"):
            app.run_verdict("no-such-agent", "data", chat)
    unreadable, unknown = failures(app, "LEAF-001")
    assert unreadable["stage"] == "agent scan" and app.wire.payload(unreadable)["received"] == "no json"
    assert unknown["stage"] == "agent no-such-agent" and "no-such-agent" in app.wire.payload(unknown)["message"]
    assert unreadable["turn"] == unknown["turn"] == turn


@pytest.mark.syngate("SYNTHETIC-WIRE-ERROR", "late")
def test_a_transcript_span_failure_after_the_reply_keeps_the_original_turn(app):
    class Spanless(Scripted):
        def turn_span(self, session, rounds):
            raise OSError("no transcript")

    app.connectors = {"echo": Spanless({"kind": "text", "text": "Done."})}
    key, outcome = turn_of(app, "LEAF-001", "Say something.")
    assert outcome["reply"] == "Done."
    reply = next(entry for entry in app.wire.entries("LEAF-001/1") if entry["kind"] == "reply")
    span, = failures(app, "LEAF-001")
    assert span["stage"] == "orchestrator prune" and "no transcript" in app.wire.payload(span)["message"]
    assert span["turn"] == reply["turn"] == key and reply["n"] < span["n"]
