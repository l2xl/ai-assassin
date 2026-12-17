# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-AGENT-GENERAL: off-context delegation from an independent chat and from general itself."""

import json
import threading

import pytest

import assassin_ui
import synthetic
from ai_scratcher import recommend
from test_agents import Routed, _calls, _library_agent, _stub
from test_api_connection import chunk, connection, fake  # noqa: F401 -- loopback connection fixtures
from test_assassin_ui import app, server  # noqa: F401 -- loopback harness fixtures
from test_function_tools import tool_chunk
from test_synthetic_api import done, ended, opened
from test_websurf import DOM, NEWS, ORIGIN, attached, fences, surf, text


def test_delegation_prompts_explain_a_full_brief_without_an_item():
    library = synthetic.read_library()
    assert all("`general`" in library[name].text for name in ("chat", "delegate", "general"))
    assert '"name": "general"' in library["agent"].text and '"uid": "AREA-010"' in library["agent"].text
    assert "connection, model and effort" in library["agent"].text and "caller" in library["general"].text
    for name in ("chat", "general"):
        assert "brief" in library[name].text and "transcript" in library[name].text


@pytest.mark.syngate("SYNTHETIC-AGENT-GENERAL")
@pytest.mark.inventory
def test_independent_chat_delegates_to_general_which_delegates_to_general_and_reports_back(server, connection):
    base, app = server
    gateway, api, settings = connection
    settings["models"] = ["first-model", "gpt-5.5"]
    api.builtin = True
    app.connectors = {"gpt": api}
    (app.root / "notes.txt").write_text("File marker 712.")
    request = "Check the news for project 817."
    brief = "Read notes.txt and delegate the page check. " + "Keep this detail private. " * 12
    check = "Check the main element on the news page."
    gateway.answers = [
        [tool_chunk(0, "a", "agent", json.dumps({"name": "general", "prompt": brief}))],
        [tool_chunk(0, "b", "read", '{"path":"notes.txt"}'), tool_chunk(1, "c", "skill", '{"name":"test_setup"}'),
         tool_chunk(2, "d", "agent", json.dumps({"name": "general", "prompt": check}))],
        [tool_chunk(0, "e", "websurf", json.dumps({"action": "open", "url": NEWS})),
         tool_chunk(1, "f", "websurf", json.dumps({"action": "query", "origin": ORIGIN, "selector": "main"}))],
        [chunk(content="Page checked.")], [chunk(content="Both checked.")], [chunk(content="Check complete.")],
    ]
    browser = attached(base, app)
    try:
        started = done(opened(server), "send", independent=True, text=request, connector="gpt", model="gpt-5.5", effort="high", modes=[])
        result = ended(app, started["turn"])
        assert result.get("reply") == "Check complete.", result
        assert [frame["action"] for frame in browser.heard] == ["open", "query"]
    finally:
        browser.close()

    assert not app.live and set(app.chats) == {"chat/1", "general/2", "general/3"}
    assert app.chats["general/2"].source == "chat/1" and app.chats["general/3"].source == "general/2"
    assert all(chat.uid is chat.anchor is None and not chat.setup["modes"] for chat in app.chats.values())
    bodies = [request["body"] for request in gateway.chats()]
    assert {(body["model"], body.get("reasoning_effort")) for body in bodies} == {("gpt-5.5", "high")}
    first, child, nested, page, combined, final = bodies
    for body, name, task in ((first, "chat", request), (child, "general", brief), (nested, "general", check)):
        system, user = body["messages"]
        assert user["content"].endswith(task) and synthetic.HISTORY_PREAMBLE not in user["content"]
        assert app.library[name].text in system["content"] and "# Callable agents" in system["content"]
        assert all(marker not in system["content"] for marker in ("Root branch", "It shall leaf.", app.library["test"].text))
        assert body["tools"] == synthetic.function_tools(app.library)
        names = next(t["function"]["parameters"]["properties"]["name"] for t in body["tools"] if t["function"]["name"] == "agent")
        assert "general: " in names["description"]
    assert request not in json.dumps(child) and brief not in json.dumps(nested)
    assert any(DOM in "\n".join(lines) for _, lines in fences(page["messages"][-1]["content"]))
    report = combined["messages"][-1]["content"]
    assert all(part in report for part in ("File marker 712.", "- skill test_setup:", "- agent general (session general/3): Page checked."))
    assert DOM not in report and "- agent general (session general/2): Both checked." in final["messages"][-1]["content"]
    assert "File marker 712." not in json.dumps(final) and "Page checked." not in json.dumps(final)


