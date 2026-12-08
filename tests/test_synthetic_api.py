# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin synthetic API: the chats, their turns, the wire log and the model services as the page reads, follows and drives them over
the backend API -- [SYNTHETIC-API-CHATS], [SYNTHETIC-API-CHAT], [SYNTHETIC-API-SERVICES], [SYNTHETIC-API-SUBSCRIBE], [SYNTHETIC-API-SEND],
[SYNTHETIC-API-STOP], [SYNTHETIC-API-RELEASE], [SYNTHETIC-API-WITHDRAW], [SYNTHETIC-API-SETUP], [SYNTHETIC-API-CUTS], [SYNTHETIC-API-REMOVE],
[SYNTHETIC-API-RESET], [SYNTHETIC-API-ERASE], [SYNTHETIC-API-BEGIN], [SYNTHETIC-API-RESUME], [SYNTHETIC-API-PRUNE], [SYNTHETIC-API-SERVICES-RETRY]."""

import threading
import time
import urllib.error

import pytest

import services
import synthetic
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests
from test_agents import Routed, _library_agent, _routed
from test_assassin_ui_api import SETUP, Scripted, held
from wsclient import Socket


def opened(server, **subscription):
    """A greeted synthetic socket, subscribed with `subscription` from the current version where one is given."""
    sock = Socket(server, "synthetic")
    version = sock.hello()["result"]["version"]
    if subscription:
        assert sock.command("subscribe", since=version, **({} if subscription == {"all": True} else subscription))["ok"]
    return sock


def until(sock, found, timeout=5):
    """The first event `found` holds for, the events before it passed by -> (it, the events passed by)."""
    deadline, passed = time.monotonic() + timeout, []
    while True:
        event = sock.next_event(timeout=max(0.01, deadline - time.monotonic()))
        if found(event):
            return event, passed
        passed.append(event)


def done(sock, op, **args):
    """The result of command `op`, which must be answered ok."""
    reply = sock.command(op, **args)
    assert reply["ok"], reply
    return reply["result"]


def refusal(sock, op, **args):
    reply = sock.command(op, **args)
    assert not reply["ok"], reply
    return reply["status"], reply["error"]


def heard(scripted, count=1, timeout=5):
    """Wait until the connector was dispatched `count` times: the turn is out with its connection."""
    deadline = time.monotonic() + timeout
    while len(scripted.heard) < count:
        assert time.monotonic() < deadline, scripted.heard
        time.sleep(0.02)


def ended(app, turn):
    """The outcome of `turn`, awaited."""
    outcome = app.turn_snapshot(turn, wait=10)
    assert not outcome["running"], outcome
    return outcome


def answered(sock, app, uid="LEAF-001", text="First"):
    """Send one message to the live session of `uid` and await its turn -> the turn's outcome."""
    return ended(app, done(sock, "send", uid=uid, text=text, **SETUP)["turn"])


def roles(app, address):
    return [(m["role"], m["text"]) for m in app.chats[address].log]


@pytest.mark.syngate("SYNTHETIC-API-CHATS")
def test_the_chats_snapshot_returns_every_session_at_the_synthetic_version(server):
    base, app = server
    app.connectors = {"echo": Scripted({"kind": "text", "text": "Leaf reply"}, {"kind": "text", "text": "Root reply"})}
    sock = opened(server)
    answered(sock, app)
    answered(sock, app, "ROOT", "Hello root")
    listed = call(base, app, "/api/synthetic/chats")[1]
    assert listed["version"] == app.hub.version("synthetic") > 0  # the component's version, not the chats' own
    assert listed["live"] == {"LEAF-001": "LEAF-001/1", "ROOT": "ROOT/1"} and sorted(listed["chats"]) == ["LEAF-001/1", "ROOT/1"]
    assert [m["text"] for m in listed["chats"]["LEAF-001/1"]["log"]] == ["First", "Leaf reply"] and listed["chats"]["ROOT/1"]["state"] == "waiting"
    assert {key: value for key, value in listed.items() if key != "version"} == {key: value for key, value in app.chats_snapshot().items() if key != "version"}


