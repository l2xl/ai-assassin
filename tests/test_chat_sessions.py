# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI_CHAT-SESSION: the chat sessions the server holds -- their addresses, the parallel sessions of one item, the session a delegation
begins, off-context chats, private orchestrator exchanges and the migration of the earlier per-item store;
SYNTHETIC-TOOL-AGENT-STATUS, SYNTHETIC-TOOL-AGENT-MESSAGE: the agent calls addressing a session the calling session began."""

import collections
import json
import threading
import time

import pytest

import assassin_ui
import synthetic
from ai_scratcher import pruning
from test_agents import Heard, Routed, _calls, _library_agent, _routed
from test_assassin_ui import app, call, server  # noqa: F401 -- the app and server fixtures of the page tests
from test_assassin_ui_api import SETUP, Scripted, calls, refused, turn
from test_matching import embed
from wsclient import Socket
from conftest import ranked


class Keyed(Scripted):
    """Answers a message by the first rule whose phrase its text holds -- a callable answer is given the text -- else `reply to <its last
    line>` once the gate of that line is set; every gate is open unless `gated` names its line. Keeps what every dispatch was handed."""

    def __init__(self, *rules, gated=()):
        super().__init__()
        self.rules, self.gates = list(rules), collections.defaultdict(threading.Event)
        for line in gated:
            self.gates[line].clear()
        self.gated = set(gated)

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        self.heard.append({"text": text, "modes": list(modes), "session": session})
        mine = session or f"session-{len(self.heard)}"
        for phrase, answer in self.rules:
            if phrase in text:
                return (answer(text) if callable(answer) else answer), mine
        line = text.rsplit("\n", 1)[-1]
        if line in self.gated:
            self.gates[line].wait(10)
        return {"kind": "text", "text": f"reply to {line}"}, mine


def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def texts(chat):
    return [m["text"] for m in chat.log]


@pytest.mark.syngate("AI_CHAT-SESSION-ADDRESS")
def test_a_session_is_addressed_by_its_item_and_number_never_reused_and_a_turn_by_its_number_within_the_session(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    assert turn(base, app, "LEAF-001", "First")["turn"] == "LEAF-001/1:1" and turn(base, app, "LEAF-001", "Second")["turn"] == "LEAF-001/1:2"
    assert turn(base, app, "ROOT", "Other")["turn"] == "ROOT/1:1"  # counted per item
    assert turn(base, app, "LEAF-001", "Anew", fresh=True)["turn"] == "LEAF-001/2:1"  # the turns of a session are numbered from 1
    listed = call(base, app, "/api/synthetic/chats")[1]
    assert sorted(listed["chats"]) == ["LEAF-001/1", "LEAF-001/2", "ROOT/1"] and listed["live"] == {"LEAF-001": "LEAF-001/2", "ROOT": "ROOT/1"}
    assert sorted((c["address"], c["uid"], c["number"]) for c in listed["chats"].values()) == [("LEAF-001/1", "LEAF-001", 1), ("LEAF-001/2", "LEAF-001", 2), ("ROOT/1", "ROOT", 1)]
    sock = Socket(server, "synthetic")
    sock.hello()
    assert sock.command("erase", uid="LEAF-001")["result"] == {"erased": "LEAF-001/2", "session": "LEAF-001/3"}  # the erased number is not given again
    assert turn(base, app, "LEAF-001", "Third conversation")["turn"] == "LEAF-001/3:1" and "LEAF-001/2" not in call(base, app, "/api/synthetic/chats")[1]["chats"]

    started = sock.command("send", session="LEAF-001/1", text="Further", **SETUP)["result"]  # any session by its address
    assert started == {"session": "LEAF-001/1", "turn": "LEAF-001/1:3"}
    assert call(base, app, "/api/turn/LEAF-001/1:3?wait=10")[1]["reply"] == "done"
    whole = call(base, app, "/api/synthetic/chat/LEAF-001/1")[1]
    assert [m["text"] for m in whole["log"] if m["role"] == "user"] == ["First", "Second", "Further"] and whole["address"] == "LEAF-001/1"
    assert sock.command("setup", session="LEAF-001/1", effort="low")["result"] == {"session": "LEAF-001/1"}  # changed by its address too
    for path in ("/api/synthetic/chat/LEAF-001/9", "/api/synthetic/chat/LEAF-001/2", "/api/synthetic/chat/LEAF-001"):
        with pytest.raises(Exception) as missing:
            call(base, app, path)
        assert missing.value.code == 404, path
    for op, args in (("stop", {"turn": "LEAF-001:1"}), ("stop", {"turn": "LEAF-001/1:9"}), ("send", {**SETUP, "session": "LEAF-001/9", "text": "Nowhere"})):
        assert sock.command(op, **args)["status"] == 404, args


@pytest.mark.syngate("AI_CHAT-SESSION-PARALLEL")
def test_the_sessions_of_one_item_run_their_turns_at_the_same_time_each_with_its_own_log_queue_connector_session_and_setup(server):
    base, app = server
    app.connectors = {"echo": (echo := Keyed(gated=("Slow one", "Slow two")))}
    turn(base, app, "LEAF-001", "First")
    call(base, app, "/api/chat/LEAF-001", {"begin": True})
    two = call(base, app, "/api/turn", {**SETUP, "uid": "LEAF-001", "text": "Slow two", "modes": ["edit"]})[1]["turn"]
    one = call(base, app, "/api/turn", {**SETUP, "session": "LEAF-001/1", "text": "Slow one"})[1]["turn"]
    assert (one, two) == ("LEAF-001/1:2", "LEAF-001/2:1")
    listed = call(base, app, "/api/chats")[1]["chats"]
    assert [(listed[address]["turn"], listed[address]["state"]) for address in ("LEAF-001/1", "LEAF-001/2")] == [(one, "working"), (two, "working")]  # both at once
    status, body = refused(base, app, "/api/turn", {**SETUP, "session": "LEAF-001/1", "text": "Too"})
    assert status == 409 and body["error"] == f"a turn of LEAF-001 is running ({one})"  # one turn per session
    queued = call(base, app, "/api/turn", {**SETUP, "session": "LEAF-001/1", "text": "Then", "queue": True})[1]
    assert queued["queued"] == 1 and app.chats["LEAF-001/1"].queue == [{"text": "Then"}] and app.chats["LEAF-001/2"].queue == []  # nothing queued into another
    echo.gates["Slow two"].set()
    assert call(base, app, f"/api/turn/{two}?wait=10")[1]["reply"] == "reply to Slow two" and app.chats["LEAF-001/1"].running  # one ends, the other goes on
    running = app._turn(one)  # held: the queued message's turn starts the moment this one ends, and only the latest turn is addressed
    echo.gates["Slow one"].set()
    assert running.snapshot(10)["reply"] == "reply to Slow one"
    until(lambda: texts(app.chats["LEAF-001/1"])[-1] == "reply to Then")
    first, second = app.chats["LEAF-001/1"], app.chats["LEAF-001/2"]
    assert texts(first) == ["First", "reply to First", "Slow one", "reply to Slow one", "Then", "reply to Then"] and first.turns == 3
    assert texts(second) == ["Slow two", "reply to Slow two"] and second.turns == 1
    assert first.session != second.session and (first.setup.get("modes"), second.setup["modes"]) == (None, ["edit"])
    sessions = {entry["text"].rsplit("\n", 1)[-1]: entry["session"] for entry in echo.heard}
    assert (sessions["Slow one"], sessions["Then"], sessions["Slow two"]) == (first.session, first.session, None)  # each its own connector session


@pytest.mark.syngate("AI_CHAT-SESSION-DELEGATED")
def test_every_agent_call_naming_an_item_begins_a_new_session_of_it_begun_by_the_calling_turn_its_live_and_other_sessions_untouched(server):
    base, app = server
    delegate = lambda *prompts: calls(*({"tool": "agent", "uid": "LEAF-001", "prompt": prompt} for prompt in prompts))
    app.connectors = {"echo": (echo := Keyed(("Delegate twice.", delegate("Do A", "Do B")), ("Delegate again.", delegate("Do C")), ("Do it yourself.", calls({"tool": "agent", "uid": "@"})),
                                             (" refused: ", {"kind": "text", "text": "Refused."}), (synthetic.RESULTS_PREAMBLE, {"kind": "text", "text": "Parent done."}), gated=("Mine, slow",)))}
    turn(base, app, "LEAF-001", "Mine")
    mine = call(base, app, "/api/turn", {**SETUP, "uid": "LEAF-001", "text": "Mine, slow"})[1]["turn"]  # the item is busy: its live session runs a turn
    outcome = turn(base, app, "ROOT", "Delegate twice.", modes=["tree"])
    assert outcome["reply"] == "Parent done." and outcome["applied"] == ["- agent LEAF-001 (session LEAF-001/2): reply to Do A", "- agent LEAF-001 (session LEAF-001/3): reply to Do B"]
    live = app.chats["LEAF-001"]
    assert live.address == "LEAF-001/1" and live.running and live.turn.id == mine and texts(live) == ["Mine", "reply to Mine", "Mine, slow"]  # untouched, refusing nothing
    for address, prompt in (("LEAF-001/2", "Do A"), ("LEAF-001/3", "Do B")):
        begun = app.chats[address]
        assert (begun.origin, begun.uid, begun.turns, begun.session is not None) == ("ROOT/1:1", "LEAF-001", 1, True)
        assert [(m["role"], m["text"], m.get("agent")) for m in begun.log] == [("user", prompt, "ROOT/1:1"), ("ai", f"reply to {prompt}", None)]
    assert turn(base, app, "ROOT", "Delegate again.", modes=["tree"])["applied"] == ["- agent LEAF-001 (session LEAF-001/4): reply to Do C"]  # never an earlier delegated one
    assert app.chats["LEAF-001/4"].origin == "ROOT/1:2" and texts(app.chats["LEAF-001/2"]) == ["Do A", "reply to Do A"]
    assert call(base, app, "/api/chats")[1]["live"]["LEAF-001"] == "LEAF-001/1"
    own = turn(base, app, "ROOT", "Do it yourself.", modes=["tree"])
    assert own["reply"] == "Refused." and "the anchored item runs this turn" in own["applied"][0] and not [address for address in app.chats if address.startswith("ROOT/") and address != "ROOT/1"]
    echo.gates["Mine, slow"].set()
    assert call(base, app, f"/api/turn/{mine}?wait=10")[1]["reply"] == "reply to Mine, slow"


@pytest.mark.syngate("AI_CHAT-SESSION-OFF-CONTEXT")
def test_an_off_context_chat_leaves_a_link_in_the_source_chat_without_copying_its_messages(server):
    base, app = server
    _library_agent(app, "reader", "tools: [files]\n")
    (app.root / "notes.txt").write_text("one\n")
    parent = Heard(_calls({"tool": "agent", "name": "reader", "prompt": "Read the notes."}), {"kind": "text", "text": "Reported."})
    child = Routed(_calls({"tool": "read", "path": "notes.txt"}), {"kind": "text", "text": "The notes say one."}, {"kind": "text", "text": "Read again."}, {"kind": "text", "text": "Still one."})
    _routed(app, {"default": {"connection": "child", "model": "model-b"}}, parent=parent, child=child)
    setup = {"connector": "parent", "model": "model-a", "effort": "low", "modes": ["tree"]}
    ran = lambda: [entry for entry in child.heard if entry["agent"] == "reader"]
    prompt = synthetic.agent_prompt(synthetic.load_agents(app.library)["reader"], app.library)

    started = call(base, app, "/api/turn", {**setup, "uid": "ROOT", "text": "What do the notes say?"})[1]  # by an agent call
    outcome = call(base, app, f"/api/turn/{started['turn']}?wait=10")[1]
    assert outcome["reply"] == "Reported." and outcome["applied"] == ["- agent reader (session reader/1): The notes say one."]
    off, root = app.chats["reader/1"], app.chats["ROOT/1"]
    assert (off.uid, off.agent, off.origin, off.source, off.turns) == (None, "reader", "ROOT/1:1", "ROOT/1", 1)
    assert [(m["role"], m["text"]) for m in off.log] == [("user", "Read the notes."), ("ai", "The notes say one.")] and [step["kind"] for step in off.log[1]["steps"]] == ["calls"]
    assert [(m["role"], m["text"]) for m in root.log] == [("user", "What do the notes say?"), ("ai", "Reported.")]
    link = [{key: value for key, value in step.items() if key != "at"} for step in root.log[1]["steps"] if step["kind"] == "agent"]
    assert link == [{"kind": "agent", "uid": None, "name": "reader", "session": "reader/1", "prompt": "Read the notes.", "report": "The notes say one."}]
    assert "notes.txt" not in json.dumps(root.log)  # none of its steps
    assert [(entry["context"], entry["text"]) for entry in ran()[:1]] == [(prompt, "Read the notes.")]  # above the agent's prompt alone

    started = call(base, app, "/api/turn", {**setup, "uid": "LEAF-001", "name": "reader", "text": "Read them again."})[1]  # by the page, as its commit action does
    assert (started["turn"], started["session"], started["chat"]["agent"], started["chat"]["uid"], started["chat"]["from"]) == ("reader/2:1", "reader/2", "reader", None, "LEAF-001/1")
    assert call(base, app, "/api/turn/reader/2:1?wait=10")[1]["reply"] == "Read again."
    leaf = app.chats["LEAF-001/1"]
    assert leaf.log == [{"role": "link", "agent": "reader", "session": "reader/2", "text": "→ reader/2"}] and leaf.turns == 0 and leaf.session is None
    assert started["from"]["log"] == leaf.log and app.chats["reader/2"].origin == "user" and texts(app.chats["reader/2"]) == ["Read them again.", "Read again."]

    more = call(base, app, "/api/turn", {"session": "reader/2", "text": "And now?"})[1]  # the user writes on in it: a further turn above the same prompt
    assert more["turn"] == "reader/2:2" and call(base, app, "/api/turn/reader/2:2?wait=10")[1]["reply"] == "Still one."
    assert ran()[-1]["context"] == prompt and texts(app.chats["reader/2"])[-2:] == ["And now?", "Still one."] and leaf.log[1:] == []
    listed = call(base, app, "/api/chats")[1]
    assert [(address, c["uid"], c["agent"], c["from"], "log" in c) for address, c in listed["chats"].items() if c["uid"] is None] == [
        ("reader/1", None, "reader", "ROOT/1", True), ("reader/2", None, "reader", "LEAF-001/1", True)] and "reader" not in listed["live"]
    assert call(base, app, "/api/chat/reader/1", {"erase": True})[1]["erased"] == "reader/1" and sorted(a for a in app.chats if a.startswith("reader/")) == ["reader/2"]
    assert call(base, app, "/api/turn", {**setup, "uid": "ROOT", "name": "reader", "text": "Count."})[1]["session"] == "reader/3"  # counted per project, never reused
    call(base, app, "/api/turn/reader/3:1?wait=10")


@pytest.mark.syngate("AI_CHAT-SESSION-VERDICT")
def test_an_orchestrator_exchange_appears_only_in_the_served_turns_wire_log(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "run the tests\n", parents=())  # an item in beside the agent: the match agent is asked
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    asked = []

    class Judging:
        label, models, efforts, modes = "Judging", ("model-a",), ("low",), ()

        def dispatch(self, context, text, session=None, agent=None, **kwargs):
            if agent is not None:
                asked.append(agent.name)
                return {"agent": None}, None
            return {"kind": "text", "text": "answered"}, "dag-session"

    app.connectors = {"scripted": Judging()}
    ranked(app, {"default": {"connection": "scripted", "model": "model-a"}, "match": {"connection": "scripted", "model": "model-a"}})
    app.embed = embed
    started = app.start_turn({"connector": "scripted", "model": "model-a", "effort": "low", "uid": "ROOT", "text": "run the tests"})
    assert app.turn_snapshot(started["turn"], wait=5)["reply"] == "answered" and "match" in asked  # judged, and left with the DAG
    listed = app.chats_snapshot()
    assert list(listed["chats"]) == ["ROOT/1"] and app.off_count == 0 and list(app.chats) == ["ROOT/1"]  # never listed among the chats
    log = listed["chats"]["ROOT/1"]["log"]
    assert [(m["role"], m["text"]) for m in log] == [("user", "run the tests"), ("ai", "answered")]
    assert not any(step["kind"] == "agent" for m in log for step in m.get("steps", []))
    entries = app.wire_entries("ROOT/1")["entries"]
    judged = [entry for entry in entries if entry["kind"] == "request" and entry["origin"] == "agent match"]
    assert judged and all(entry["turn"] == "ROOT/1:1" for entry in entries)  # an exchange of the session it serves
    for name in ("match", "scan"):
        with pytest.raises(assassin_ui.ApiError, match="orchestrator agent") as never:
            app.start_turn({"uid": "ROOT", "name": name, "text": "Judge."})
        assert never.value.status == 400
    assert list(app.chats) == ["ROOT/1"]


@pytest.mark.syngate("AI_CHAT-SESSION-MIGRATE")
def test_a_store_of_the_per_item_shape_is_read_as_sessions_numbered_in_start_order_their_turns_and_prune_state_renumbered_from_1(app, syngate_tree):
    syngate_dir, _ = syngate_tree
    ai = lambda text, number: {"role": "ai", "text": text, "turn": number, "time": 1.0, "steps": [{"kind": "text", "text": "thinking", "at": 0.1}]}
    said = lambda text: {"role": "user", "text": text}
    prune = pruning.switch(pruning.new_state(), 7, 1, {"kind": "text", "text": "thinking"}, True)
    old = {"LEAF-001": {"turns": 7, "started": 30.0, "session": "s-live", "session_connector": "echo", "setup": {**SETUP}, "statement": "It shall leaf.", "prune": prune,
                        "reports": ["Report of the background subagent @ROOT:\nDone.\n\n"],
                        "log": [said("Fifth"), ai("fifth reply", 6), said("Sixth"), ai("sixth reply", 7)],
                        "archive": [{"started": 20.0, "log": [said("Fourth"), ai("fourth reply", 4)], "session": "s-two", "setup": {**SETUP, "effort": "high"}, "statement": "It shall leaf."},
                                    {"started": 10.0, "log": [said("First"), ai("first reply", 2), said("Second"), {"role": "error", "text": "boom"}, said("Third"), ai("third reply", 3)],
                                     "session": None, "setup": {**SETUP}, "statement": None}]},
           "ROOT": {"turns": 0, "started": None, "session": None, "setup": {"model": "model-b"}, "statement": None, "log": [], "archive": []},
           "GONE-001": {"turns": 1, "log": [said("Orphan")], "archive": []}}
    app.chats_file.write_text(json.dumps(old))
    again = assassin_ui.AssassinApp(root=app.root, syngate_dir=syngate_dir, cli_prefix=app.cli_prefix)
    assert sorted(again.chats) == ["LEAF-001/1", "LEAF-001/2", "LEAF-001/3"] and again.counters == {"LEAF-001": 3} and again.off_count == 0  # in start order, the live one last
    first, second, live = (again.chats[f"LEAF-001/{number}"] for number in (1, 2, 3))
    assert again.chats["LEAF-001"] is live and (first.started, second.started, live.started) == (10.0, 20.0, 30.0)
    assert [m.get("turn") for m in first.log] == [None, 1, None, None, None, 2] and first.turns == 2  # renumbered from 1 in the order of the log
    assert [m.get("turn") for m in second.log] == [None, 1] and (second.session, second.setup["effort"], second.turns) == ("s-two", "high", 1)
    assert [m.get("turn") for m in live.log] == [None, 1, None, 2] and (live.session, live.turns, live.origin) == ("s-live", 2, "user")
    assert live.prune["switches"] == pruning.switch(pruning.new_state(), 2, 1, {"kind": "text", "text": "thinking"}, True)["switches"]  # what names a turn follows it
    assert live.reports == old["LEAF-001"]["reports"] and first.reports == []
    empty = again.chats["ROOT"]
    assert (empty.number, empty.log, empty.setup) == (None, [], {"model": "model-b"})  # a conversation without messages leaves its setup alone
    again.connectors = {"echo": Scripted()}
    assert again.start_turn({**SETUP, "uid": "LEAF-001", "text": "Seventh"})["turn"] == "LEAF-001/3:3"  # the numbering of the session goes on
    again.turn_snapshot("LEAF-001/3:3", wait=5)
    again.save_chats(force=True)
    stored = json.loads(app.chats_file.read_text())
    assert sorted(stored["sessions"]) == ["LEAF-001/1", "LEAF-001/2", "LEAF-001/3"] and stored["live"] == {"LEAF-001": "LEAF-001/3"} and stored["empty"] == {"ROOT": {"model": "model-b"}}


@pytest.mark.syngate("SYNTHETIC-TOOL-AGENT-STATUS")
def test_an_agent_call_naming_a_session_it_began_tells_its_state_turn_count_and_last_reply_and_with_wait_is_answered_with_its_report(server):
    base, app = server
    status = {"tool": "agent", "session": "LEAF-001/2"}

    def waited(text):
        threading.Timer(0.3, echo.gates["Go."].set).start()  # the subagent ends while the call waits for it
        return calls({**status, "wait": True})

    echo = Keyed(("last reply: reply to Go.", {"kind": "text", "text": "Parent done."}), ("): reply to Go.", calls(status, {"tool": "agent", "session": "LEAF-001/1"}, {"tool": "agent", "session": "ROOT/1"})),
                 ("working, 1 turn", waited), ("started in the background", calls(status)),
                 ("Delegate.", calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Go.", "background": True})), gated=("Go.",))
    app.connectors = {"echo": echo}
    turn(base, app, "LEAF-001", "Mine")  # a session of the item the delegating one did not begin
    outcome = turn(base, app, "ROOT", "Delegate.", modes=["tree"])
    assert outcome["reply"] == "Parent done.", outcome
    heard = [entry["text"] for entry in echo.heard if entry["text"].startswith(synthetic.RESULTS_PREAMBLE)]
    assert heard[0] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-001: started in the background (session LEAF-001/2)"
    assert heard[1] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 (session LEAF-001/2): working, 1 turn"  # told at once, no reply yet
    assert heard[2] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 (session LEAF-001/2): reply to Go."  # awaited: the report of the turn it ran
    assert heard[3].startswith(synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 (session LEAF-001/2): waiting, 1 turn\nlast reply: reply to Go.\n- agent LEAF-001/1 refused: ")
    assert "LEAF-001/1 is no session this session began" in heard[3] and "ROOT/1" not in heard[3].split("refused: ", 1)[1]  # the refusal starts none after it
    assert texts(app.chats["LEAF-001/2"]) == ["Go.", "reply to Go."] and app.chats["LEAF-001/2"].turns == 1 and texts(app.chats["LEAF-001/1"]) == ["Mine", "reply to Mine"]
    steps = [step for step in app.chats["ROOT/1"].log[-1]["steps"] if step["kind"] == "agent"]
    assert [(step["session"], step["report"]) for step in steps] == [("LEAF-001/2", "started in the background (session LEAF-001/2)"), ("LEAF-001/2", "working, 1 turn"),
                                                                     ("LEAF-001/2", "reply to Go."), ("LEAF-001/2", "waiting, 1 turn\nlast reply: reply to Go.")]
    assert synthetic.parse_reply(calls({**status, "wait": True}))[0] == "calls"
    with pytest.raises(synthetic.protocol_error, match="wait must be true or false"):
        synthetic.parse_reply(calls({**status, "wait": "yes"}))

    child, parent = "LEAF-001/3", app.chats["ROOT/1"]
    release, finish, second_open = threading.Event(), threading.Event(), threading.Event()
    report = "The held child finished."

    def held_child(text):
        assert release.wait(30)
        return {"kind": "text", "text": report}

    def second_request(text):
        second_open.set()
        assert finish.wait(30)
        return {"kind": "text", "text": "Second answer."}

    echo = Keyed(("Explicit wait.", calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Held child.", "background": True})),
                 ("Held child.", held_child), ("started in the background", calls({"tool": "agent", "session": child, "wait": True})),
                 ("First question.", {"kind": "text", "text": "First answer."}), ("Second question.", second_request),
                 (report, {"kind": "text", "text": "Report received."}))
    app.connectors = {"echo": echo}
    data = {**SETUP, "session": parent.address, "modes": ["tree"]}
    started = app.start_turn({**data, "text": "Explicit wait."})["turn"]
    try:
        until(lambda: any(s.get("session") == child and s.get("report") is None for s in app.turn_snapshot(started).get("steps", ())))
        app.start_turn({**data, "queue": True, "text": "First question."})
        until(lambda: "First answer." in texts(parent))
        app.start_turn({**data, "queue": True, "text": "Second question."})
        assert second_open.wait(5)
        release.set()
        until(lambda: any(report in entry["text"] for entry in parent.queue))
        assert not any(report in entry["text"] for entry in echo.heard)
        finish.set()
        until(lambda: "Report received." in texts(parent) and not parent.running)
        deliveries = [entry for entry in echo.heard if report in entry["text"]]
        assert len(deliveries) == 1 and child in deliveries[0]["text"] and deliveries[0]["session"] == parent.session
        assert not any(m["role"] == "user" and report in m["text"] for m in parent.log)
    finally:
        release.set()
        finish.set()


@pytest.mark.syngate("SYNTHETIC-TOOL-AGENT-MESSAGE")
def test_an_agent_call_naming_a_session_it_began_with_a_prompt_sends_it_as_the_sessions_next_message_its_next_turn_or_queued_into_the_running_one(server):
    base, app = server
    more = lambda prompt, **marks: {"tool": "agent", "session": "LEAF-001/1", "prompt": prompt, **marks}

    def queued(text):
        threading.Timer(0.3, echo.gates["Slow."].set).start()  # the running turn ends while the queued message waits
        return calls(more("Queued."))

    echo = Keyed(("): reply to Queued.", {"kind": "text", "text": "Parent done again."}), ("started in the background", queued), ("Again.", calls(more("Slow.", background=True))),
                 (" refused: ", {"kind": "text", "text": "Refused."}), ("Too long.", calls(more("Restated. " * 40))), ("Not mine.", calls({"tool": "agent", "session": "ROOT/1", "prompt": "Me."})),
                 ("): reply to More.", {"kind": "text", "text": "Parent done."}), ("): reply to Go.", calls(more("More."))),
                 ("Delegate.", calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Go."})), gated=("Slow.",))
    app.connectors = {"echo": echo}
    outcome = turn(base, app, "ROOT", "Delegate.", modes=["tree"])
    assert outcome["reply"] == "Parent done." and outcome["applied"] == ["- agent LEAF-001 (session LEAF-001/1): reply to Go.", "- agent LEAF-001 (session LEAF-001/1): reply to More."]
    child = app.chats["LEAF-001/1"]
    assert [(m["role"], m["text"], m.get("agent")) for m in child.log] == [("user", "Go.", "ROOT/1:1"), ("ai", "reply to Go.", None), ("user", "More.", "ROOT/1:1"), ("ai", "reply to More.", None)]
    assert child.turns == 2 and sorted(app.chats) == ["LEAF-001/1", "ROOT/1"]  # its next turn: no session begun
    sessions = {entry["text"].rsplit("\n", 1)[-1]: entry["session"] for entry in echo.heard}
    assert sessions["Go."] is None and sessions["More."] == child.session  # it goes on in the connector session the subagent holds

    outcome = turn(base, app, "ROOT", "Again.", modes=["tree"])  # sent while a turn of the session runs: queued into it
    assert outcome["reply"] == "Parent done again." and outcome["applied"] == ["- agent LEAF-001: started in the background (session LEAF-001/1)", "- agent LEAF-001 (session LEAF-001/1): reply to Queued."]
    until(lambda: not child.running and not app.chats["ROOT/1"].agents())
    assert texts(child)[4:] == ["Slow.", "reply to Slow.", "Queued.", "reply to Queued."] and child.turns == 4 and child.queue == []
    for asked, why in (("Too long.", f"at most {assassin_ui.DELEGATION_PROMPT_LIMIT} characters"), ("Not mine.", "ROOT/1 is no session this session began")):
        outcome = turn(base, app, "ROOT", asked, modes=["tree"])
        assert outcome["reply"] == "Refused." and why in outcome["applied"][0] and child.turns == 4

    parent, release = app.chats["ROOT/1"], threading.Event()

    def held(text):
        assert release.wait(30), "child was never released"
        return {"kind": "text", "text": "Released."}

    echo.rules[:0] = [("Hold the child.", calls(more("Stay here.", background=True))), ("Stay here.", held),
                      ("started in the background", calls(more("Follow up."))),
                      ("Answer me first.", {"kind": "text", "text": "Answered first."}),
                      ("reply to Follow up.", {"kind": "text", "text": "Followup received."})]
    call(base, app, "/api/turn", {**SETUP, "session": parent.address, "text": "Hold the child.", "modes": ["tree"]})
    try:
        until(lambda: any(entry["text"] == "Follow up." for entry in child.queue))
        call(base, app, "/api/turn", {**SETUP, "session": parent.address, "text": "Answer me first.", "queue": True})
        until(lambda: "Answered first." in texts(parent))
        assert "Released." not in texts(child) and "Followup received." not in texts(parent)
    finally:
        release.set()
    until(lambda: "Followup received." in texts(parent))
    assert texts(child)[-4:] == ["Stay here.", "Released.", "Follow up.", "reply to Follow up."]