def test_general_launch_from_the_api_uses_the_source_setup_without_an_inventory_route(server):
    _, app = server
    first, selected = Routed(), Routed(text("Ready."), text("Checked."), text("Checked again."))
    app.connectors = {"first": first, "selected": selected}
    sock = opened(server)
    start = done(sock, "send", independent=True, text="Hello.", connector="selected", model="model-b", effort="low", modes=[])
    assert ended(app, start["turn"])["reply"] == "Ready."
    child = done(sock, "send", session="chat/1", name="general", text="Check.")
    assert ended(app, child["turn"])["reply"] == "Checked."
    again = done(sock, "send", session=child["session"], text="Check again.")
    assert ended(app, again["turn"])["reply"] == "Checked again."
    assert not first.heard and [(r["agent"], r["model"]) for r in selected.heard] == [
        ("chat", "model-b"), ("general", "model-b"), ("general", "model-b")]
    assert app.chats[child["session"]].setup["effort"] == "low" and selected.heard[-1]["session"] == "session-h"


def test_general_uses_the_current_model_after_a_handover(app):
    switch = {"tool": "setup", "connection": "selected", "model": "model-b", "reason": "Use the other model."}
    first = Routed(_calls(switch))
    selected = Routed(_calls({"tool": "agent", "name": "general", "prompt": "Review."}), text("Reviewed."), text("Done."))
    app.connectors = {"first": first, "selected": selected}
    start = app.start_turn({"independent": True, "text": "Go.", "connector": "first", "model": "model-a",
                            "modes": [], "recommendations": "auto"})
    assert ended(app, start["turn"])["reply"] == "Done."
    assert len(first.heard) == 1 and [(r["agent"], r["model"]) for r in selected.heard] == [
        ("chat", "model-b"), ("general", "model-b"), ("chat", "model-b")]


def test_direct_general_exchange_takes_the_given_chat_setup(app):
    first, selected = Routed(), Routed(text("Checked."))
    app.connectors = {"first": first, "selected": selected}
    result = app.run_agent("general", {"uid": "ROOT", "text": "Check.", "connector": "selected", "model": "model-b", "effort": "low"})
    assert result["reply"] == "Checked." and not first.heard
    assert [(r["agent"], r["model"]) for r in selected.heard] == [("general", "model-b")]


@pytest.mark.inventory
def test_general_inherits_the_immediate_callers_override_but_specialists_keep_their_route(app):
    _library_agent(app, "reader", "tools: [files]\n")
    launch = {"tool": "agent", "name": "general", "connection": "chosen", "model": "model-b", "prompt": "Check."}
    caller = Routed(_calls({**launch, "model": "unknown"}), _calls(launch), text("Done."))
    chosen = Routed(_calls({"tool": "agent", "name": "general", "prompt": "Ask the reader."}),
                    _calls({"tool": "agent", "name": "reader", "prompt": "Read."}), text("Checked."), text("Reported."))
    specialist = Routed(_calls({"tool": "agent", "name": "general", "prompt": "Not allowed."}), text("Read."))
    app.connectors = {"first": specialist, "caller": caller, "chosen": chosen}
    start = app.start_turn({"uid": "ROOT", "text": "Delegate.", "connector": "caller", "model": "model-a", "modes": []})
    assert ended(app, start["turn"])["reply"] == "Done."
    assert "not in the models listing" in caller.heard[1]["text"]
    assert [(r["agent"], r["model"]) for r in chosen.heard] == [("general", "model-b")] * 4
    assert [(r["agent"], r["model"]) for r in specialist.heard] == [("reader", "model-a")] * 2
    assert "unknown tree call 'agent'" in specialist.heard[1]["text"]
    assert set(app.chats) == {"ROOT/1", "general/1", "general/2", "reader/3"}