@pytest.mark.syngate("SYNTHETIC-API-CHAT")
def test_the_session_snapshot_returns_one_session_whole_with_the_running_turns_steps_so_far(server):
    base, app = server
    gate = threading.Event()

    def working(on_step):
        on_step({"kind": "tool", "name": "Grep", "input": {"pattern": "leaf"}, "result": "1 match", "seconds": 0.1, "at": 0.2})
        gate.wait(10)
        return {"kind": "text", "text": "Found"}
    app.connectors = {"echo": (scripted := Scripted(working))}
    sock = opened(server)
    turn = done(sock, "send", uid="LEAF-001", text="Find it", **SETUP)["turn"]
    heard(scripted)
    deadline = time.monotonic() + 5
    while not (whole := call(base, app, "/api/synthetic/chat/LEAF-001/1")[1]).get("steps") and time.monotonic() < deadline:
        time.sleep(0.02)
    assert whole["address"] == "LEAF-001/1" and whole["turn"] == turn and whole["state"] == "working" and whole["version"] == app.hub.version("synthetic")
    assert [m["text"] for m in whole["log"]] == ["Find it"] and [step["name"] for step in whole["steps"]] == ["Grep"]
    gate.set()
    ended(app, turn)
    whole = call(base, app, "/api/synthetic/chat/LEAF-001/1")[1]
    assert [m["text"] for m in whole["log"]] == ["Find it", "Found"] and whole["turn"] is None and "steps" not in whole
    assert [step["name"] for step in whole["log"][1]["steps"]] == ["Grep"]  # the steps logged with the reply
    with pytest.raises(urllib.error.HTTPError) as missing:
        call(base, app, "/api/synthetic/chat/LEAF-001/9")
    assert missing.value.code == 404


def failing(app, down):
    """The app's model services health over one embedding role whose probe fails while `down[0]` holds."""
    def probe(role, locator):
        if down[0]:
            raise OSError("connection refused")
    app.health = services.health(lambda: [("embed", [{"connection": "local", "model": "e5"}])], probe, on_clear=app.services_cleared,
                                 on_fail=app.services_alert)


@pytest.mark.syngate("SYNTHETIC-API-SERVICES")
def test_the_services_snapshot_returns_the_model_services_state_and_their_alert(server):
    base, app = server
    failing(app, [True])
    clear = call(base, app, "/api/synthetic/services")[1]
    assert clear["alert"] is None and clear["services_asked"] is None and clear["chats"] == {}
    app.health.check()
    alerted = call(base, app, "/api/synthetic/services")[1]
    assert alerted["alert"] == "embed → local: connection refused" and alerted["services_asked"] == alerted["alert"]
    assert alerted["failures"] == {"embed": [{"locator": {"connection": "local", "model": "e5"}, "error": "connection refused"}]}
    assert alerted == {**app.services_state(), "version": app.hub.version("synthetic")}


