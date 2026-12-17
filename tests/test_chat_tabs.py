# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ASSASSIN-UI-NEW-AGENT, ASSASSIN-UI-CHAT-TAB, ASSASSIN-UI-CHAT-COMPONENT, ASSASSIN-UI-CHAT-TAB-OFF-CONTEXT, ASSASSIN-UI-CHAT-TAB-OPEN, ASSASSIN-UI-CHAT-TAB-KEEP,
ASSASSIN-UI-CHAT-TAB-REMOVED, AI_CHAT-RESET (tabs): the chat tabs of the main panel -- one session alone, the one chat component an item's block and a tab
both mount, the off-context sessions shown in a tab only, the context-bound ones opened on demand, the tabs kept across a reload of the page and
the tab of a removed session -- the server's own drop kept as `session removed`, the user's delete leaving no tab."""

import time

import pytest

import assassin_ui
import synthetic
from test_agents import Heard, _library_agent
from test_api_connection import chunk, connection, fake  # noqa: F401 -- loopback API fixtures
from test_assassin_ui import (EchoConnector, GatedConnector, LEAF_BLOCK, RunningAgentConnector, app, call, chrome, enter_reply,  # noqa: F401 -- fixtures
                              item_page, open_chat, reload, send, server)
from test_function_tools import tool_chunk
from test_matching import MatchingConnection, embed
from conftest import ranked

TABS = "[...document.querySelectorAll('#main-panel .tablist [data-chat-tab]')].map((el) => el.dataset.chatTab)"
SELECTED = "document.querySelector('#main-panel [role=tab][aria-selected=true]')"
VISIBLE = "document.querySelector('#main-panel .chat-pane:not([hidden])')"


def pane(address):
    return f"document.querySelector('#main-panel .chat-pane[data-session=\"{address}\"]')"


def handle(address):
    return f"document.querySelector('#main-panel [data-chat-tab=\"{address}\"]')"


def converse(page, text, count):
    """Send `text` from the block of LEAF-001 and wait for the `count`-th reply."""
    send(page, "LEAF-001", text)
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === {count}")


def open_in_tab(page):
    """The `⧉ Open in tab` entry of the setup menu of the chat shown in the block of LEAF-001."""
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-setup').click()")
    page.eval("document.querySelector('#status-menu [data-chat-tab=\"open\"]').click()")


@pytest.mark.syngate("ASSASSIN-UI-NEW-AGENT", "draft")
def test_new_agent_opens_independent_drafts_numbered_on_first_send_without_an_item_or_dag_seed(server, chrome):
    base, app = server
    heard = Heard()
    page = open_chat(server, chrome, echo=heard)
    converse(page, "Existing conversation", 1)
    before = call(base, app, "/api/chats")[1]
    heard.heard.clear()
    new = page.tab.locator("#main-panel .tabstrip > #new-agent")
    assert new.count() == 1 and new.is_visible() and new.is_enabled()
    assert page.eval("document.querySelector('#main-panel .tabstrip > #new-agent + #help:last-child')?.textContent") == "?"
    visible = page.tab.locator("#main-panel .chat-pane:not([hidden])")
    line = visible.locator(".chat-input")
    for n, text in enumerate(("Earlier draft", "Send this first"), 1):
        new.click()
        assert len(set(page.eval(TABS))) == n and page.eval(f"{SELECTED}.dataset.chatTab === {TABS}.at(-1)")
        assert visible.count() == 1 and line.input_value() == "" and line.evaluate("el => el === document.activeElement")
        assert visible.locator(".chat-msg, .chat-tab-item, .chat-tab-from, .chat-tab-gone").count() == 0
        line.fill(text)
    visible.locator(".chat-setup").click()
    page.tab.locator('#status-menu [data-chat-model="model-b"]').click()
    page.tab.locator('#status-menu [data-chat-effort="low"]').click()
    drafts = page.eval(TABS)
    assert not heard.heard and app.off_count == 0
    assert call(base, app, "/api/chats")[1]["chats"] == before["chats"]

    visible.locator(".chat-send").click()
    page.wait(f"{VISIBLE}.querySelector('.chat-msg.ai')")
    first = page.eval(f"{VISIBLE}.dataset.session")
    agent = heard.heard[0]["agent"]
    assert agent and first == f"{agent}/1" and page.eval(TABS) == [drafts[0], first]
    assert heard.heard[0]["text"].endswith("Send this first") and "session" not in heard.heard[0]
    line.fill("Follow up")
    line.press("Control+Enter")
    page.wait(f"{VISIBLE}.querySelectorAll('.chat-msg.ai').length === 2")
    assert heard.heard[1]["session"] == "session-h" and heard.heard[1]["text"].endswith("Follow up")
    page.tab.locator('#main-panel [data-chat-tab]').first.click()
    assert line.input_value() == "Earlier draft" and visible.locator(".chat-msg").count() == 0
    line.press("Control+Enter")
    page.wait(f"{VISIBLE}.querySelector('.chat-msg.ai')")
    second = f"{agent}/2"
    assert page.eval(TABS) == [second, first] and page.eval(f"{SELECTED}.dataset.chatTab") == second
    assert len(heard.heard) == 3 and "session" not in heard.heard[2]
    assert [request["model"] for request in heard.heard] == ["model-b", "model-b", "model-a"]
    for request in heard.heard:
        assert request["agent"] == agent
        assert request["context"] == synthetic.agent_prompt(app.library[agent], app.library)
        assert not any(seed in request["context"] + request["text"] for seed in ("Root branch", "It shall leaf.", "Existing conversation", "LEAF-001"))
    after = call(base, app, "/api/chats")[1]
    assert after["live"] == before["live"] and after["chats"]["LEAF-001/1"] == before["chats"]["LEAF-001/1"]
    assert set(after["chats"]) == {"LEAF-001/1", first, second}
    for address, messages in ((first, ["Send this first", "Follow up"]), (second, ["Earlier draft"])):
        chat = after["chats"][address]
        assert chat["origin"] == "user" and chat["uid"] is chat["from"] is chat.get("anchor") is None
        assert app.chats[address].anchor is None
        assert [m["text"] for m in chat["log"] if m["role"] == "user"] == messages
        assert app.chats[address].turns == len(messages)
    reload(page)
    page.wait(f"{pane(second)}?.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == [second, first] and page.eval(f"{SELECTED}.dataset.chatTab") == second


@pytest.mark.syngate("ASSASSIN-UI-NEW-AGENT", "tools")
def test_independent_chat_offers_and_runs_the_projects_tools_skills_and_agents_without_a_seed(server, chrome, connection):
    _, app = server
    gateway, api, _ = connection
    api.builtin = True
    (app.root / "sample.txt").write_text("File marker 712.")
    _library_agent(app, "reader", "tools: [files]\n", "# Reader\nCheck the file.\n")
    ranked(app, {"reader": {"connection": "gpt", "model": "gpt-5.5"}})
    gateway.answers = [[tool_chunk(0, "c1", "read", '{"path":"sample.txt"}'),
                        tool_chunk(1, "c2", "skill", '{"name":"test_setup"}'),
                        tool_chunk(2, "c3", "query", '{"uid":"LEAF-001"}'),
                        tool_chunk(3, "c4", "agent", '{"name":"reader","prompt":"Check sample.txt"}')],
                       [chunk(content="Reader finished.")], [chunk(content="All checked.")]]
    page = item_page(server, chrome, gpt=api)
    page.tab.locator("#new-agent").click()
    line = page.tab.locator(".chat-pane:not([hidden]) .chat-input")
    line.fill("Check the sample.")
    line.press("Control+Enter")
    page.wait(f"{VISIBLE}.querySelector('.chat-msg.ai, .chat-msg.error')")

    first = gateway.chats()[0]["body"]
    tools = {tool["function"]["name"]: tool["function"]["parameters"]["properties"] for tool in first["tools"]}
    assert {"agent", "skill", "read", "query", "patch", "models", "log", "websurf"} <= tools.keys()
    assert first["tools"] == synthetic.function_tools(app.library)
    assert "reader: " in tools["agent"]["name"]["description"] and "test_setup" in tools["skill"]["name"]["enum"]
    system, user = first["messages"]
    assert user["content"].endswith("Check the sample.")
    assert not any(text in system["content"] for text in ("Root branch", "It shall leaf.", "File marker 712.", "# Reader\n"))
    _, child, continued = [request["body"] for request in gateway.chats()]
    assert {tool["function"]["name"] for tool in child["tools"]} == set(synthetic.agent_calls(app.library["reader"], app.library))
    assert continued["tools"] == first["tools"]
    result = continued["messages"][-1]["content"]
    assert all(text in result for text in ("File marker 712.", "- skill test_setup:", "It shall leaf.", "reader/2", "Reader finished."))
    assert app.chats["reader/2"].source == "chat/1" and not app.live
    assert page.eval(TABS) == ["chat/1"] and "All checked." in page.eval(f"{VISIBLE}.querySelector('.chat-msg.ai').textContent")


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB")
def test_a_chat_tab_shows_one_session_alone_captioned_with_its_address_and_state_mark_and_its_close_mark_removes_the_tab_only(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    converse(page, "First", 1)
    assert page.eval(TABS) == [] and page.eval("state.tab") is None
    open_in_tab(page)
    page.wait(f"{pane('LEAF-001/1')}?.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == ["LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/1"
    label = f"{handle('LEAF-001/1')}.querySelector('.tab-label').textContent"
    assert page.eval(label) == "LEAF-001/1" and page.eval(f"Boolean({handle('LEAF-001/1')}.querySelector('.tab-mark .state-mark'))")  # the address led by the mark of its state
    order = "[...document.querySelectorAll('#main-panel .tablist [role=tab]')].map((el) => el.id === 'tab-doc' ? 'doc' : el.dataset.chatTab)"
    assert page.eval(order) == ["doc", "LEAF-001/1"]  # after the document's tab
    assert page.eval(f"[{SELECTED}.dataset.chatTab, document.getElementById('doc-pane').hidden, {pane('LEAF-001/1')}.hidden]") == ["LEAF-001/1", True, False]
    log = f"[...{pane('LEAF-001/1')}.querySelectorAll('.chat-msg')].map((el) => el.className + ':' + el.querySelector('.msg-part').textContent.trim())"
    assert page.eval(log)[0] == "chat-msg user:First" and len(page.eval(log)) == 2  # the one session, alone
    assert page.eval(f"{pane('LEAF-001/1')}.querySelector('.chat-tab-head').textContent").startswith("LEAF-001/1by user")
    assert page.eval(f"Boolean({pane('LEAF-001/1')}.querySelector('.chat-tab-head a.jump'))") and page.eval(f"{pane('LEAF-001/1')}.querySelector('.statement, .block-body')") is None  # no statement
    page.eval("document.querySelector('#main-panel [data-chat-close=\"LEAF-001/1\"]').click()")
    assert page.eval(TABS) == [] and page.eval("[state.tab, document.getElementById('doc-pane').hidden, document.getElementById('tab-doc').getAttribute('aria-selected')]") == [None, False, "true"]
    assert page.eval(f"Boolean({pane('LEAF-001/1')})") is False
    assert [m["role"] for m in app.chats["LEAF-001/1"].log] == ["user", "ai"]  # the session stays with the server
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg').length") == 2  # and in the block of its item


@pytest.mark.syngate("ASSASSIN-UI-CHAT-COMPONENT")
def test_the_item_block_and_a_chat_tab_mount_the_one_chat_component_a_message_sent_in_either_showing_in_both(server, chrome):
    page = open_chat(server, chrome)
    converse(page, "From the block", 1)
    open_in_tab(page)
    both = ["#doc .block[data-uid=\"LEAF-001\"]", "#main-panel .chat-pane[data-session=\"LEAF-001/1\"]"]
    page.wait(f"document.querySelector('{both[1]} .chat-msg.ai')")
    shape = lambda root: (f"(() => {{ const host = document.querySelector('{root}').closest('.chat-host') || document.querySelector('{root} .chat-host'); return [host.className.includes('chat-host'), "
                          "Boolean(host.querySelector(':scope > .block-chat > .chat-log')), Boolean(host.querySelector(':scope > .block-chat .chat-input')), "
                          "Boolean(host.querySelector('.block-ai .chat-setup')), Boolean(host.querySelector('.chat-send'))]; })()")
    assert page.eval(shape(both[0])) == page.eval(shape(both[1])) == [True, True, True, True, True]  # the same markup, the same strip
    log = lambda root: f"[...document.querySelectorAll('{root} .chat-log .chat-msg')].map((el) => el.className + ':' + el.querySelector('.msg-part').textContent.trim())"
    assert page.eval(log(both[0])) == page.eval(log(both[1])) and len(page.eval(log(both[1]))) == 2
    page.eval("(() => { const box = document.querySelector('#main-panel .chat-pane[data-session=\"LEAF-001/1\"] .chat-host'); box.querySelector('.chat-input').value = 'From the tab'; box.querySelector('.chat-send').click(); })()")
    page.wait(f"document.querySelectorAll('{both[1]} .chat-msg.ai').length === 2")
    page.eval("document.getElementById('tab-doc').click()")
    page.wait(f"document.querySelectorAll('{both[0]} .chat-msg.ai').length === 2")
    assert page.eval(log(both[0]))[2:3] == ["chat-msg user:From the tab"] and len(page.eval(log(both[0]))) == 4  # sent in the tab, shown in the block
    send(page, "LEAF-001", "Again in the block")
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === 3")
    page.eval(f"{handle('LEAF-001/1')}.click()")
    page.wait(f"document.querySelectorAll('{both[1]} .chat-msg.ai').length === 3")
    assert page.eval(log(both[0])) == page.eval(log(both[1])) and page.eval(log(both[1]))[4] == "chat-msg user:Again in the block"  # sent in the block, shown in the tab


class Matching(MatchingConnection):
    """The matching connection offering the settings the page lists a connector by."""
    modes = {"tree": True}
    settings = EchoConnector.settings


def routed_page(server, chrome, scripted):
    base, app = server
    app.connectors = {"scripted": scripted}
    ranked(app, {"default": {"connection": "scripted", "model": "model-a"}})
    app.embed = embed
    return item_page(server, chrome, **{"scripted": scripted})


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB-OFF-CONTEXT", "user")
def test_an_off_context_session_the_user_starts_opens_its_selected_tab_at_once_and_is_never_shown_in_an_item_block(server, chrome):
    base, app = server
    page = routed_page(server, chrome, scripted := Matching())
    enter_reply(page, "LEAF-001")
    page.eval("document.querySelector('#doc .block[data-uid=\"ROOT\"] .chat-input').click()")
    send(page, "LEAF-001", "hello")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == []
    send(page, "LEAF-001", "run the tests")  # a message matched to the test agent
    page.wait(f"{pane('test/1')}?.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == ["test/1"] and page.eval(f"[state.tab, {SELECTED}.dataset.chatTab, document.getElementById('doc-pane').hidden]") == ["test/1", "test/1", True]  # at once, selected
    assert page.eval(f"{pane('test/1')}.querySelector('.chat-msg.ai .msg-part').textContent.trim()") == "3 tests passed"
    head = page.eval(f"{pane('test/1')}.querySelector('.chat-tab-head').textContent")
    assert head.startswith("test/1by user") and page.eval(f"Boolean({pane('test/1')}.querySelector('.chat-tab-head a.jump'))") is False  # off-context: no item to jump to
    page.eval("document.getElementById('tab-doc').click()")
    texts = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-log .chat-msg')].map((el) => el.textContent.trim())"
    assert not any("3 tests passed" in text for text in page.eval(texts))  # nothing of the off-context session in the block
    link = f"{LEAF_BLOCK}.querySelector('.chat-msg.link a.session-link')"
    assert page.eval(f"[{link}.dataset.session, {link}.textContent]") == ["test/1", "→ test/1"]  # the block shows the link line, which selects the tab
    page.eval(f"{handle('test/1')}.click(); document.getElementById('tab-doc').click()")
    page.eval(f"{link}.click()")
    assert page.eval("state.tab") == "test/1"
    assert page.eval("state.chats.get('test/1').uid") is None and "test/1" not in call(base, app, "/api/chats")[1]["live"].values()


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB-OFF-CONTEXT", "link")
def test_an_off_context_session_a_turn_started_opens_by_its_link(server, chrome):
    base, app = server
    _library_agent(app, "explore", "tools: [files]\n")
    app.connectors = {"echo": (scripted := Heard({"kind": "calls", "calls": [{"tool": "agent", "name": "explore", "prompt": "Read the tree."}]},
                                                  {"kind": "text", "text": "Explored."}))}
    ranked(app, {"default": {"connection": "echo", "model": "model-a"}})
    page = item_page(server, chrome, echo=scripted)
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Look around")
    page.wait("[...state.chats.keys()].some((address) => address.startsWith('explore/'))")
    address = next(address for address in app.chats if address.startswith("explore/"))
    assert page.eval(TABS) == [] and page.eval("state.tab") is None  # the turn's session opens no tab by itself
    link = f"{LEAF_BLOCK}.querySelector('a.session-link[data-session=\"{address}\"]')"
    page.wait(link)
    page.eval(f"{link}.click()")
    page.wait(f"{pane(address)}?.querySelector('.chat-msg.user')")
    assert page.eval(f"[state.tab, {SELECTED}.dataset.chatTab, {VISIBLE}.dataset.session]") == [address, address, address]
    assert page.eval(f"{pane(address)}.querySelector('.chat-tab-head').textContent").startswith(f"{address}by ")
    assert page.eval(f"{pane(address)}.querySelector('.chat-tab-head a.session-link').dataset.session") == "LEAF-001/1"  # the link to the turn's session that began it
    users = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent.trim())"
    assert page.eval(users) == ["Look around"]  # the block shows its own session, not the one the turn began
    assert [m["text"] for m in app.chats[address].log if m["role"] == "user"] == ["Read the tree."]


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB-OPEN")
def test_a_context_bound_session_opens_in_a_tab_on_demand_by_the_setup_menu_the_session_list_and_the_link_of_a_delegated_session(server, chrome):
    base, app = server
    gated = RunningAgentConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF_BLOCK}.querySelector('a.session-link.agent-run')")
    assert page.eval(TABS) == []
    page.eval(f"{LEAF_BLOCK}.querySelector('a.session-link.agent-run').click()")  # the link of a delegated session
    page.wait(f"{pane('ROOT/1')}?.querySelector('.chat-msg.user')")
    assert page.eval(TABS) == ["ROOT/1"] and page.eval("state.tab") == "ROOT/1"
    gated.release.set()
    page.wait(f"{pane('ROOT/1')}.querySelector('.chat-msg.ai')")
    page.eval("document.getElementById('tab-doc').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai') && !{LEAF_BLOCK}.querySelector('.agent-run')")
    # the setup menu of the chat shown
    open_in_tab(page)
    page.wait(f"{pane('LEAF-001/1')}?.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == ["ROOT/1", "LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/1"
    assert page.eval("liveOf('LEAF-001').address") == "LEAF-001/1"
    page.eval(f"{handle('ROOT/1')}.click()")
    open_in_tab(page)  # one tab per session: the open one is selected
    assert page.eval(TABS) == ["ROOT/1", "LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/1"
    # the session list of the item: a tab mark beside each entry, no session made the live one
    page.eval("document.getElementById('tab-doc').click()")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show').click()")
    entries = "[...document.querySelectorAll('#status-menu [data-chat-open]')].map((b) => b.dataset.chatOpen)"
    assert page.eval(entries) == ["LEAF-001/1"]
    page.eval("document.querySelector('#status-menu [data-chat-open=\"LEAF-001/1\"]').click()")
    assert page.eval("state.tab") == "LEAF-001/1" and page.eval(TABS) == ["ROOT/1", "LEAF-001/1"]
    assert page.eval(f"Boolean({LEAF_BLOCK}.querySelector('.chat-log .chat-msg'))") is False  # the block stays as it was: the entry did not become the shown session
    page.eval("document.getElementById('tab-doc').click()")
    page.eval("document.querySelector('#main-panel [data-chat-close=\"LEAF-001/1\"]').click()")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show').click()")
    page.eval("document.querySelector('#status-menu [data-chat-open=\"LEAF-001/1\"]').click()")
    assert page.eval(TABS) == ["ROOT/1", "LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/1"
    assert page.eval("state.live.get('LEAF-001')") == "LEAF-001/1"


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB-KEEP")
def test_the_chat_tabs_stay_open_across_a_reload_in_their_order_the_selected_tab_still_selected_a_removed_session_leaving_none(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    converse(page, "First", 1)
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Second")  # the first conversation filed behind the live one
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    for address in ("LEAF-001/2", "LEAF-001/1"):
        page.eval(f"openChatTab('{address}', {{ select: false }})")
    page.eval("openChatTab('LEAF-001/2')")
    page.wait(f"{pane('LEAF-001/2')}.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == ["LEAF-001/2", "LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/2"
    reload(page)
    page.wait(f"{pane('LEAF-001/1')} && {pane('LEAF-001/2')}")
    assert page.eval(TABS) == ["LEAF-001/2", "LEAF-001/1"] and page.eval("state.tab") == "LEAF-001/2"
    assert page.eval(f"[{SELECTED}.dataset.chatTab, document.getElementById('doc-pane').hidden]") == ["LEAF-001/2", True]
    page.wait(f"{pane('LEAF-001/2')}.querySelector('.chat-msg.ai')")
    page.eval("document.getElementById('tab-doc').click()")  # the document's tab selected is kept as well
    reload(page)
    page.wait(f"{pane('LEAF-001/1')}")
    assert page.eval(TABS) == ["LEAF-001/2", "LEAF-001/1"] and page.eval("[state.tab, document.getElementById('doc-pane').hidden]") == [None, False]
    page.eval(f"{handle('LEAF-001/1')}.click()")
    assert call(base, app, "/api/chat/LEAF-001/1", {"erase": True})[1]["erased"] == "LEAF-001/1"  # the server holds the session no longer
    reload(page)
    page.wait(f"{pane('LEAF-001/2')}")
    assert page.eval(TABS) == ["LEAF-001/2"] and page.eval("state.tab") is None  # no tab for it, and the selection falls back to the document


SHOWN = "[...state.views.values()].filter((view) => view.uid === 'LEAF-001').length"


def delete_chat(page, where):
    """The `✕ Delete chat` entry of the setup menu of the chat shown in `where`, a JS expression of the element holding it, the confirm accepted."""
    page.eval("window.confirm = () => true")
    page.eval(f"{where}.querySelector('.chat-setup').click()")
    page.eval("document.querySelector('#status-menu [data-chat-reset=\"chat\"]').click()")


@pytest.mark.syngate("AI_CHAT-RESET", "tabs")
def test_a_delete_from_the_block_or_from_a_tab_closes_every_tab_and_the_block_panel_showing_the_conversation(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    converse(page, "First", 1)
    open_in_tab(page)
    page.wait(f"{pane('LEAF-001/1')}?.querySelector('.chat-msg.ai')")
    assert page.eval(TABS) == ["LEAF-001/1"] and page.eval(SHOWN) == 1
    page.eval("document.getElementById('tab-doc').click()")
    delete_chat(page, LEAF_BLOCK)  # from the block: the tab showing the same session goes with it
    page.wait(f"{pane('LEAF-001/1')} === null")
    assert page.eval(TABS) == [] and page.eval(SHOWN) == 0 and page.eval("state.tab") is None
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg')") is None
    deadline = time.monotonic() + 10
    while "LEAF-001/1" in app.chats and time.monotonic() < deadline:
        time.sleep(0.05)
    assert "LEAF-001/1" not in app.chats
    enter_reply(page, "LEAF-001")
    converse(page, "Second", 1)
    address = page.eval("liveOf('LEAF-001').address")
    page.eval(f"openChatTab('{address}')")
    page.wait(f"{pane(address)}?.querySelector('.chat-msg.ai')")
    assert page.eval(SHOWN) == 1
    delete_chat(page, pane(address))  # from the tab: the block showing it as the live session hides its chat
    page.wait(f"{pane(address)} === null")
    assert page.eval(TABS) == [] and page.eval(SHOWN) == 0 and page.eval("state.tab") is None
    assert page.eval("[document.getElementById('doc-pane').hidden, document.getElementById('tab-doc').getAttribute('aria-selected')]") == [False, "true"]


@pytest.mark.syngate("ASSASSIN-UI-CHAT-TAB-REMOVED")
def test_a_session_the_server_drops_keeps_its_tab_headed_session_removed_and_a_stale_list_entry_opens_no_tab(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    converse(page, "First", 1)
    open_in_tab(page)
    page.wait(f"{pane('LEAF-001/1')}?.querySelector('.chat-msg.ai')")
    page.eval("document.getElementById('tab-doc').click()")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show').click()")  # the list of the item's sessions, open while the session goes
    assert call(base, app, "/api/chat/LEAF-001/1", {"erase": True})[0] == 200  # dropped by the server, not by this page
    page.wait(f"{pane('LEAF-001/1')}.querySelector('.chat-tab-gone')")
    assert page.eval(f"{pane('LEAF-001/1')}.querySelector('.chat-tab-gone').textContent") == "session removed"
    assert page.eval(TABS) == ["LEAF-001/1"] and page.eval(f"{pane('LEAF-001/1')}.querySelector('.chat-input').disabled") is True
    assert page.eval(f"{pane('LEAF-001/1')}.querySelector('.chat-msg')") is not None  # what it shows stays
    page.eval("document.querySelector('#main-panel [data-chat-close=\"LEAF-001/1\"]').click()")
    assert page.eval(TABS) == []
    page.eval("""(() => {
        const menu = document.getElementById('status-menu');
        if (!menu.querySelector('[data-chat-open="LEAF-001/1"]'))
            menu.insertAdjacentHTML('beforeend', '<button role="menuitem" data-chat-open="LEAF-001/1">⧉</button>');
        menu.querySelector('[data-chat-open="LEAF-001/1"]').click();
    })()""")  # the entry the list still shows after the session went
    page.wait("document.getElementById('toasts').textContent.includes('no longer exists')")
    assert page.eval(TABS) == [] and page.eval("state.tab") is None