@pytest.mark.inventory
@pytest.mark.parametrize("modes", [[], ["websurf"]])
def test_general_inherits_interactive_websurf_and_cannot_request_it_or_a_setup_change(server, modes):
    base, app = server
    app.write_settings("orchestrator", {"recommendations": "auto"})
    child = _calls({"tool": "agent", "name": "general", "prompt": "Check the form.", "modes": ["websurf"]})
    model = Routed(child, child, _calls(surf("fill", origin=ORIGIN, selector="#q", value="news")),
                   _calls(surf("mouse", origin=ORIGIN, steps=[{"type": "click", "selector": "button"}])),
                   _calls({"tool": "setup", "connection": "echo", "model": "model-b", "reason": "Switch."}),
                   text("Checked."), text("Reported."), text("Done."))
    app.connectors = {"echo": model}
    browser = attached(base, app)
    try:
        started = done(opened(server), "send", independent=True, text="Delegate.", connector="echo", model="model-a", modes=modes)
        assert ended(app, started["turn"])["reply"] == "Done."
        assert [frame["action"] for frame in browser.heard] == (["fill", "mouse"] if modes else [])
    finally:
        browser.close()
    assert set(app.chats) == {"chat/1", "general/2", "general/3"}
    assert all(chat.setup["modes"] == modes and chat.setup["model"] == "model-a" for chat in app.chats.values())
    responses = [row["text"] for row in model.heard if row["agent"] == "general"]
    assert sum(assassin_ui.SURF_OFF in message for message in responses) == (0 if modes else 2)
    assert any(recommend.OFF_CONTEXT_REFUSED in message for message in responses)


@pytest.mark.inventory
def test_general_cannot_enable_a_specialists_missing_permission(app):
    app.write_settings("orchestrator", {"recommendations": "auto"})
    _library_agent(app, "editor", "tools: [patch]\n")
    model = Routed(_calls({"tool": "agent", "name": "general", "prompt": "Review."}),
                   _calls({"tool": "agent", "name": "editor", "prompt": "Edit."}), text("No edits."), text("Done."))
    app.connectors = {"echo": model}
    started = app.start_turn({"independent": True, "text": "Review.", "connector": "echo", "model": "model-a", "modes": []})
    assert ended(app, started["turn"])["reply"] == "Done."
    assert set(app.chats) == {"chat/1", "general/2"} and app.chats["general/2"].setup["modes"] == []
    assert "the agent editor is forbidden here" in model.heard[2]["text"]


@pytest.mark.inventory
def test_follow_up_to_nested_general_respects_revoked_interactive_websurf(server):
    base, app = server
    start = _calls({"tool": "agent", "name": "general", "prompt": "Check the page."})
    follow = lambda session: _calls({"tool": "agent", "session": session, "prompt": "Check again."})
    check = _calls(surf("status"), surf("fill", origin=ORIGIN, selector="#q", value="news"))
    model = Routed(start, start, check, text("Checked."), text("Reported."), text("Done."),
                   follow("general/2"), follow("general/3"), check, text("Checked again."), text("Reported again."), text("Done again."))
    app.connectors = {"echo": model}
    browser = attached(base, app)
    try:
        sock = opened(server)
        first = done(sock, "send", independent=True, text="Delegate.", connector="echo", model="model-a", modes=["websurf"])
        assert ended(app, first["turn"])["reply"] == "Done."
        again = done(sock, "send", session="chat/1", text="Check again.", modes=[])
        assert ended(app, again["turn"])["reply"] == "Done again."
        assert [frame["action"] for frame in browser.heard] == ["status", "fill", "status"]
    finally:
        browser.close()
    assert assassin_ui.SURF_OFF in model.heard[-3]["text"]
    assert all(chat.turns == 2 for chat in app.chats.values())


class ShellRoute(Routed):
    modes = ("bash",)

    def settings(self):
        return {**super().settings(), "modes": [synthetic.BASH_MODE]}


@pytest.mark.inventory
def test_general_on_another_connector_cannot_reactivate_an_unavailable_mode(app):
    delegate = _calls({"tool": "agent", "name": "general", "connection": "shell", "model": "model-b", "prompt": "Check."})
    follow = _calls({"tool": "agent", "session": "general/2", "prompt": "Check again."})
    check = _calls({"tool": "shell", "command": "echo checked"})
    shell = ShellRoute(delegate, check, text("Checked."), text("Done."), check, text("Checked again."))
    app.connectors = {"shell": shell, "plain": Routed(follow, text("Done again."))}
    first = app.start_turn({"independent": True, "text": "Delegate.", "connector": "shell", "model": "model-a", "modes": ["bash"]})
    assert ended(app, first["turn"])["reply"] == "Done."
    assert "exit 0" in shell.heard[2]["text"]
    again = app.start_turn({"session": "chat/1", "text": "Again.", "connector": "plain"})
    assert ended(app, again["turn"])["reply"] == "Done again."
    assert assassin_ui.SHELL_REFUSAL in shell.heard[-1]["text"]