@pytest.mark.syngate("SYNTHETIC-API-SUBSCRIBE")
def test_a_subscription_hears_every_sessions_chat_events_a_sessions_steps_and_wire_entries_and_the_services_alert(server):
    base, app = server
    gate = threading.Event()

    def working(on_step):
        on_step({"kind": "tool", "name": "Grep", "input": {"pattern": "leaf"}, "result": "1 match", "seconds": 0.1, "at": 0.2})
        gate.wait(10)
        return {"kind": "text", "text": "Found"}
    app.connectors = {"echo": (scripted := Scripted(working, {"kind": "text", "text": "Root reply"}))}
    every, one = opened(server, all=True), opened(server, session="LEAF-001/1")
    turn = done(one, "send", uid="LEAF-001", text="Find it", **SETUP)["turn"]
    started, _ = until(one, lambda event: event["event"] == "chat" and event["chat"]["turn"] == turn)
    assert started["session"] == "LEAF-001/1" and started["chat"]["state"] == "working" and started["chat"]["live"] is True
    assert started["chat"]["log_from"] == 0 and started["chat"]["log"] == [{"role": "user", "text": "Find it"}] and started["chat"]["messages"] == 1
    step, wires = until(one, lambda event: event["event"] == "step")
    assert (step["session"], step["turn"], step["index"], step["step"]["name"]) == ("LEAF-001/1", turn, 0, "Grep")
    wire = wires[0] if wires else until(one, lambda event: event["event"] == "wire")[0]
    assert wire["session"] == "LEAF-001/1" and wire["entries"][0]["kind"] == "message" and wire["entries"][0]["n"] == 1
    gate.set()
    ended(app, turn)
    closed, passed = until(one, lambda event: event["event"] == "chat" and event["chat"]["turn"] is None)
    logged = [event["chat"] for event in [*passed, closed] if event["event"] == "chat" and "log" in event["chat"]]
    assert [(chat["log_from"], [m["text"] for m in chat["log"]]) for chat in logged] == [(1, ["Found"])]  # the log from the change on, once
    assert closed["chat"]["state"] == "waiting" and {event["event"] for event in passed} <= {"chat", "wire"}
    read = call(base, app, "/api/synthetic/wire/LEAF-001/1?after=0")[1]
    heard_entries = [entry for event in [wire, *wires[1:], *passed] for entry in event.get("entries", ())]
    assert [entry["n"] for entry in read["entries"]] == [entry["n"] for entry in heard_entries] and read["last"] == read["entries"][-1]["n"]
    assert read["entries"] == heard_entries  # the events carry the entries the wire read gives
    app.wire.append("LEAF-001/1", turn, "dispatch", "orchestrator", "connection echo", {"text": "x" * (app.wire.limit + 1)})
    blob, _ = until(one, lambda event: event["event"] == "wire")
    assert call(base, app, f"/api/synthetic/wire/blob/{blob['entries'][0]['payload']['blob']}")[1]["json"] == {"text": "x" * (app.wire.limit + 1)}

    answered(every, app, "ROOT", "Hello root")  # another session: its chat events reach the subscription of every session alone
    events = []
    while not any(event.get("session") == "ROOT/1" and event["chat"]["turn"] is None and event["chat"]["messages"] == 2 for event in events):
        events.append(every.next_event())
    assert {event["event"] for event in events} == {"chat"} and {event["session"] for event in events} == {"LEAF-001/1", "ROOT/1"}
    assert [event["version"] for event in events] == sorted(event["version"] for event in events)
    with pytest.raises(TimeoutError):
        until(one, lambda event: event.get("session") == "ROOT/1", timeout=0.3)

    failing(app, [True])
    app.health.check()
    for sock in (every, one):  # the alert reaches every subscription, beside the chats it blocks
        alert, passed = until(sock, lambda event: event["event"] == "services")
        assert alert["alert"] == "embed → local: connection refused" and "session" not in alert
        blocked = [event["chat"] for event in passed if event["event"] == "chat" and event["session"] == "LEAF-001/1"]
        assert blocked[-1]["state"] == "blocked" and blocked[-1]["services"] is True and "log" not in blocked[-1]  # the state changed, never the log


@pytest.mark.syngate("SYNTHETIC-API-SEND")
def test_send_starts_a_turn_queues_behind_a_running_one_interrupts_it_and_retries_answered_before_the_turn_is_prepared(server, monkeypatch):
    base, app = server
    gate, prepare = threading.Event(), threading.Event()
    app.connectors = {"echo": (scripted := Scripted(held(gate), synthetic.connection_error("claude exited with 1"), {"kind": "text", "text": "better"}))}
    table = app.mode_table
    monkeypatch.setattr(app, "mode_table", lambda: (prepare.wait(10), table())[1])  # the turn's preparation waits on the test
    sock = opened(server)
    started = time.monotonic()
    assert done(sock, "send", uid="LEAF-001", text="First", **SETUP) == {"session": "LEAF-001/1", "turn": "LEAF-001/1:1"}
    assert time.monotonic() - started < 2 and not scripted.heard  # answered while the turn is still being prepared
    prepare.set()
    heard(scripted)
    assert done(sock, "send", session="LEAF-001/1", text="Second") == {"session": "LEAF-001/1", "queued": 1}  # the round takes nothing in flight
    assert done(sock, "send", uid="LEAF-001", text="Third", interrupt=True) == {"session": "LEAF-001/1", "queued": 2}
    assert app.chats["LEAF-001/1"].turn.stopped  # the interrupt stops the running turn, the queue kept for the next
    gate.set()
    ended(app, "LEAF-001/1:1")
    failed = ended(app, "LEAF-001/1:2")
    assert failed["status"] == 502 and "Second\n\nThird" in scripted.heard[1]["text"]
    assert roles(app, "LEAF-001/1")[2:] == [("user", "Second"), ("user", "Third"), ("error", "claude exited with 1")]
    retried = done(sock, "send", uid="LEAF-001", text="Second\n\nThird", retry=True)
    assert retried == {"session": "LEAF-001/1", "turn": "LEAF-001/1:3"} and ended(app, retried["turn"])["reply"] == "better"
    assert roles(app, "LEAF-001/1")[2:] == [("user", "Second"), ("user", "Third"), ("error", "claude exited with 1"), ("ai", "better")]  # never logged again
    assert refusal(sock, "send", text="Lost") == (400, "name the session: 'session', its address, or 'uid', the item whose live session it is")

    _library_agent(app, "reader", "tools: [files]\n")  # a send naming an agent begins its off-context session, answered before the tree is read
    _routed(app, {"default": {"connection": "routed", "model": "model-a"}}, echo=scripted, routed=Routed())
    loaded, load = threading.Event(), app._load
    monkeypatch.setattr(app, "_load", lambda: (loaded.wait(10), load())[1])
    started = time.monotonic()
    named = done(sock, "send", uid="LEAF-001", name="reader", text="Look.")
    assert time.monotonic() - started < 2 and (named["session"], named["turn"]) == ("reader/1", "reader/1:1")
    assert refusal(sock, "send", uid="NOWHERE", name="reader", text="Look.") == (404, "unknown UID 'NOWHERE'")
    loaded.set()
    assert ended(app, named["turn"])["reply"] == "done"


