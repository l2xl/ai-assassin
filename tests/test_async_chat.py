# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Asynchronous chat (SYNTHETIC-ASYNC): a message sent while a round runs goes into that round at once where its connection takes input
while it works (SYNTHETIC-ASYNC-MIDROUND), for the Claude Code connector a stream-json user message on the open stdin of its `claude`
process, closed only after the result answering the last message written (CLAUDE_CODE-MIDROUND); the messages sent while the turn prepares
or its round starts go into that round the moment it takes input (SYNTHETIC-ASYNC-OPENING)."""

import json
import os
import subprocess
import sys
import threading
import time

import pytest

import synthetic
from test_assassin_ui import app  # noqa: F401 -- the app fixture
from test_assassin_ui_api import calls

# Stub `claude` taking a second user message while it works, the way the CLI does: it replays every user message it takes, runs a tool, and
# in `merged` mode answers both in one result, in `separate` mode -- the second written as the first answer is being closed -- one result
# each. It records the messages it heard, its argv and whether its stdin was closed ahead of the result answering the last message.
STUB_MIDROUND = """
import json, os, select, sys
here, mode = os.path.dirname(os.path.abspath(sys.argv[0])), os.environ.get("MIDROUND_MODE", "merged")
open(os.path.join(here, "argv.json"), "w").write(json.dumps(sys.argv[1:]))
heard = []
def line():
    got = b""
    while not got.endswith(b"\\n"):
        byte = os.read(0, 1)
        if not byte:
            break
        got += byte
    return got.decode()
def take():
    heard.append(json.loads(line()))
    open(os.path.join(here, "heard.json"), "w").write(json.dumps(heard))
    say({"type": "user", "message": heard[-1]["message"]})
    return heard[-1]["message"]["content"]
def say(event):
    print(json.dumps(event), flush=True)
def result(text):
    say({"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": "session-m", "structured_output": {"kind": "text", "text": text}})
def closed():
    return bool(select.select([0], [], [], 0.3)[0]) and line() == ""
take()
say({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "sleep 1"}}]}})
open(os.path.join(here, "busy"), "w").write("")
select.select([0], [], [], 10)
if mode == "separate":
    result("answered the first")
    second = take()
    early = closed()
else:
    second = take()
    say({"type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "slept"}]}})
    early = closed()
result(f"answered {len(heard)} messages, the last: {second}")
open(os.path.join(here, "early"), "w").write(json.dumps(early))
while line():
    pass
"""

# Stub `claude` gathering the messages written to its stdin, each replayed as it takes it, until it heard GATHER_COUNT of them -- or none
# came for 10 seconds -- then answering with how many it heard and every one but its own prompt.
STUB_GATHER = """
import json, os, select, sys
want, heard, got = int(os.environ.get("GATHER_COUNT", "1")), [], b""
def say(event):
    print(json.dumps(event), flush=True)
while len(heard) < want and select.select([0], [], [], 10)[0]:
    byte = os.read(0, 1)
    if not byte:
        break
    got += byte
    if got.endswith(b"\\n"):
        heard.append(json.loads(got)["message"]["content"])
        got = b""
        say({"type": "user", "message": {"role": "user", "content": heard[-1]}})
text = f"heard {len(heard)}: " + " | ".join(heard[1:])
say({"type": "result", "subtype": "success", "is_error": False, "result": text, "session_id": "session-g", "structured_output": {"kind": "text", "text": text}})
"""


class Relay:
    """A connection scripting the turns of ROOT -- it delegates `Go.` to LEAF-001 in the background, sends the running session `And that.`
    once the `claude` stub's round is busy, then closes on the report -- and running every other turn on the stub, which takes its mid-round input."""
    label, models, efforts, modes = "Relay", ("model-a",), ("low",), ()

    def __init__(self, stub, here):
        self.stub, self.here = stub, here

    def settings(self):
        return {"label": self.label, "models": [{"id": "model-a", "name": "model-a"}], "efforts": ["low"], "modes": []}

    def deliver(self, ident, text, images=()):
        return self.stub.deliver(ident, text, images)

    def dispatch(self, context, text, **kwargs):
        if text.endswith("Go."):
            return self.stub.dispatch(context, text, **kwargs)
        if "): answered" in text:
            return {"kind": "text", "text": "Parent done."}, "session-r"
        if "started in the background" in text:
            assert _awaited(lambda: (self.here / "busy").exists())  # the subagent's round is out and working
            return calls({"tool": "agent", "session": "LEAF-001/2", "prompt": "And that."}), "session-r"
        return calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Go.", "background": True}), "session-r"


def _awaited(predicate, seconds=10):
    deadline = time.monotonic() + seconds
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.02)
    return predicate()


def _stub(tmp_path):
    (stub := tmp_path / "midround_stub.py").write_text(STUB_MIDROUND)
    return synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)


