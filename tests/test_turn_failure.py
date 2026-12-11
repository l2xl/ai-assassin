# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ORCHESTRATOR-FAILURE: a fault the chat's model cannot be told ends the turn at its phase -- named on the outcome, the error message and
the user's message, standing as the chat's failure pill until the next turn and told to the model by the next turn's note."""

import threading

import pytest

import synthetic
from ai_scratcher import pruning, services
from conftest import ranked
from test_assassin_ui import app, open_chat, send, server, chrome, LEAF  # noqa: F401 -- the fixtures of the page tests
from test_assassin_ui_api import SETUP, Scripted
from test_matching import embed


def turn_of(app, uid, text, **given):
    key = app.start_turn({**SETUP, "uid": uid, "text": text, **given})["turn"]
    outcome = app.turn_snapshot(key, wait=10)
    assert not outcome["running"], outcome
    return outcome


def refused(*args, **kwargs):
    raise services.service_error("connection refused")


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-PHASE")
def test_a_failed_turn_names_the_phase_its_fault_met_on_its_outcome_and_its_error_message(app):
    app.connectors = {"echo": Scripted(synthetic.connection_error("claude exited with 1"))}
    outcome = turn_of(app, "LEAF-001", "Hello.")
    assert outcome["phase"] == synthetic.QUERY and "claude exited with 1" in outcome["error"]
    assert app.chats["LEAF-001"].log[-1] == {**app.chats["LEAF-001"].log[-1], "role": "error", "phase": synthetic.QUERY}

    def broken(self, ranker):
        raise services.service_error("the ranker is down")
    app.rank_models = broken.__get__(app)
    app.ranking = None
    outcome = turn_of(app, "LEAF-001", "Again.")
    assert outcome["phase"] == synthetic.RANKING and "the ranker is down" in outcome["error"] and app.ranking_failure is not None
    assert {phase for phase in synthetic.PHASES} >= {"turn preparation", "agent match", "file measuring", "answer format", "security scan", "tool execution", "pruning"}


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-STRICT")
def test_a_failing_model_service_of_the_match_or_the_measuring_ends_the_turn_at_its_phase(app):
    app.connectors = {"echo": (scripted := Scripted())}
    ranked(app, {"embed": [{"connection": "emb", "model": "bge-m3"}, {"connection": "cpu", "model": "small"}]})

    class Served:
        def read_config(self):
            return {}
    app.connectors.update(emb=Served(), cpu=Served())
    real, services.embedder = services.embedder, lambda connection, model: refused
    try:
        outcome = turn_of(app, "LEAF-001", "Run the tests.")
    finally:
        services.embedder = real
    assert outcome["phase"] == synthetic.MATCH and scripted.heard == []  # no turn goes on without the match
    assert "emb/bge-m3: connection refused" in outcome["error"] and "cpu/small: connection refused" in outcome["error"]
    app.embed = embed
    app.rerank = refused
    outcome = turn_of(app, "LEAF-001", "Explain the leaf.")
    assert outcome["phase"] == synthetic.MEASURING and scripted.heard == []


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-NOTE")
def test_the_next_turn_is_headed_once_by_the_note_of_the_messages_whose_turns_failed(app):
    app.connectors = {"echo": (scripted := Scripted(synthetic.connection_error("claude exited with 1")))}
    turn_of(app, "LEAF-001", "First try.")
    failed = app.chats["LEAF-001"].log[0]
    assert failed["failure"] == {"phase": synthetic.QUERY, "diagnosis": "claude exited with 1"}
    turn_of(app, "LEAF-001", "First try.", retry=True)  # sent again: no note of the message the turn answers now
    assert synthetic.QUERY not in scripted.heard[-1]["text"]
    scripted.answers.append(synthetic.connection_error("refused again"))
    turn_of(app, "LEAF-001", "Second.")
    turn_of(app, "LEAF-001", "Third.")
    note = scripted.heard[-1]["text"]
    assert "Second." in note and "failed at LLM query: refused again" in note and "First try." not in note  # the retried one was answered
    turn_of(app, "LEAF-001", "Fourth.")
    assert "failed at" not in scripted.heard[-1]["text"]  # told once


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-PRUNE")
def test_a_failing_prune_agent_marks_the_message_with_the_pruning_phase_and_keeps_the_reply(app):
    app.connectors = {"echo": Scripted({"kind": "text", "text": "a reply worth judging"})}
    ranked(app, {pruning.AGENT: {"connection": "echo", "model": "model-a"}})

    def failing(name, data):
        raise services.service_failure(name, [({"connection": "echo", "model": "model-a"}, "timed out")])
    app._run_verdict = failing
    outcome = turn_of(app, "LEAF-001", "Say something.")
    app.chats["LEAF-001"].turn.pruning.join(10)
    log = app.chats["LEAF-001"].log
    assert outcome["reply"] == "a reply worth judging" and log[-1]["role"] == "ai"
    assert log[0]["failure"]["phase"] == synthetic.PRUNING and "timed out" in log[0]["failure"]["diagnosis"]
    assert app.chats["LEAF-001"].failure["phase"] == synthetic.PRUNING


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-MARK")
def test_the_user_message_of_a_failed_turn_carries_the_failure_mark_unfolding_its_diagnosis(server, chrome):
    from test_assassin_ui import FlakyConnector
    page = open_chat(server, chrome, echo=FlakyConnector("claude exited with 1"))
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF}.querySelector('.chat-msg.user .msg-failure')")
    mark = f"{LEAF}.querySelector('.chat-msg.user .msg-failure')"
    assert "LLM query failed" in page.eval(f"{mark}.textContent") and "claude exited with 1" in page.eval(f"{mark}.title")
    assert "failed at LLM query" in page.eval(f"{LEAF}.querySelector('.chat-msg.error').textContent")
    page.eval(f"{mark}.click()")
    page.wait(f"{LEAF}.querySelector('.chat-msg.user .msg-failure-text')")
    assert "claude exited with 1" in page.eval(f"{LEAF}.querySelector('.msg-failure-text').textContent")
    base, app = server
    assert app.chats["LEAF-001"].record()["log"][0]["failure"]["phase"] == synthetic.QUERY  # kept with the message in the chat log


@pytest.mark.syngate("ORCHESTRATOR-FAILURE-PILL")
def test_the_failure_pill_stands_beside_the_reply_line_never_blocking_it_and_leaves_with_the_next_turn(server, chrome):
    from test_assassin_ui import FlakyConnector
    page = open_chat(server, chrome, echo=FlakyConnector("claude exited with 1", None))
    send(page, "LEAF-001", "First")
    pill = f"{LEAF}.querySelector('.chat-failure')"
    page.wait(pill)
    assert "LLM query failed" in page.eval(f"{pill}.textContent")
    assert page.eval(f"{LEAF}.querySelector('.chat-input').disabled") is False and page.eval(f"{LEAF}.querySelector('.chat-send').disabled") is False
    send(page, "LEAF-001", "Second")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 1")
    assert page.eval(f"Boolean({pill})") is False