@pytest.mark.syngate("SYNTHETIC-API-STOP")
def test_stop_ends_the_named_turn_its_queue_withdrawn_or_with_send_sent_as_the_next_turn(server):
    base, app = server
    first, second = threading.Event(), threading.Event()
    app.connectors = {"echo": (scripted := Scripted(held(first), held(second), {"kind": "text", "text": "next"}))}
    sock = opened(server)
    turn = done(sock, "send", uid="LEAF-001", text="First", **SETUP)["turn"]
    heard(scripted)
    done(sock, "send", uid="LEAF-001", text="Queued")
    assert done(sock, "stop", turn=turn) == {"ok": True, "unqueued": ["Queued"]} and app.chats["LEAF-001/1"].queue == []
    first.set()
    assert ended(app, turn)["status"] == 409 and roles(app, "LEAF-001/1")[-1][0] == "stopped"

    turn = done(sock, "send", uid="LEAF-001", text="Again")["turn"]
    heard(scripted, 2)
    done(sock, "send", uid="LEAF-001", text="Sent on")
    assert done(sock, "stop", turn=turn, send=True) == {"ok": True}
    second.set()
    ended(app, turn)
    assert ended(app, "LEAF-001/1:3")["reply"] == "next" and scripted.heard[2]["text"].endswith("Sent on")  # the queue went as the next turn
    assert refusal(sock, "stop", turn="LEAF-001/1:9")[0] == 404


@pytest.mark.syngate("SYNTHETIC-API-RELEASE")
def test_release_answers_what_the_held_turn_asks(server):
    base, app = server
    asking = lambda on_step: {"kind": "text", "text": f"told {app.hold(app.chats['LEAF-001/1'].turn, 'Go on?')}"}
    app.connectors = {"echo": Scripted(asking)}
    sock = opened(server, session="LEAF-001/1")
    turn = done(sock, "send", uid="LEAF-001", text="First", **SETUP)["turn"]
    blocked, _ = until(sock, lambda event: event["event"] == "chat" and event["chat"].get("held"))
    blocked = blocked["chat"]
    assert blocked["held"] == {"turn": turn, "asked": "Go on?"} and blocked["state"] == "blocked" and blocked["asked"] == "Go on?"
    assert refusal(sock, "release", turn=turn) == (400, "'answer' is missing: the answer to what the held turn asks")
    assert done(sock, "release", turn=turn, answer="yes") == {"ok": True}
    assert ended(app, turn)["reply"] == "told yes"
    assert refusal(sock, "release", turn=turn, answer="again") == (409, f"turn {turn} is not held")


@pytest.mark.syngate("SYNTHETIC-API-WITHDRAW")
def test_withdraw_takes_a_queued_message_out_of_the_sessions_queue(server):
    base, app = server
    gate = threading.Event()
    app.connectors = {"echo": (scripted := Scripted(held(gate), {"kind": "text", "text": "next"}))}
    sock = opened(server)
    turn = done(sock, "send", uid="LEAF-001", text="First", **SETUP)["turn"]
    heard(scripted)
    done(sock, "send", uid="LEAF-001", text="Second")
    done(sock, "send", uid="LEAF-001", text="Third")
    assert done(sock, "withdraw", session="LEAF-001/1", index=0) == {"withdrawn": "Second"}
    assert [m["text"] for m in app.chats["LEAF-001/1"].queue] == ["Third"]
    assert refusal(sock, "withdraw", uid="LEAF-001", index=3)[0] == 404
    gate.set()
    ended(app, turn)
    ended(app, "LEAF-001/1:2")
    assert scripted.heard[1]["text"].endswith("Third") and "Second" not in scripted.heard[1]["text"]