@pytest.mark.inventory
def test_follow_up_with_fewer_permissions_waits_for_a_new_general_turn(app):
    started, release = threading.Event(), threading.Event()
    dispatched, injected = [], []

    class Busy(ShellRoute):
        def dispatch(self, *args, modes=(), on_open=None, **kwargs):
            dispatched.append(list(modes))
            if len(dispatched) == 1:
                started.set()
                assert release.wait(10)
                on_open()
            return super().dispatch(*args, modes=modes, **kwargs)

        def deliver(self, thread, message):
            injected.append(message)
            return False

    launch = _calls({"tool": "agent", "name": "general", "connection": "worker", "model": "model-b",
                     "prompt": "First task.", "background": True})
    follow = _calls({"tool": "agent", "session": "general/2", "prompt": "Second task.", "background": True})
    worker = Busy(_calls({"tool": "list"}), text("First done."), _calls({"tool": "shell", "command": "echo checked"}), text("Second done."))
    app.connectors = {"parent": ShellRoute(launch, text("Delegated."), follow, text("Sent.")), "worker": worker}
    try:
        first = app.start_turn({"independent": True, "text": "Delegate.", "connector": "parent", "model": "model-a", "modes": ["bash"]})
        assert ended(app, first["turn"])["reply"] == "Delegated." and started.wait(5)
        child = app.chats["general/2"]
        original = child.turn
        again = app.start_turn({"session": "chat/1", "text": "Again.", "modes": []})
        assert ended(app, again["turn"])["reply"] == "Sent."
    finally:
        release.set()
    original.thread.join(10)
    assert not injected and child.turns == 2
    assert ended(app, child.turn.id)["reply"] == "Second done."
    assert dispatched == [["bash"], ["bash"], [], []]
    assert worker.heard[2]["text"].endswith("Second task.") and assassin_ui.SHELL_REFUSAL in worker.heard[-1]["text"]


@pytest.mark.inventory
def test_general_can_narrow_but_not_expand_permissions_for_an_item(app):
    model = ShellRoute(_calls({"tool": "agent", "name": "general", "prompt": "Delegate a check."}),
                       _calls({"tool": "agent", "uid": "LEAF-001", "modes": ["tree", "bash", "websurf"]}),
                       text("Checked."), text("Reported."), text("Done."))
    app.connectors = {"echo": model}
    started = app.start_turn({"independent": True, "text": "Review.", "connector": "echo", "model": "model-a", "modes": ["tree", "patch"]})
    assert ended(app, started["turn"])["reply"] == "Done."
    assert app.chats["general/2"].setup["modes"] == ["tree", "patch"]
    assert app.chats["LEAF-001/1"].setup["modes"] == ["tree"]


def test_native_general_gets_the_project_offer_and_only_enabled_cli_modes_on_every_round(tmp_path):
    library = synthetic.read_library()
    library.pop("git")
    library["helper"] = synthetic.prompt("helper", "agent", "Review", False, "Private helper instructions.\n")
    general, connector = library["general"], _stub(tmp_path)
    assert not synthetic.is_user_chat(general) and not general.examples
    assert synthetic.agent_calls(general, library) == synthetic.library_calls(library)
    assert synthetic.agent_schema(general, library) == synthetic.answer_schema(library)
    session = None
    for message in ("Review.", "Continue."):
        answer, session = synthetic.query({"claude": connector}, {}, None, message, "claude", "haiku", None,
                                          modes=("internet",), agent=general, library=library, session=session)
        echoed = json.loads(answer)
        argv, seed = echoed["argv"], echoed["seed"]
        assert seed.startswith(general.text) and library["call_tool_structured"].text in seed
        assert all(library[name].text not in seed for name in ("helper", "chat", "call_tool_text", "test_setup", "websurf"))
        assert "--plugin-dir" in argv and ("--resume" in argv) == (message == "Continue.")
        assert set(argv[argv.index("--tools") + 1].split(",")) == {"Read", "Skill", "WebSearch", "WebFetch"}
        schema = json.loads(argv[argv.index("--json-schema") + 1])
        assert schema == synthetic.answer_schema(library, text=False)
        shapes = {s["properties"]["tool"]["const"]: s["properties"] for s in schema["properties"]["calls"]["items"]["anyOf"]}
        assert "git" not in shapes and "synthetic:test_setup" in shapes["skill"]["name"]["enum"]
        assert set(shapes["agent"]["name"]["enum"]) == {"commit", "general", "test", "helper"}
