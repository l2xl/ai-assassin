# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin UI: the chat API of the loopback server.

The harness's own Tree permission, the chats kept across server runs, subagent reports mirrored into their items' chats, the
session and chat resets, the retry of a failed turn, the connector's closing usage step and the cancel of a run with its process group."""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error

import pytest

import assassin_ui
import syngatelib
import synthetic
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests

SETUP = {"connector": "echo", "model": "model-a", "effort": "low"}


def calls(*batch):
    return {"kind": "calls", "calls": list(batch)}


class Scripted:
    """Answers the scripted replies in order -- a callable one is given `on_step`, an exception one is raised -- then `done`,
    keeping what every dispatch was handed."""
    label, models, efforts = "Scripted", ("model-a",), ("low",)
    modes = ("edit",)

    def __init__(self, *answers):
        self.answers, self.heard = list(answers), []

    def settings(self):
        return {"label": self.label, "models": [{"id": model, "name": model} for model in self.models], "efforts": list(self.efforts),
                "modes": [{"id": "edit", "label": "Edit files", "hint": "change project files", "default": True}]}

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        self.heard.append({"text": text, "modes": list(modes), "session": session})
        answer = self.answers.pop(0) if self.answers else {"kind": "text", "text": "done"}
        if isinstance(answer, Exception):
            raise answer
        return (answer(on_step) if callable(answer) else answer), f"session-{len(self.heard)}"


def held(gate):
    """A reply given once `gate` is set."""
    return lambda on_step: (gate.wait(10), {"kind": "text", "text": "late"})[1]


def turn(base, app, uid, text, **data):
    """The outcome of one turn of `uid`, awaited."""
    started = call(base, app, "/api/turn", {**SETUP, "uid": uid, "text": text, **data})[1]
    return call(base, app, f"/api/turn/{started['turn']}?wait=10")[1]


def refused(base, app, path, payload):
    with pytest.raises(urllib.error.HTTPError) as denied:
        call(base, app, path, payload)
    return denied.value.code, json.loads(denied.value.read())


def without_at(steps):
    return [{**{key: value for key, value in step.items() if key not in ("at", "seconds")}, **({"steps": without_at(step["steps"])} if "steps" in step else {})}
            for step in steps]