@pytest.mark.syngate("CLAUDE_CODE-MIDROUND")
def test_a_message_handed_to_a_running_round_is_a_stream_json_user_message_on_its_open_stdin_closed_after_the_result_answering_it(tmp_path, monkeypatch):
    for mode in ("merged", "separate"):
        monkeypatch.setenv("MIDROUND_MODE", mode)
        for name in ("busy", "early", "heard.json"):
            (tmp_path / name).unlink(missing_ok=True)
        connector, outcome = _stub(tmp_path), {}
        thread = threading.Thread(target=lambda: outcome.update(answer=connector.dispatch("", "Work.")))
        assert not connector.deliver(threading.get_ident(), "nobody runs")  # no round of that thread: nothing taken
        thread.start()
        assert _awaited(lambda: (tmp_path / "busy").exists() and thread.ident in connector.live)
        assert connector.deliver(thread.ident, "And this?")
        thread.join(10)
        assert not thread.is_alive() and outcome["answer"] == ({"kind": "text", "text": "answered 2 messages, the last: And this?"}, "session-m")
        heard = json.loads((tmp_path / "heard.json").read_text())
        assert heard[1] == {"type": "user", "message": {"role": "user", "content": "And this?"}}
        assert json.loads((tmp_path / "early").read_text()) is False  # the stdin stayed open until the result answering the last message
        assert "--replay-user-messages" in json.loads((tmp_path / "argv.json").read_text())
        assert not connector.deliver(thread.ident, "too late") and connector.live == {}  # the round is over: nothing taken


@pytest.mark.syngate("SYNTHETIC-ASYNC")
def test_a_message_reaches_the_connection_at_once_and_is_queued_only_while_the_connection_cannot_take_it(app, tmp_path, monkeypatch):
    monkeypatch.setenv("MIDROUND_MODE", "merged")
    app.connectors = {"claude_code": _stub(tmp_path)}
    setup = {"connector": "claude_code", "model": "sonnet", "effort": "low", "modes": []}
    first = app.start_turn({**setup, "uid": "LEAF-001", "text": "Work."})
    assert first["turn"] and "queued" not in first  # an idle chat hands it to the connection, no wait of its own
    assert _awaited(lambda: (tmp_path / "busy").exists())
    second = app.start_turn({**setup, "uid": "LEAF-001", "text": "More.", "queue": True})
    assert second["delivered"] == first["turn"] and "queued" not in second  # the running round takes input: not queued either
    assert app.turn_snapshot(first["turn"], wait=10)["reply"]