@pytest.mark.syngate("SYNTHETIC-API-SETUP")
def test_setup_changes_a_sessions_connector_model_effort_permissions_and_behaviour(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    sock = opened(server, all=True)
    setup = {"connector": "echo", "model": "model-a", "effort": "low", "modes": ["edit"], "recommendations": "ask"}
    assert done(sock, "setup", uid="LEAF-001", **setup) == {"session": "LEAF-001/1"}
    changed, _ = until(sock, lambda event: event["event"] == "chat" and event["session"] == "LEAF-001/1" and event["chat"].get("effort") == "low")
    assert {key: changed["chat"][key] for key in setup} == setup
    whole = call(base, app, "/api/synthetic/chat/LEAF-001/1")[1]
    assert {key: whole[key] for key in setup} == setup
    done(sock, "setup", session="LEAF-001/1", effort="high")
    assert app.chats["LEAF-001"].setup["effort"] == "high"


@pytest.mark.syngate("SYNTHETIC-API-CUTS")
def test_cuts_set_the_spans_of_a_message_folded_out_ending_the_connector_session(server):
    base, app = server
    app.connectors = {"echo": Scripted({"kind": "text", "text": "one two three"})}
    sock = opened(server, session="LEAF-001/1")
    answered(sock, app)
    assert app.chats["LEAF-001/1"].session == "session-1"
    assert done(sock, "cuts", session="LEAF-001/1", index=1, cuts=[[0, 4]]) == {"session": "LEAF-001/1"}
    assert app.chats["LEAF-001/1"].log[1]["cuts"] == [[0, 4]] and app.chats["LEAF-001/1"].session is None
    folded, _ = until(sock, lambda event: event["event"] == "chat" and event["chat"].get("log_from") == 1 and "cuts" in event["chat"]["log"][0])
    assert folded["chat"]["log"][0]["cuts"] == [[0, 4]] and folded["chat"]["session"] is None and folded["chat"]["messages"] == 2
    assert refusal(sock, "cuts", uid="LEAF-001", index=1, cuts="all") == (400, "'cuts' must be a list of [from, to] spans")


@pytest.mark.syngate("SYNTHETIC-API-REMOVE")
def test_remove_drops_a_failed_turns_message_from_the_log(server):
    base, app = server
    app.connectors = {"echo": Scripted(synthetic.connection_error("claude exited with 1"))}
    sock = opened(server)
    assert answered(sock, app)["status"] == 502 and roles(app, "LEAF-001/1") == [("user", "First"), ("error", "claude exited with 1")]
    assert refusal(sock, "remove", uid="LEAF-001", index=0) == (400, "only the message of a failed or stopped turn is removed from the log")
    assert done(sock, "remove", session="LEAF-001/1", index=1) == {"session": "LEAF-001/1"}
    assert roles(app, "LEAF-001/1") == [("user", "First")]


@pytest.mark.syngate("SYNTHETIC-API-RESET")
def test_reset_drops_the_connector_session_keeping_the_log(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    sock = opened(server)
    answered(sock, app)
    assert app.chats["LEAF-001/1"].session == "session-1"
    assert done(sock, "reset", uid="LEAF-001") == {"session": "LEAF-001/1"}
    assert app.chats["LEAF-001/1"].session is None and roles(app, "LEAF-001/1") == [("user", "First"), ("ai", "done")]


@pytest.mark.syngate("SYNTHETIC-API-ERASE")
def test_erase_deletes_a_session_with_its_wire_log(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    sock = opened(server, all=True)
    answered(sock, app)
    assert app.wire.entries("LEAF-001/1")
    assert done(sock, "erase", uid="LEAF-001") == {"erased": "LEAF-001/1", "session": "LEAF-001/2"}
    assert app.wire.entries("LEAF-001/1") == [] and "LEAF-001/1" not in app.chats
    gone, _ = until(sock, lambda event: event.get("gone"))
    assert gone == {"event": "chat", "version": gone["version"], "session": "LEAF-001/1", "gone": True}
    answered(sock, app, "LEAF-001", "Second")
    done(sock, "begin", uid="LEAF-001")  # the second conversation filed behind a new live one
    assert done(sock, "erase", session="LEAF-001/2") == {"erased": "LEAF-001/2", "session": None}
    assert app.wire.entries("LEAF-001/2") == [] and "LEAF-001/2" not in app.chats


@pytest.mark.syngate("SYNTHETIC-API-BEGIN")
def test_begin_starts_a_new_live_session_of_the_item_filing_the_live_one(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    sock = opened(server)
    answered(sock, app)
    assert done(sock, "begin", uid="LEAF-001") == {"session": "LEAF-001/2"}
    listed = call(base, app, "/api/synthetic/chats")[1]
    assert listed["live"]["LEAF-001"] == "LEAF-001/2" and listed["chats"]["LEAF-001/1"]["filed"] is True
    assert refusal(sock, "begin", session="LEAF-001/2") == (400, "name the session: 'uid'")


@pytest.mark.syngate("SYNTHETIC-API-RESUME")
def test_resume_makes_a_filed_session_of_the_item_its_live_one(server):
    base, app = server
    app.connectors = {"echo": Scripted()}
    sock = opened(server)
    answered(sock, app)
    done(sock, "begin", uid="LEAF-001")
    answered(sock, app, "LEAF-001", "Second")
    assert done(sock, "resume", uid="LEAF-001", session="LEAF-001/1") == {"session": "LEAF-001/1"}
    listed = call(base, app, "/api/synthetic/chats")[1]
    assert listed["live"]["LEAF-001"] == "LEAF-001/1" and listed["chats"]["LEAF-001/2"]["filed"] is True
    assert refusal(sock, "resume", uid="LEAF-001", session="LEAF-001/7") == (404, "no session LEAF-001/7 of LEAF-001")


@pytest.mark.syngate("SYNTHETIC-API-PRUNE")
def test_prune_switches_a_step_or_the_reply_of_a_logged_turn_from_the_next_message_on(server):
    base, app = server

    def working(on_step):
        on_step({"kind": "tool", "name": "Grep", "input": {"pattern": "leaf"}, "result": "1 match", "seconds": 0.1, "at": 0.2})
        return {"kind": "text", "text": "Found"}
    app.connectors = {"echo": Scripted(working)}
    sock = opened(server, session="LEAF-001/1")
    answered(sock, app)
    assert done(sock, "prune", uid="LEAF-001", turn=1, step=1, pruned=True) == {"session": "LEAF-001/1"}
    switched, _ = until(sock, lambda event: event["event"] == "chat" and any(step.get("prune_next") for m in event["chat"].get("log", ()) for step in m.get("steps", ())))
    assert switched["chat"]["log_from"] == 1 and "pruned" not in switched["chat"]["log"][-1]["steps"][0]  # the running session is as it was
    assert done(sock, "prune", session="LEAF-001/1", turn=1, step="reply", pruned=True) == {"session": "LEAF-001/1"}
    reply = call(base, app, "/api/synthetic/chat/LEAF-001/1")[1]["log"][-1]
    assert reply["prune_next"] is True and reply["steps"][0]["prune_next"] is True
    assert refusal(sock, "prune", uid="LEAF-001", turn=9, step=1, pruned=True) == (404, "no step 1 of turn 9 in the log of LEAF-001")
    assert refusal(sock, "prune", uid="LEAF-001", turn=1, step=0, pruned=True)[0] == 404


@pytest.mark.syngate("SYNTHETIC-API-SERVICES-RETRY")
def test_services_retry_checks_the_failed_model_services_again(server):
    base, app = server
    down = [True]
    failing(app, down)
    app.health.check()
    sock = opened(server, all=True)
    started = time.monotonic()
    assert done(sock, "services-retry") == {}  # answered at once, the check's outcome an event
    still, _ = until(sock, lambda event: event["event"] == "services")
    assert still["alert"] == "embed → local: connection refused" and time.monotonic() - started < 5
    down[0] = False
    assert done(sock, "services-retry") == {}
    cleared, _ = until(sock, lambda event: event["event"] == "services")
    assert cleared["alert"] is None and cleared["services_asked"] is None and app.services_asked is None
    with pytest.raises(TimeoutError):
        until(sock, lambda event: event["event"] == "services", timeout=0.3)  # told once