@pytest.mark.syngate("AI_CHAT-PERMISSION-TREE")
def test_tree_edits_are_refused_while_the_tree_edit_permission_is_off_and_a_child_cannot_switch_it_on(server, syngate_tree):
    base, app = server
    add = {"tool": "add", "uid": "NEW-001", "description": "New leaf\n\nIt shall be new."}
    app.connectors = {"echo": (scripted := Scripted(calls({"tool": "query", "uid": "@"}, add), {"kind": "text", "text": "I would add it."}))}
    modes = call(base, app, "/api/tree")[1]["connectors"]["echo"]["modes"]
    assert modes[0] == assassin_ui.TREE_MODE and modes[0]["default"] is True and [mode["id"] for mode in modes] == ["tree", "patch", "edit"]
    outcome = call(base, app, "/api/chat", {**SETUP, "uid": "ROOT", "modes": ["edit"], "text": "Add it."})[1]
    assert outcome["reply"] == "I would add it." and outcome["applied"] == [f"- add NEW-001 refused: {assassin_ui.TREE_REFUSAL}"]  # the query was read but stays out of the reply
    assert scripted.heard[0] == {"text": assassin_ui.TREE_OFF + "\nAdd it.", "modes": ["edit"], "session": None}  # the mode is never sent
    assert scripted.heard[1]["text"].startswith(synthetic.RESULTS_PREAMBLE + "- ROOT: {") and scripted.heard[1]["text"].endswith(f"\n- add NEW-001 refused: {assassin_ui.TREE_REFUSAL}")
    assert "NEW-001" not in app._load() and len(scripted.heard) == 2

    app.connectors = {"echo": (scripted := Scripted(calls(add)))}
    outcome = turn(base, app, "ROOT", "Add it.", modes=["edit", "tree"])
    assert outcome["reply"] == "done" and outcome["applied"] == ["- added NEW-001 under ROOT"] and "NEW-001" in app._load()
    assert scripted.heard[0] == {"text": "Add it.", "modes": ["edit"], "session": None}
    assert scripted.heard[1]["text"] == synthetic.RESULTS_PREAMBLE + "- added NEW-001 under ROOT" and len(scripted.heard) == 2  # the change's result goes back too
    assert outcome["steps"][-1]["kind"] == "calls" and outcome["steps"][-1]["tools"] == ["add"] and outcome["steps"][-1]["lines"] == ["- added NEW-001 under ROOT"]

    child = {"tool": "agent", "uid": "LEAF-001", "prompt": "Add one more", "modes": ["edit", "tree"]}
    denied = f"- add NEW-002 refused: {assassin_ui.TREE_REFUSAL}"
    from test_recommend_turn import answering
    answering(app, "LEAF-001/1", "deny")  # the held call of the delegated session is denied by the user
    app.connectors = {"echo": (scripted := Scripted(calls(child), calls(dict(add, uid="NEW-002")), {"kind": "text", "text": "Could not."}, {"kind": "text", "text": "Reported."}))}
    outcome = turn(base, app, "ROOT", "Delegate.", modes=["edit"])
    assert outcome["reply"] == "Reported." and outcome["applied"] == ["- agent LEAF-001 (session LEAF-001/1): Could not."]
    assert scripted.heard[1]["text"] == assassin_ui.TREE_OFF + "\nAdd one more" and scripted.heard[1]["modes"] == ["edit"] and "NEW-002" not in app._load()
    assert scripted.heard[2]["text"] == synthetic.RESULTS_PREAMBLE + denied  # the child hears its refusal and answers in text
    assert scripted.heard[3]["text"] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 (session LEAF-001/1): Could not."

    call(base, app, "/api/chat/LEAF-001", {"modes": ["edit", "tree"]})  # the item's live session has Tree edit on: the delegated one is another
    answering(app, "LEAF-001/2", "deny")
    app.connectors = {"echo": (scripted := Scripted(calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Add one more"}), calls(dict(add, uid="NEW-003")), {"kind": "text", "text": "Could not."}, {"kind": "text", "text": "Reported."}))}
    started = call(base, app, "/api/turn", {**SETUP, "uid": "ROOT", "text": "Delegate."})[1]  # no modes key at all: Tree edit is off
    outcome = call(base, app, f"/api/turn/{started['turn']}?wait=10")[1]
    assert outcome["reply"] == "Reported." and outcome["applied"] == ["- agent LEAF-001 (session LEAF-001/2): Could not."]
    assert scripted.heard[1]["modes"] == ["edit"] and "NEW-003" not in app._load()

    status, body = refused(base, app, "/api/chat", {**SETUP, "uid": "ROOT", "modes": ["edit"], "text": "  "})
    assert status == 400 and "empty input" in body["error"] and not scripted.heard[4:]  # the read-only notice never stands in for the text


@pytest.mark.syngate("AI_CHAT-PERSIST")
def test_chats_are_kept_in_a_file_next_to_the_tree_across_server_runs_and_dropped_with_their_items(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    stored = lambda: json.loads(app.chats_file.read_text())
    app.connectors = {"echo": Scripted({"kind": "text", "text": "First reply"})}
    turn(base, app, "LEAF-001", "First")
    call(base, app, "/api/chat/LEAF-001", {"effort": "low", "message": {"index": 1, "cuts": [[6, 11]]}})
    deadline = time.monotonic() + 3
    kept = lambda address: stored()["sessions"].get(address, {}) if app.chats_file.is_file() else {}
    while not (len(kept("LEAF-001/1").get("log", [])) == 2 and kept("LEAF-001/1")["log"][1].get("cuts")) and time.monotonic() < deadline:
        time.sleep(0.05)
    record = kept("LEAF-001/1")
    assert isinstance(record.pop("started"), float) and app.chats_file.parent == app.root
    assert record == {"uid": "LEAF-001", "number": 1, "origin": "user", "turns": 1, "session": None, "setup": {**SETUP}, "statement": "It shall leaf.",
                      "log": [{"role": "user", "text": "First"}, {"role": "ai", "text": "First reply", "cuts": [[6, 11]]}]}
    assert {key: value for key, value in stored().items() if key != "sessions"} == {"live": {"LEAF-001": "LEAF-001/1"}, "empty": {}, "counters": {"LEAF-001": 1}, "off_context": 0}
    record["session"] = "session-1"
    app.chats_file.write_text(json.dumps({**stored(), "sessions": {"LEAF-001/1": record}}))

    again = assassin_ui.AssassinApp(root=app.root, syngate_dir=syngate_dir, cli_prefix=app.cli_prefix)
    again.connectors = {"echo": (scripted := Scripted({"kind": "text", "text": "Second reply"}))}
    restored = again.chats_snapshot()
    assert restored["live"] == {"LEAF-001": "LEAF-001/1"} and list(restored["chats"]) == ["LEAF-001/1"]
    restored = restored["chats"]["LEAF-001/1"]
    assert (restored["log"], restored["session"], restored["effort"], restored["turn"]) == (record["log"], "session-1", "low", None)
    assert again.start_turn({"uid": "LEAF-001", "text": "Second", **SETUP})["turn"] == "LEAF-001/1:2"  # the numbering of the session goes on
    assert again.turn_snapshot("LEAF-001/1:2", wait=5)["reply"] == "Second reply" and scripted.heard[0]["session"] == "session-1"
    again.save_chats()

    gone = {"uid": "GONE-001", "number": 1, "log": [{"role": "user", "text": "Orphan"}]}
    off = {"agent": "explore", "from": "LEAF-001/1", "number": 3, "log": [{"role": "user", "text": "Where?"}]}
    app.chats_file.write_text(json.dumps({**stored(), "sessions": {**stored()["sessions"], "GONE-001/1": gone, "explore/3": off}}))
    reread = assassin_ui.AssassinApp(root=app.root, syngate_dir=syngate_dir)
    assert sorted(reread.chats) == ["LEAF-001/1", "explore/3"] and reread.off_count == 3  # an item no longer in the tree; an off-context session is kept

    gate = threading.Event()
    app.connectors = {"echo": Scripted(held(gate))}
    running = call(base, app, "/api/turn", {**SETUP, "uid": "ROOT", "text": "Slow"})[1]["turn"]
    app.save_chats()
    root = kept("ROOT/1")
    assert isinstance(root.pop("started"), float)
    assert root == {"uid": "ROOT", "number": 1, "origin": "user", "turns": 1, "log": [{"role": "user", "text": "Slow"}], "session": None, "setup": {**SETUP},
                    "statement": "Root branch"}  # never a running turn
    gate.set()
    assert call(base, app, f"/api/turn/{running}?wait=5")[1]["reply"] == "late"

    call(base, app, "/api/delete/LEAF-001", {})
    listed = call(base, app, "/api/chats")[1]
    assert sorted(listed["chats"]) == ["ROOT/1"] and listed["live"] == {"ROOT": "ROOT/1"}
    app.save_chats()
    assert sorted(stored()["sessions"]) == ["ROOT/1"] and stored()["live"] == {"ROOT": "ROOT/1"}


@pytest.mark.syngate("AI_CHAT-AGENT-MIRROR")
def test_the_session_that_started_a_subagent_holds_the_agent_step_naming_its_session_with_the_report_and_never_its_transcript(server, syngate_tree):
    base, app = server
    gate, running = threading.Event(), []

    def working(on_step):
        on_step({"kind": "tool", "name": "Grep", "input": {"pattern": "leaf"}, "result": "1 match", "seconds": 0.3, "at": 0.5})
        with app._chat_lock:
            running.append([dict(step) for step in app.chats["ROOT"].turn.steps if step["kind"] == "agent"])
        gate.wait(5)
        return {"kind": "text", "text": "did it"}

    app.connectors = {"echo": Scripted(calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Do the leaf"}), working, {"kind": "text", "text": "All checked."})}
    started = call(base, app, "/api/turn", {**SETUP, "uid": "ROOT", "text": "Check everything."})[1]
    deadline = time.monotonic() + 5
    while not running and time.monotonic() < deadline:
        time.sleep(0.02)
    link = {"kind": "agent", "uid": "LEAF-001", "session": "LEAF-001/1", "prompt": "Do the leaf"}
    assert [{key: step[key] for key in ("kind", "uid", "session", "prompt", "report")} for step in running[0]] == [{**link, "report": None}]  # while it runs
    gate.set()
    outcome = call(base, app, f"/api/turn/{started['turn']}?wait=10")[1]
    chats = call(base, app, "/api/chats")[1]["chats"]
    assert outcome["reply"] == "All checked." and outcome["applied"] == ["- agent LEAF-001 (session LEAF-001/1): did it"] and sorted(chats) == ["LEAF-001/1", "ROOT/1"]
    assert [(m["role"], m["text"]) for m in chats["ROOT/1"]["log"]] == [("user", "Check everything."), ("ai", "All checked.")]
    steps = chats["ROOT/1"]["log"][1]["steps"]
    assert [{key: value for key, value in step.items() if key != "at"} for step in steps if step["kind"] == "agent"] == [{**link, "report": "did it"}]
    assert "Grep" not in json.dumps(chats["ROOT/1"]) and "Grep" not in json.dumps(outcome)  # nothing of the subagent's steps
    child = call(base, app, "/api/chat/LEAF-001/1")[1]
    assert [(m["role"], m["text"], m.get("agent")) for m in child["log"]] == [("user", "Do the leaf", "ROOT/1:1"), ("ai", "did it", None)]
    assert [step["name"] for step in child["log"][1]["steps"] if step["kind"] == "tool"] == ["Grep"] and child["origin"] == "ROOT/1:1"


@pytest.mark.syngate("AI_CHAT-RESET", "api")
def test_a_reset_keeps_the_log_and_drops_the_session_an_erase_drops_both_and_a_running_turn_refuses_either(server):
    base, app = server
    app.connectors = {"echo": (scripted := Scripted())}
    turn(base, app, "LEAF-001", "First")
    status, reset = call(base, app, "/api/chat/LEAF-001", {"reset": True})
    assert status == 200 and reset["session"] is None and [m["text"] for m in reset["log"]] == ["First", "done"] and reset["version"] == app.chats_version
    turn(base, app, "LEAF-001", "Second")
    assert scripted.heard[1] == {"session": None, "modes": [], "text": synthetic.HISTORY_PREAMBLE + "user: First\nassistant: done\n\n" + assassin_ui.TREE_OFF + "\nSecond"}
    assert call(base, app, "/api/chats")[1]["chats"]["LEAF-001/1"]["session"] == "session-2"  # the next turn opened a new one

    gate = threading.Event()
    app.connectors = {"echo": Scripted(held(gate))}
    running = call(base, app, "/api/turn", {**SETUP, "uid": "LEAF-001", "text": "Slow"})[1]["turn"]
    for change in ({"reset": True}, {"erase": True}, {"message": {"index": 0, "cuts": [[0, 2]]}}):
        status, body = refused(base, app, "/api/chat/LEAF-001", change)
        assert status == 409 and body["error"] == "a turn of LEAF-001 is running; change the exchange once it ends", change
    assert call(base, app, "/api/chat/LEAF-001", {"effort": "low"})[1]["effort"] == "low"  # the setup is not the exchange
    gate.set()
    assert call(base, app, f"/api/turn/{running}?wait=5")[1]["reply"] == "late"
    assert call(base, app, "/api/chat/LEAF-001", {"message": {"index": 0, "cuts": [[0, 2]]}})[1]["session"] is None
    erased = call(base, app, "/api/chat/LEAF-001", {"erase": True})[1]
    assert (erased["log"], erased["session"]) == ([], None)


@pytest.mark.syngate("AI_CHAT-CONVERSATIONS", "api")
def test_a_new_conversation_files_the_live_session_and_a_filed_one_resumes_as_the_live_one_the_delegated_sessions_listed_with_who_began_them(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    app.connectors = {"echo": (scripted := Scripted())}
    listed = lambda: call(base, app, "/api/chats")[1]
    filed = lambda: [(address, c["title"], c["messages"], c["origin"]) for address, c in listed()["chats"].items() if c.get("filed") and c["uid"] == "LEAF-001"]
    turn(base, app, "LEAF-001", "First")
    begun = call(base, app, "/api/chat/LEAF-001", {"begin": True})[1]
    assert (begun["log"], begun["session"], begun["started"], begun["effort"]) == ([], None, None, "low")  # the setup stays with the live one
    assert (begun["address"], begun["number"]) == ("LEAF-001/2", None) and listed()["live"]["LEAF-001"] == "LEAF-001/2"  # the address its first message gives it
    assert filed() == [("LEAF-001/1", "First", 2, "user")] and isinstance(listed()["chats"]["LEAF-001/1"]["started"], float) and "log" not in listed()["chats"]["LEAF-001/1"]
    assert call(base, app, "/api/chat/LEAF-001", {"begin": True})[1]["address"] == "LEAF-001/2" and len(filed()) == 1  # an empty live session is reused, never filed
    assert turn(base, app, "LEAF-001", "Second", modes=["edit"])["turn"] == "LEAF-001/2:1"
    assert scripted.heard[1]["session"] is None  # a new conversation, a new connector session
    for missing in ("LEAF-001/5", "ROOT/1", 0):
        status, body = refused(base, app, "/api/chat/LEAF-001", {"resume": missing})
        assert status == 404 and body["error"] == f"no session {missing} of LEAF-001"
    resumed = call(base, app, "/api/chat/LEAF-001", {"resume": "LEAF-001/1"})[1]
    assert ([m["text"] for m in resumed["log"]], resumed["session"], resumed.get("modes")) == (["First", "done"], "session-1", None)  # the first conversation, its session and setup
    assert filed() == [("LEAF-001/2", "Second", 2, "user")] and listed()["live"]["LEAF-001"] == "LEAF-001/1"  # the live one filed in its place
    assert turn(base, app, "LEAF-001", "Third")["turn"] == "LEAF-001/1:2"
    assert scripted.heard[2]["session"] == "session-1"  # the resumed conversation goes on
    assert listed()["chats"]["LEAF-001/1"]["log"][-1]["text"] == "done"
    whole = call(base, app, "/api/chat/LEAF-001/2")[1]  # a filed session is read whole by its address
    assert ([m["text"] for m in whole["log"]], whole["session"], whole["modes"], whole["state"]) == (["Second", "done"], "session-2", ["edit"], "waiting")

    turn(base, app, "ROOT", "Delegate.", modes=["tree"]) if scripted.answers.append(calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Do it."})) is None else None
    assert filed() == [("LEAF-001/2", "Second", 2, "user"), ("LEAF-001/3", "Do it.", 2, "ROOT/1:1")]  # a delegated session is listed with the turn that began it
    assert listed()["live"]["LEAF-001"] == "LEAF-001/1"

    gate = threading.Event()
    app.connectors = {"echo": Scripted(held(gate))}
    running = call(base, app, "/api/turn", {**SETUP, "uid": "LEAF-001", "text": "Slow"})[1]["turn"]
    for change in ({"begin": True}, {"resume": "LEAF-001/2"}):
        status, body = refused(base, app, "/api/chat/LEAF-001", change)
        assert status == 409 and body["error"] == "a turn of LEAF-001 is running; change the exchange once it ends", change
    status, body = refused(base, app, "/api/chat/LEAF-001/2", {"begin": True})
    assert status == 400 and "address it by the item's UID" in body["error"]  # the live session's alone
    gate.set()
    assert call(base, app, f"/api/turn/{running}?wait=5")[1]["reply"] == "late"

    app.save_chats()
    again = assassin_ui.AssassinApp(root=app.root, syngate_dir=syngate_dir, cli_prefix=app.cli_prefix)
    kept = again.chats_snapshot()
    assert [m["text"] for m in kept["chats"]["LEAF-001/1"]["log"]][:2] == ["First", "done"] and kept["chats"]["LEAF-001/2"]["title"] == "Second"  # the sessions survive a restart
    assert (again.chats["LEAF-001/2"].session, again.chats["LEAF-001/2"].setup["modes"], again.chats["LEAF-001/3"].origin) == ("session-2", ["edit"], "ROOT/1:1")
    erased = call(base, app, "/api/chat/LEAF-001", {"erase": True})[1]
    assert erased["log"] == [] and erased["address"] == "LEAF-001/4" and [entry[0] for entry in filed()] == ["LEAF-001/2", "LEAF-001/3"]  # the filed ones stay, no number reused
    assert call(base, app, "/api/chat/LEAF-001/2", {"erase": True})[1] == {"ok": True, "erased": "LEAF-001/2", "version": app.chats_version}
    assert [entry[0] for entry in filed()] == ["LEAF-001/3"]


@pytest.mark.syngate("AI_CHAT-STATEMENT-CHANGE")
def test_a_turn_after_the_anchored_statement_changed_is_headed_by_a_logged_message_quoting_it(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    app.connectors = {"echo": (scripted := Scripted())}
    note = lambda statement: assassin_ui.STATEMENT_NOTE.format(uid="LEAF-001", statement=statement)
    live = lambda listed: listed["chats"][listed["live"]["LEAF-001"]]  # the item's live session
    logged = lambda: [(m["text"], m.get("statement", False)) for m in live(call(base, app, "/api/chats")[1])["log"] if m["role"] == "user"]
    turn(base, app, "LEAF-001", "First", modes=["tree"])
    turn(base, app, "LEAF-001", "Second", modes=["tree"])
    assert [h["text"] for h in scripted.heard] == ["First", "Second"]  # unchanged: nothing announced
    call(base, app, "/api/item/LEAF-001", {"description": "It shall leaf in the page.\n", "base": {"description": "It shall leaf.\n"}})
    turn(base, app, "LEAF-001", "Third", modes=["tree"])
    assert scripted.heard[-1]["text"] == note("It shall leaf in the page.") + "\n\nThird" and scripted.heard[-1]["session"] == "session-2"
    assert logged()[-2:] == [(note("It shall leaf in the page."), True), ("Third", False)]
    make_item(syngate_dir, "LEAF-001", "It shall leaf on disk.\n", parents=("ROOT",), tests=None)
    turn(base, app, "LEAF-001", "Fourth", modes=["tree"])
    assert scripted.heard[-1]["text"] == note("It shall leaf on disk.") + "\n\nFourth"
    turn(base, app, "LEAF-001", "It shall leaf on disk.", statement=True, modes=["tree"])  # the editor's send into a conversation holding messages
    assert scripted.heard[-1]["text"] == note("It shall leaf on disk.") and logged()[-1] == (note("It shall leaf on disk."), True)
    turn(base, app, "LEAF-001", "It shall leaf on disk.", statement=True, fresh=True, modes=["tree"])  # the first message of a new conversation
    assert scripted.heard[-1] == {"text": "It shall leaf on disk.", "session": None, "modes": []} and logged() == []
    app.save_chats()
    again = assassin_ui.AssassinApp(root=app.root, syngate_dir=syngate_dir, cli_prefix=app.cli_prefix)
    assert again.chats["LEAF-001"].statement == "It shall leaf on disk." and again.chats["LEAF-001/1"].statement == "It shall leaf on disk."


@pytest.mark.syngate("AI_CHAT-RETRY", "api")
def test_a_retry_resends_the_last_user_text_without_logging_it_again_and_a_failed_turns_message_can_be_removed(server):
    base, app = server
    app.connectors = {"echo": (scripted := Scripted({"kind": "text", "text": "fine"}, synthetic.connection_error("claude exited with 1"), {"kind": "text", "text": "better"}))}
    turn(base, app, "LEAF-001", "First")
    failed = turn(base, app, "LEAF-001", "Second")
    roles = lambda: [(m["role"], m["text"]) for m in call(base, app, "/api/chats")[1]["chats"]["LEAF-001/1"]["log"]]
    assert failed["status"] == 502 and roles() == [("user", "First"), ("ai", "fine"), ("user", "Second"), ("error", "claude exited with 1")]
    retried = turn(base, app, "LEAF-001", "Second", retry=True)
    assert retried["reply"] == "better" and roles() == [("user", "First"), ("ai", "fine"), ("user", "Second"), ("error", "claude exited with 1"), ("ai", "better")]
    assert [(h["text"].rpartition("\n")[2], h["session"]) for h in scripted.heard[1:]] == [("Second", "session-1"), ("Second", "session-1")]  # the same session, once more
    assert call(base, app, "/api/chat/LEAF-001", {"message": {"index": 3, "remove": True}})[1]["log"][3] == {"role": "ai", "text": "better"}
    status, body = refused(base, app, "/api/chat/LEAF-001", {"message": {"index": 3, "remove": True}})
    assert status == 400 and "failed or stopped" in body["error"] and len(roles()) == 4
    status, body = refused(base, app, "/api/chat/LEAF-001", {"message": {"index": "x", "cuts": []}})
    assert (status, body["error"]) == (400, "'index' must be a number")


@pytest.mark.syngate("AI_CHAT-SEND-SAVED")
def test_a_message_whose_turn_fails_to_be_prepared_stays_in_the_log_under_the_error_and_a_retry_sends_it(server, monkeypatch):
    base, app = server
    app.connectors = {"echo": (scripted := Scripted({"kind": "text", "text": "fine"}, {"kind": "text", "text": "sent"}))}
    turn(base, app, "LEAF-001", "First")

    def broken(chat):
        raise KeyError("message")
    monkeypatch.setattr(app, "_replay", broken)
    status, body = refused(base, app, "/api/turn", {**SETUP, "uid": "LEAF-001", "text": "Second"})
    roles = lambda log: [(m["role"], m["text"]) for m in log]
    assert status == 500 and "KeyError" in body["error"] and roles(body["chat"]["log"])[2:] == [("user", "Second"), ("error", body["error"])]
    assert roles(call(base, app, "/api/chats")[1]["chats"]["LEAF-001/1"]["log"]) == roles(body["chat"]["log"]) and len(scripted.heard) == 1  # the AI not called
    monkeypatch.undo()
    retried = turn(base, app, "LEAF-001", "Second", retry=True)
    assert retried["reply"] == "sent" and scripted.heard[1]["text"].rpartition("\n")[2] == "Second"
    assert roles(call(base, app, "/api/chats")[1]["chats"]["LEAF-001/1"]["log"])[2:] == [("user", "Second"), ("error", body["error"]), ("ai", "sent")]


@pytest.mark.syngate("AI_CHAT-CONTROLS-FOLD-KEEP", "cuts")
def test_cuts_are_merged_and_clipped_the_kept_text_travels_and_a_stored_dropped_mark_reads_as_a_whole_cut(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    app.connectors = {"echo": (scripted := Scripted({"kind": "text", "text": "one two three four five"}, {"kind": "text", "text": "again"}))}
    turn(base, app, "LEAF-001", "First")
    log = call(base, app, "/api/chat/LEAF-001", {"message": {"index": 1, "cuts": [[14, 30], [8, 14], [-2, 3], [5, 5], ["x", 1], [1, 2]]}})[1]["log"]
    assert log[1]["cuts"] == [[0, 3], [8, 23]] and app.chats["LEAF-001"].kept()[1] == {"role": "ai", "text": " two "}  # sorted, merged where they touch, clipped, the malformed left out
    turn(base, app, "LEAF-001", "Second")
    assert scripted.heard[1] == {"session": None, "modes": [], "text": synthetic.HISTORY_PREAMBLE + "user: First\nassistant:  two \n\n" + assassin_ui.TREE_OFF + "\nSecond"}  # the kept text heads the new session
    status, body = refused(base, app, "/api/chat/LEAF-001", {"message": {"index": 1, "cuts": "all"}})
    assert status == 400 and body["error"] == "'cuts' must be a list of [from, to] spans"
    legacy = app.root / "legacy"
    legacy.mkdir()
    (legacy / assassin_ui.CHATS_FILE).write_text(json.dumps({"LEAF-001": {"turns": 1, "setup": {}, "session": None, "log": [
        {"role": "user", "text": "Old", "folded": True}, {"role": "ai", "text": "Reply", "dropped": True}, {"role": "ai", "text": "Kept", "cuts": [[9, 2], [0, 1]]}]}}))
    restored = assassin_ui.AssassinApp(root=legacy, syngate_dir=syngate_dir, cli_prefix=app.cli_prefix).chats["LEAF-001"]
    assert restored.log == [{"role": "user", "text": "Old"}, {"role": "ai", "text": "Reply", "cuts": [[0, 5]]}, {"role": "ai", "text": "Kept", "cuts": [[0, 1]]}]  # a record from before cuts
    assert restored.kept() == [{"role": "user", "text": "Old"}, {"role": "ai", "text": "ept"}]


# Stub `claude` closing its turn with a result event carrying the cost fields when told to, else bare.
STUB_COSTED = """
import json, sys
prompt = json.loads(sys.stdin.readline())["message"]["content"]
result = {"type": "result", "subtype": "success", "is_error": False, "result": "Done.", "session_id": "session-c",
          "structured_output": {"kind": "text", "text": "Done."}}
if "costed" in prompt:
    result.update(duration_ms=1530, total_cost_usd=0.0123, usage={"input_tokens": 12, "cache_creation_input_tokens": 1000, "cache_read_input_tokens": 218, "output_tokens": 45})
print(json.dumps(result))
"""


@pytest.mark.syngate("AI_CHAT-TURN-COST", "api")
def test_the_claude_code_connector_closes_a_turn_with_a_usage_step_from_the_result_event(tmp_path):
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_COSTED)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    steps = []
    answer, session = connector.dispatch("", "costed", on_step=steps.append)
    assert (answer, session) == ({"kind": "text", "text": "Done."}, "session-c")
    assert steps[-1] == {"kind": "usage", "seconds": 1.53, "cost_usd": 0.0123, "input_tokens": 1230, "output_tokens": 45, "at": steps[-1]["at"]}
    assert isinstance(steps[-1]["at"], float) and [step["kind"] for step in steps] == ["usage"]
    steps.clear()
    assert connector.dispatch("", "bare", on_step=steps.append)[0] == {"kind": "text", "text": "Done."} and steps == []


# Stub run holding a child of its own, printing the child's pid, so a cancel is seen to take the whole process group.
STUB_FAMILY = [sys.executable, "-c", "import subprocess, sys, time; child = subprocess.Popen(['sleep', '30']); print('child', child.pid); sys.stdout.flush(); time.sleep(30)"]


def _alive(pid):
    try:
        return "State:\tZ" not in (open(f"/proc/{pid}/status").read() if os.path.exists(f"/proc/{pid}/status") else "State:\tZ")
    except OSError:
        return False


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "cancel")
def test_a_cancelled_run_ends_with_its_whole_process_group_and_the_api_answers_bad_input_and_failures_as_json(server, monkeypatch):
    base, app = server
    app.cli_prefix = STUB_FAMILY
    job = call(base, app, "/api/run", {"action": "clear", "uids": ["LEAF-001"]})[1]["job"]
    snapshot = lambda: call(base, app, f"/api/job/{job}")[1]
    deadline = time.monotonic() + 5
    while not snapshot()["lines"] and time.monotonic() < deadline:
        time.sleep(0.05)
    child = int(snapshot()["lines"][0].split()[1])
    assert _alive(child) and refused(base, app, "/api/job/999/cancel", {})[0] == 404
    assert call(base, app, f"/api/job/{job}/cancel", {})[1] == {"ok": True}
    deadline = time.monotonic() + 6
    while (snapshot()["running"] or _alive(child)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert snapshot()["running"] is False and snapshot()["returncode"] != 0 and not _alive(child)

    with pytest.raises(urllib.error.HTTPError) as bad:
        call(base, app, "/api/chats?since=x")
    assert bad.value.code == 400 and json.loads(bad.value.read()) == {"error": "'since' must be a number"}
    with pytest.raises(urllib.error.HTTPError) as bad:
        call(base, app, "/api/turn/LEAF-001/1:1?wait=soon")
    assert bad.value.code == 400 and json.loads(bad.value.read()) == {"error": "'wait' must be a number"}
    monkeypatch.setattr(app, "build_model", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(urllib.error.HTTPError) as crashed:
        call(base, app, "/api/tree")
    assert crashed.value.code == 500 and json.loads(crashed.value.read()) == {"error": "RuntimeError: boom"}


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "pending")
def test_a_review_run_stamps_only_the_items_whose_own_review_does_not_stand_and_is_refused_where_none_does(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    standing = syngatelib.Item(uid="BRANCH-A", path=syngate_dir / "BRANCH-A.yml", description="Standing\n\nIt shall stand.\n", parents=["ROOT"])
    standing.reviewed = syngatelib.compute_stamp(standing)
    syngatelib.write_item(standing)
    syngatelib.write_item(syngatelib.Item(uid="BRANCH-B", path=syngate_dir / "BRANCH-B.yml", description="Edited since\n\nIt shall move.\n", parents=["ROOT"], reviewed="b" * 64))
    job = call(base, app, "/api/run", {"action": "review", "uids": ["ROOT"]})[1]["job"]
    body = call(base, app, f"/api/job/{job}/events?token={app.token}", token=False, raw=True)[1].decode()
    assert "stub: review BRANCH-B LEAF-001 ROOT --build-dir" in body  # BRANCH-A's stamp stands, BRANCH-B's no longer matches
    status, refusal = refused(base, app, "/api/run", {"action": "review", "uids": ["BRANCH-A"]})
    assert (status, refusal["error"]) == (400, "nothing under BRANCH-A needs review")


@pytest.mark.syngate("AI_CHAT-MENTION-HINT", "api")
def test_the_project_files_endpoint_lists_tracked_files_else_a_bounded_walk_inside_the_project_behind_the_token(server, tmp_path, tmp_path_factory, monkeypatch):
    base, app = server
    outside = tmp_path_factory.mktemp("outside") / "secret.txt"
    outside.write_text("secret\n")
    for name in ("README.md", "src/main.py", "src/deep/util.py", "node_modules/pkg/index.js", ".venv/lib/mod.py", ".git/config", "cmake-build-debug/out.o", "__pycache__/x.pyc"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n")
    (tmp_path / "escape.txt").symlink_to(outside)
    with pytest.raises(urllib.error.HTTPError) as missing:
        call(base, app, "/api/files", token=False)
    assert missing.value.code == 401

    app.git = False
    listed = call(base, app, "/api/files")[1]
    assert listed["files"] == sorted(["README.md", "src/main.py", "src/deep/util.py"]) and listed["truncated"] is False  # the item files under syngate/ are not offered
    monkeypatch.setattr(assassin_ui, "FILES_LIMIT", 2)
    capped = call(base, app, "/api/files")[1]
    assert len(capped["files"]) == 2 and capped["truncated"] is True
    monkeypatch.undo()

    if shutil.which("git") is None:
        return
    git = lambda *args: subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    for name in ("README.md", "src/main.py", "escape.txt", "node_modules/pkg/index.js"):
        git("add", "-f", name)
    (tmp_path / "gone.txt").write_text("x\n")
    git("add", "gone.txt")
    (tmp_path / "gone.txt").unlink()
    app.detect_git()
    assert app.git is True
    tracked = call(base, app, "/api/files")[1]["files"]
    assert tracked == ["README.md", "node_modules/pkg/index.js", "src/main.py"]  # tracked files only: no untracked, deleted or outside-pointing ones


@pytest.mark.syngate("AI_CHAT-REPLY-TEXT")
def test_the_reply_is_the_ais_text_alone_and_the_applied_lines_tallied_go_only_where_a_model_reads_the_outcome_without_the_log(server, syngate_tree):
    base, app = server
    edit = {"tool": "edit", "uid": "LEAF-001", "description": "It shall leaf again.\n"}
    app.connectors = {"echo": Scripted(calls(edit, edit, {"tool": "query", "uid": "@"}), calls(dict(edit, uid="ROOT"), edit, {"tool": "query", "uid": "@"}), {"kind": "text", "text": "Done."})}
    outcome = turn(base, app, "ROOT", "Edit it.", modes=["tree"])
    assert outcome["reply"] == "Done." and outcome["applied"] == ["- edited LEAF-001 (×3)", "- edited ROOT"]  # in the order first said; what was read stays out
    assert [step["lines"] for step in outcome["steps"] if step["kind"] == "calls"][0][:2] == ["- edited LEAF-001", "- edited LEAF-001"]  # the log keeps every call
    assert app.chats["ROOT"].log[-1]["text"] == "Done." and app.chats["ROOT"].kept()[-1]["text"] == "- edited LEAF-001 (×3)\n- edited ROOT\nDone."
    assert assassin_ui.told(outcome) == "- edited LEAF-001 (×3)\n- edited ROOT\nDone." and assassin_ui.tallied(["- a", "- b", "- a"]) == ["- a (×2)", "- b"]

    app.connectors = {"echo": (scripted := Scripted(calls({"tool": "agent", "uid": "LEAF-001", "prompt": "Edit the leaf"}), calls(edit), {"kind": "text", "text": "Edited."}, {"kind": "text", "text": "Reported."}))}
    outcome = turn(base, app, "ROOT", "Delegate.", modes=["tree"])
    assert outcome["reply"] == "Reported." and app.chats["LEAF-001/1"].log[-1]["text"] == "Edited."  # the child's reply is its own text alone
    assert scripted.heard[3]["text"] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 (session LEAF-001/1): Edited.\nChanged items: LEAF-001 changed"  # the parent model is told what the child changed
