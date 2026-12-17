# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The pure part of agent match (ORCHESTRATOR-MATCH, ORCHESTRATOR-MATCH-GATE, ORCHESTRATOR-ORIGIN): the gate over an injected embedding,
the match agent's confirmation over an injected judge and the origins a match is tried for; and the session a matched message begins
(ORCHESTRATOR-MATCH-LOG)."""

import json
import types

import pytest

import assassin_ui
import matching
import synthetic
from conftest import ranked


def agent(name, examples, schema=None, description=""):
    return synthetic.prompt(name, "agent", description or f"the {name} agent", False, "", examples=tuple(examples), schema=schema)


AGENTS = {"test": agent("test", ["run the tests"]), "commit": agent("commit", ["commit the changes"]),
          "match": agent("match", ["run the tests"], schema={"type": "object"})}
ITEMS = {"Q": types.SimpleNamespace(uid="Q", description="Queue\nholds the queue test", parents=[], sources=[])}
WORDS = ("run", "tests", "commit", "queue", "fail")


def embed(texts, calls=None):
    if calls is not None:
        calls.append(list(texts))
    return [[text.lower().count(word) for word in WORDS] for text in texts]


@pytest.mark.syngate("ORCHESTRATOR-MATCH-GATE")
def test_gate_selects_an_agent_alone_above_the_threshold_and_judges_only_the_agents_among_several():
    calls = []
    assert matching.gate(ITEMS, AGENTS, "run the tests", lambda texts: embed(texts, calls)) == (["test"], 0)
    assert len(calls) == 1 and calls[0][0] == "run the tests"
    assert matching.gate(ITEMS, AGENTS, "why does the queue test fail", embed, threshold=0.5) == ([], 1)
    assert matching.gate(ITEMS, {"plain": agent("plain", [])}, "anything", lambda texts: pytest.fail("embedded")) == ([], 0)
    judged = []

    def judge(match_agent, data):
        judged.append((match_agent.schema["properties"]["agent"]["enum"], json.loads(data)))
        return {"agent": "commit"}
    assert matching.match(MATCH, ITEMS, AGENTS, "run the tests", [], embed, judge) == "test" and judged == []  # alone: no model asked
    assert matching.match(MATCH, ITEMS, AGENTS, "why does the queue test fail", [], embed, judge, threshold=0.5) is None and judged == []
    assert matching.match(MATCH, ITEMS, AGENTS, "commit and run the tests", [], embed, judge, threshold=0.5) == "commit"
    assert judged[-1][0] == ["test", "commit", None] and [entry["name"] for entry in judged[-1][1]["agents"]] == ["test", "commit"]
    tie = {"T": types.SimpleNamespace(uid="T", description="run the tests", parents=[], sources=[])}
    assert matching.match(MATCH, tie, AGENTS, "run the tests", [], embed, judge) is None  # an item in too: the judge sees the agent alone
    assert judged[-1][0] == ["test", None] and "T" not in json.dumps(judged[-1][1]["agents"])


MATCH = synthetic.load_agents()["match"]
HISTORY = [{"role": "user", "text": "old"}, {"role": "assistant", "text": "old reply"},
           {"role": "user", "text": "fix the queue"}, {"role": "assistant", "text": "fixed it"}]


@pytest.mark.syngate("ORCHESTRATOR-MATCH")
def test_a_message_goes_to_an_off_context_agent_selected_alone_or_confirmed_by_the_match_agent():
    narrowed = matching.shortlisted(MATCH, ["test"])
    assert narrowed.schema["properties"]["agent"]["enum"] == ["test", None]
    assert "enum" not in MATCH.schema["properties"]["agent"]
    seen = []

    def judge(match_agent, data):
        seen.append((match_agent, json.loads(data)))
        return {"agent": answer}
    for answer, expected in (("test", "test"), (None, None), ("commit", None), ("explore", None)):
        assert matching.confirm(MATCH, AGENTS, ["test"], "run the tests", HISTORY, judge) == expected
    used, data = seen[0]
    assert used.schema["properties"]["agent"]["enum"] == ["test", None]
    assert data["message"] == "run the tests"
    assert data["last_exchange"] == HISTORY[2:]
    assert data["agents"] == [{"name": "test", "description": "the test agent", "examples": ["run the tests"]}]
    assert matching.confirm(MATCH, AGENTS, [], "run the tests", HISTORY, lambda *_: pytest.fail("judged")) is None
    assert matching.confirm(MATCH, AGENTS, ["test"], "x", HISTORY, lambda *_: "not json") is None
    assert matching.match(MATCH, ITEMS, AGENTS, "run the tests", HISTORY, embed, lambda *_: pytest.fail("judged")) == "test"
    several = (MATCH, ITEMS, AGENTS, "commit and run the tests", HISTORY, embed)
    assert matching.match(*several, lambda a, d: {"agent": "test"}, threshold=0.5) == "test"
    assert matching.match(*several, lambda a, d: {"agent": None}, threshold=0.5) is None


@pytest.mark.syngate("ORCHESTRATOR-ORIGIN")
def test_only_a_users_message_is_matched():
    assert [origin for origin in matching.ORIGINS if matching.matched(origin)] == [matching.USER_MESSAGE]
    never = lambda *_: pytest.fail("asked")
    for origin in matching.ORIGINS[1:]:
        assert matching.match(MATCH, ITEMS, AGENTS, "run the tests", HISTORY, never, never, origin=origin) is None
    assert matching.match(MATCH, ITEMS, AGENTS, "run the tests", HISTORY, embed, lambda a, d: {"agent": "test"},
                          origin=matching.USER_MESSAGE) == "test"


class MatchingConnection:
    """Answers the match agent with the test agent, the test agent with its report and a DAG turn with its own text, keeping every DAG prompt."""
    label, models, efforts, modes = "Scripted", ("model-a",), ("low",), ()

    def __init__(self):
        self.prompts = []

    def dispatch(self, context, text, session=None, agent=None, **kwargs):
        if agent is not None and agent.name == "match":
            return {"agent": "test"}, None
        if agent is not None:
            return {"kind": "text", "text": "Status: silent\n3 tests passed"}, "agent-session"  # silent: nothing returns to the typed-in session
        self.prompts.append((text, session))
        return {"kind": "text", "text": f"answered {len(self.prompts)}"}, "dag-session"


@pytest.mark.inventory
@pytest.mark.syngate("ORCHESTRATOR-SERVICES-RANK")
def test_first_message_dispatches_or_confirms_a_match_without_rank(tmp_path, syngate_tree, monkeypatch):
    cases = [("hello", [(None, "selected")]),
             ("run the tests", [("test", "model-a")]),
             ("commit and run the tests", [("match", "selected"), ("test", "model-a")])]
    for index, (text, expected) in enumerate(cases):
        _first_message_without_rank(tmp_path / str(index), syngate_tree[1], monkeypatch, text, expected)


def _first_message_without_rank(root, make_item, monkeypatch, text, expected):
    from ai_scratcher import services

    syngate_dir = root / "syngate"
    make_item(syngate_dir, "ROOT", "Root.\n")
    app = assassin_ui.AssassinApp(root=root, syngate_dir=syngate_dir)
    seen = []

    class Inventory(MatchingConnection):
        models = ("model-a", "selected")

        def settings(self):
            return {"models": [{"id": model} for model in self.models], "services": [{"id": "vectors", "serves": "embedding"}],
                    "efforts": ["low"], "modes": []}

        def read_config(self):
            return {}

        def dispatch(self, context, text, session=None, agent=None, **kwargs):
            seen.append((agent.name if agent else None, kwargs["model"]))
            if agent and agent.name == "prune":
                return {"texts": []}, None
            return super().dispatch(context, text, session, agent, **kwargs)

    monkeypatch.setattr(services, "embedder", lambda connection, model: embed)
    app.connectors = {"scripted": Inventory()}
    app.write_settings("orchestrator", {"match_threshold": 0.5})
    key = app.start_turn({"uid": "ROOT", "text": text, "connector": "scripted", "model": "selected", "modes": ["tree"]})["turn"]
    result = app.turn_snapshot(key, wait=5)
    if result.get("matched"):
        assert result["matched"] == "test"
        assert app.turn_snapshot(f'{result["link"]}:1', wait=5)["reply"] == "Status: silent\n3 tests passed"
    else:
        assert result["reply"] == "answered 1"
    assert seen[:len(expected)] == expected
    assert all(agent == "prune" for agent, _ in seen[len(expected):])


@pytest.mark.syngate("ORCHESTRATOR-MATCH-LOG")
def test_the_matched_message_begins_an_off_context_session_of_the_agent_the_session_it_was_typed_in_keeping_a_link_line_alone(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    app.connectors = {"scripted": (connection := MatchingConnection())}
    ranked(app, {"default": {"connection": "scripted", "model": "model-a"}})
    app.embed = embed
    setup = {"connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}  # the test agent's tree calls
    say = lambda text: app.turn_snapshot(app.start_turn({**setup, "uid": "ROOT", "text": text})["turn"], wait=5)

    assert say("hello")["reply"] == "answered 1"
    handed = say("run the tests")
    assert (handed["matched"], handed["link"]) == ("test", "test/1") and "reply" not in handed  # no turn of the session ran
    assert app.turn_snapshot("test/1:1", wait=5)["reply"] == "Status: silent\n3 tests passed"
    off, typed = app.chats["test/1"], app.chats["ROOT"]
    assert (off.agent, off.uid, off.source, off.origin, off.session) == ("test", None, "ROOT/1", "user", "agent-session")
    assert [(entry["role"], entry["text"]) for entry in off.log] == [("user", "run the tests"), ("ai", "Status: silent\n3 tests passed")]
    assert [(entry["role"], entry["text"]) for entry in typed.log] == [("user", "hello"), ("ai", "answered 1"), ("link", "→ test/1")]
    assert (typed.log[-1]["agent"], typed.log[-1]["session"]) == ("test", "test/1") and typed.session == "dag-session" and typed.turns == 1
    assert say("what did it say")["turn"] == "ROOT/1:2"  # the number the handed-over message left
    text, session = connection.prompts[-1]
    assert session == "dag-session" and text.endswith("what did it say") and "run the tests" not in text and "3 tests passed" not in text

    typed.session = None  # without a session the kept history carries the session's own exchange alone: the link line is outside it
    say("and now")
    text, session = connection.prompts[-1]
    assert session is None and "user: hello" in text and "run the tests" not in text and "3 tests passed" not in text and "test/1" not in text


@pytest.mark.syngate("ORCHESTRATOR-MATCH-STATUS")
def test_the_status_is_the_first_line_of_the_closing_reply_a_missing_one_a_success_and_an_error_a_stop_or_a_harness_closing_a_failure():
    status = matching.agent_status
    assert status("Status: failure\n2 bindings failed") == ("failure", "2 bindings failed")
    assert status("Status: silent\nCommitted abc123") == ("silent", "Committed abc123")
    assert status("Status: success") == ("success", "")
    assert status("3 tests passed") == ("success", "3 tests passed")
    assert status("done\nStatus: failure") == ("success", "done\nStatus: failure")  # only the first line states it
    assert status("Status: success\nfine", failed=True) == ("failure", "fine")  # an error, a stop: whatever it wrote
    assert status("turn stopped", failed=True) == ("failure", "turn stopped")
    closed = synthetic.TURN_CLOSED.format(why=synthetic.CLOSED_FUSE) + "Status: success\nhalf done"
    assert status(closed)[0] == "failure"
    assert status(None) == ("success", "")
    instructing = {name: entry for name, entry in synthetic.load_agents().items() if "Status:" in entry.text}  # found in the library, none named
    assert instructing
    for name, entry in instructing.items():  # the agent prompts instruct the line
        assert all(f"Status: {word}" in entry.text for word in ("success", "failure")), name
    texts = [entry.text for entry in instructing.values()]
    assert any("Status: silent" in text for text in texts)
    assert any("failed binding" in text for text in texts) and any("refused commit" in text for text in texts)


class ReturnConnection(MatchingConnection):
    """A matching connection whose test agent closes with `closing` -- a reply, or an error raised."""

    def __init__(self, closing):
        super().__init__()
        self.closing = closing

    def dispatch(self, context, text, session=None, agent=None, **kwargs):
        if agent is not None and agent.name == "test":
            if isinstance(self.closing, Exception):
                raise self.closing
            return {"kind": "text", "text": self.closing}, "agent-session"
        return super().dispatch(context, text, session=session, agent=agent, **kwargs)


def returned(tmp_path, make_item, name, closing):
    """(app, connection) of a project of its own under `tmp_path/name` after 'run the tests' was matched to the test agent, which closed
    with `closing`, and its session ended."""
    root = tmp_path / name
    (root / "syngate").mkdir(parents=True)
    make_item(root / "syngate", "ROOT", "Root.\n", parents=())
    app = assassin_ui.AssassinApp(root=root, syngate_dir=root / "syngate")
    app.connectors = {"scripted": (connection := ReturnConnection(closing))}
    ranked(app, {"default": {"connection": "scripted", "model": "model-a"}})
    app.embed = embed
    setup = {"connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}
    started = app.start_turn({**setup, "uid": "ROOT", "text": "run the tests"})
    assert app.turn_snapshot(started["turn"], wait=5)["matched"] == "test"
    app.turn_snapshot("test/1:1", wait=5)
    return app, connection


def settled(predicate, seconds=5):
    import time
    end = time.time() + seconds
    while time.time() < end and not predicate():
        time.sleep(0.05)
    return predicate()


@pytest.mark.syngate("ORCHESTRATOR-MATCH-RETURN")
def test_a_failure_and_a_success_reach_the_typed_in_session_as_a_harness_message_that_starts_its_next_turn_and_a_silent_one_returns_nothing(tmp_path, syngate_tree):
    make_item = syngate_tree[1]
    # the case: the test agent ran, a binding failed, and the caller chat heard nothing of it
    app, connection = returned(tmp_path, make_item, "failed", "Status: failure\nROOT-X: run the tests failed: assert 1 == 2")
    typed = app.chats["ROOT"]
    assert settled(lambda: any(m["role"] == "ai" for m in typed.log))
    text, _ = connection.prompts[-1]
    assert "test/1" in text and "failure" in text and "must react" in text and "ROOT-X: run the tests failed: assert 1 == 2" in text
    assert "Status:" not in text  # the line is the status, not part of the report
    assert [(m["role"], m.get("agent")) for m in typed.log] == [("link", "test"), ("user", "test"), ("ai", None)]
    assert typed.log[1]["text"] == text and typed.log[-1]["text"] == "answered 1"
    assert "test/2" not in app.chats and len(connection.prompts) == 1  # harness text is never matched again

    app, connection = returned(tmp_path, make_item, "ok", "Status: success\n3 tests passed")
    typed = app.chats["ROOT"]
    assert settled(lambda: any(m["role"] == "ai" for m in typed.log))
    assert "success" in connection.prompts[-1][0] and "must react" not in connection.prompts[-1][0] and "3 tests passed" in connection.prompts[-1][0]

    app, connection = returned(tmp_path, make_item, "err", synthetic.connection_error("boom"))
    typed = app.chats["ROOT"]
    assert settled(lambda: any(m["role"] == "ai" for m in typed.log))
    assert "failure" in connection.prompts[-1][0] and "must react" in connection.prompts[-1][0] and "boom" in connection.prompts[-1][0]

    app, connection = returned(tmp_path, make_item, "quiet", "Status: silent\nCommitted abc123")
    import time
    time.sleep(0.5)
    assert connection.prompts == [] and [m["role"] for m in app.chats["ROOT"].log] == ["link"] and not app.chats["ROOT"].running