@pytest.mark.syngate("SYNTHETIC-ASYNC-MIDROUND")
def test_a_message_sent_while_a_round_runs_goes_into_that_round_at_once_and_the_round_ends_once_it_is_answered(app, tmp_path, monkeypatch):
    monkeypatch.setenv("MIDROUND_MODE", "merged")
    app.connectors = {"claude_code": _stub(tmp_path)}
    setup = {"connector": "claude_code", "model": "sonnet", "effort": "low", "modes": []}
    key = app.start_turn({**setup, "uid": "LEAF-001", "text": "Work."})["turn"]
    assert _awaited(lambda: (tmp_path / "busy").exists())
    sent = app.start_turn({**setup, "uid": "LEAF-001", "text": "And this.", "queue": True})
    assert sent["delivered"] == key and "queued" not in sent and not sent["chat"].get("queue")  # taken by the round, never queued
    outcome = app.turn_snapshot(key, wait=10)
    assert outcome["reply"] == "answered 2 messages, the last: And this."
    assert [step["text"] for step in outcome["steps"] if step["kind"] == "user"] == ["And this."]  # shown in its place among the turn's blocks
    chat = app.chats["LEAF-001"]
    assert _awaited(lambda: not chat.running) and chat.turns == 1 and chat.queue == []  # no next turn carried it
    assert [m["text"] for m in chat.log if m["role"] == "user"] == ["Work."] and chat.log[-1]["role"] == "ai"
    assert [s["text"] for s in chat.log[-1]["steps"] if s["kind"] == "user"] == ["And this."]
    assert {"role": "user", "text": "And this."} in chat.kept()  # it travels with the exchange as the user's message

    (tmp_path / "busy").unlink()  # an agent call's message to a session the calling one began, sent while its round runs: the same
    app.connectors = {"echo": Relay(_stub(tmp_path), tmp_path)}
    parent = app.start_turn({"connector": "echo", "model": "model-a", "effort": "low", "modes": ["tree"], "uid": "ROOT", "text": "Delegate."})["turn"]
    outcome = app.turn_snapshot(parent, wait=20)
    assert outcome["reply"] == "Parent done." and outcome["applied"][-1] == "- agent LEAF-001 (session LEAF-001/2): answered 2 messages, the last: And that."
    child = app.chats["LEAF-001/2"]
    assert _awaited(lambda: not child.running) and child.turns == 1 and child.queue == []  # taken by the round, never queued for a next turn
    assert [s["text"] for s in child.log[-1]["steps"] if s["kind"] == "user"] == ["And that."]


@pytest.mark.syngate("SYNTHETIC-ASYNC-OPENING")
def test_the_messages_sent_while_a_turn_prepares_or_its_round_starts_go_into_that_round_the_moment_it_takes_input_in_order(app, tmp_path, monkeypatch):
    monkeypatch.setenv("GATHER_COUNT", "3")
    (stub := tmp_path / "gather_stub.py").write_text(STUB_GATHER)
    app.connectors = {"claude_code": synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)}
    prepare, spawn, preparing, spawning = threading.Event(), threading.Event(), threading.Event(), threading.Event()
    table, popen = app.mode_table, subprocess.Popen
    monkeypatch.setattr(app, "mode_table", lambda: (preparing.set(), prepare.wait(10), table())[2])  # the turn's preparation waits on the test
    monkeypatch.setattr(subprocess, "Popen", lambda argv, *a, **k: (str(stub) in argv and (spawning.set(), spawn.wait(10)), popen(argv, *a, **k))[1])
    setup = {"connector": "claude_code", "model": "sonnet", "effort": "low", "modes": []}
    key = app.start_turn({**setup, "uid": "LEAF-001", "text": "Work."})["turn"]
    assert preparing.wait(10)
    assert app.start_turn({**setup, "uid": "LEAF-001", "text": "First meanwhile.", "queue": True})["queued"] == 1  # nothing can take it yet
    prepare.set()
    chat = app.chats["LEAF-001/1"]
    assert spawning.wait(10) and chat.turn.taking  # the round is out with the connection, its process not started yet
    assert app.start_turn({**setup, "uid": "LEAF-001", "text": "Second meanwhile.", "queue": True})["queued"] == 2
    spawn.set()
    outcome = app.turn_snapshot(key, wait=20)
    assert outcome["reply"] == "heard 3: First meanwhile. | Second meanwhile."  # both written into the round the moment it took input
    assert [step["text"] for step in outcome["steps"] if step["kind"] == "user"] == ["First meanwhile.", "Second meanwhile."]
    assert _awaited(lambda: not chat.running) and chat.turns == 1 and chat.queue == []  # no next turn carried them
    assert [m["text"] for m in chat.log if m["role"] == "user"] == ["Work."]
