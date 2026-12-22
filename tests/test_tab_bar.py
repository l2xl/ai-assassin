# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ASSASSIN-UI-TABBAR-COMPONENT, ASSASSIN-UI-TABBAR-WIDTH, ASSASSIN-UI-TABBAR-GROUP, ASSASSIN-UI-TABBAR-FRONT, ASSASSIN-UI-TABBAR-WHEEL,
ASSASSIN-UI-BOTTOM-GROUPS, ASSASSIN-UI-MAIN-GROUPS: the tab bar -- the one strip component both tab panels mount, its bounded handles, the
groups gathering a panel's tabs under one handle with their drop-down, the front each group shows and the wheel scrolling the strip sideways."""

import json
import pathlib

import pytest

import assassin_ui
from test_assassin_ui import HeldConnector, app, call, chrome, held_session, item_page, page, server  # noqa: F401 -- fixtures

HTML = pathlib.Path(assassin_ui.__file__).with_name("assassin_ui.html")
ENDED = "document.querySelectorAll('#bottom-tabs [role=tab][data-end]').length"
MENU_OPEN = "document.getElementById('status-menu').matches(':popover-open')"


def handles(strip):
    """The handles of the strip shown: [caption, selected, the number of tabs of the group it fronts or None]."""
    return (f"[...document.querySelectorAll('{strip} [role=tab]')].filter((el) => el.getClientRects().length > 0)"
            ".map((el) => [el.querySelector('.tab-label').textContent, el.getAttribute('aria-selected'), el.closest('.tab-group')?.querySelectorAll('[role=tab]').length ?? null])")


def gathered(strip):
    """The tabs of the strip as it gathers them, shown or not: the captions of a plain tab or of every tab of a group, one list each."""
    return f"[...document.querySelector('{strip}').children].map((el) => [...el.querySelectorAll('[role=tab]')].map((tab) => tab.querySelector('.tab-label').textContent))"


BOTTOM, MAIN = handles("#bottom-tabs"), handles("#main-panel .tablist")
FRAMED = ("(() => { const more = document.querySelector('#bottom-tabs .tab-wrap:not([hidden]) > .tab-more'), wrap = more.parentElement, tab = wrap.querySelector('.tab');"
          " const r = (el) => el.getBoundingClientRect(), t = r(tab), m = r(more), l = r(tab.querySelector('.tab-label')), k = r(tab.querySelector('.run-mark')), c = r(wrap.querySelector('.tab-close')), s = getComputedStyle(tab);"
          " const inside = (b) => b.left >= t.left && b.right <= t.right && b.top >= t.top && b.bottom <= t.bottom, drawn = (side) => s[`border${side}Style`] === 'solid' && s[`border${side}Color`] !== 'rgba(0, 0, 0, 0)';"
          " return [tab.getAttribute('aria-selected') === 'true', inside(m), inside(c), m.left - t.left < 12, Math.abs(k.left - m.right) <= 1 && Math.abs(l.left - k.right) <= 1, c.left >= l.right, !/\\d/.test(more.textContent),"
          " ['Top', 'Left', 'Right'].every(drawn), getComputedStyle(more).borderTopStyle === 'none']; })()")
LISTED = "[...document.querySelectorAll('#status-menu .menu-row')].map((row) => [row.querySelector('[data-tab-pick]').textContent, Boolean(row.querySelector('[data-tab-drop]'))])"


def listed(page, strip, n=0):
    """Open the drop-down of the `n`-th group of the strip. -> its entries: [caption, closable]."""
    page.eval(f"document.querySelectorAll('{strip} .tab-more')[{n}].click()")
    return page.eval(LISTED)


def choose(page, caption, act="pick"):
    """Pick -- or with `drop`, close -- the tab `caption` names from the open drop-down."""
    page.eval(f"[...document.querySelectorAll('#status-menu .menu-row')].find((row) => row.querySelector('[data-tab-pick]').textContent.endsWith({json.dumps(caption)}))"
              f".querySelector('[data-tab-{act}]').click()")


def run_to(page, total):
    """Start test runs of LEAF-001 one after the other, each awaited to its end, until the bottom panel holds `total` ended ones, the panel shown."""
    while (ended := page.eval(ENDED)) < total:
        page.eval("run('test', ['LEAF-001'])")
        page.wait(f"{ENDED} === {ended + 1}")
    page.eval("setBottomFolded(false)")  # folded by default: shown, as these tests read the strip of the panel
    page.wait("[...document.querySelectorAll('#bottom-tabs [role=tab]:not([data-wire])')].every((el) => el.title.includes('--build-dir'))")


def sessions(app, *owners):
    """New sessions the server holds, each with one message: an item's by its UID, an off-context one by `agent:<name>`. -> their addresses."""
    with app._chat_lock:
        made = [app._off(owner[6:], "user", None) if owner.startswith("agent:") else app._begun(owner, "user") for owner in owners]
        for chat in made:
            chat.log.append({"role": "user", "text": "hi"})
        app._bump()
    return [chat.address for chat in made]


@pytest.mark.syngate("ASSASSIN-UI-TABBAR-COMPONENT")
def test_both_tab_panels_mount_the_one_tab_bar_component_no_strip_markup_or_handler_standing_beside_it(page):
    script = HTML.read_text().split("<script>")[1]
    start = script.index("function tabBar(")
    end = script.index("\n}\n", start) + 3
    component, outside = script[start:end], script[:start] + script[end:]
    for markup in ('role="tab"', 'class="tab"', "tab-wrap", "tab-close", "tab-label", "tab-more", "tab-group", '"wheel"'):
        assert markup in component and markup not in outside, markup  # the handles, groups, drop-down and scrolling are the component's alone
    mounts = [line for line in outside.splitlines() if "bottom-tabs" in line or ".tablist" in line]
    assert len(mounts) == 2 and all("tabBar(" in line for line in mounts)  # the strips are touched by their mounts only
    mounted = "[mainTabs.list === document.querySelector('#main-panel .tablist'), bottomTabs.list === document.getElementById('bottom-tabs'), Object.keys(mainTabs).join() === Object.keys(bottomTabs).join()]"
    assert page.eval(mounted) == [True, True, True]
    run_to(page, 1)
    shape = "[...document.querySelectorAll('.tab-wrap > .tab[role=tab]:first-child')].map((el) => el.closest('[role=tablist]').getAttribute('aria-label'))"
    assert page.eval(shape) == ["main tabs", "run consoles"]  # a tab of either strip, one markup


@pytest.mark.syngate("ASSASSIN-UI-TABBAR-WIDTH")
def test_a_tab_handle_is_bounded_its_longer_caption_cut_with_an_ellipsis_and_whole_in_its_tooltip(page, syngate_tree):
    syngate_dir, make_item = syngate_tree
    long = "A project title far too long to stand whole on the handle of one tab of the strip"
    make_item(syngate_dir, "ROOT", f"{long}\n", parents=())
    page.wait(f"document.getElementById('tab-doc').textContent === '{long}'")
    bound = "(() => { const tab = document.getElementById('tab-doc'), label = tab.querySelector('.tab-label');" \
            " return [tab.getBoundingClientRect().width <= 14 * 16 + 1, label.scrollWidth > label.clientWidth, getComputedStyle(label).textOverflow, tab.title]; })()"
    assert page.eval(bound) == [True, True, "ellipsis", long]  # a bounded handle, the caption cut with an ellipsis and whole in its tooltip
    run_to(page, 1)
    widths = "['#tab-doc', '#bottom-tabs [role=tab]'].map((sel) => [getComputedStyle(document.querySelector(sel)).maxWidth, getComputedStyle(document.querySelector(sel + ' .tab-label')).textOverflow])"
    assert page.eval(widths) == [["224px", "ellipsis"]] * 2  # the same bound in both strips


@pytest.mark.syngate("ASSASSIN-UI-TABBAR-GROUP")
def test_a_group_is_one_handle_showing_its_front_tab_and_count_whose_drop_down_lists_every_tab_to_select_or_close(page):
    run_to(page, 1)
    assert page.eval(BOTTOM) == [["1. Test", "true", None]] and page.eval("document.querySelectorAll('#bottom-tabs .tab-more').length") == 0  # a group of one: a plain tab
    run_to(page, 3)
    assert page.eval(BOTTOM) == [["3. Test", "true", 3]]  # one handle: the front tab of the group
    assert page.eval(FRAMED) == [True] * 9  # the ▾ alone inside the frame at its left end, mark and caption right after it, the selected frame enclosing ▾, caption and ✕
    assert listed(page, "#bottom-tabs") == [["○ 1. Test", True], ["○ 2. Test", True], ["● 3. Test", True]]  # every tab of the group, the front marked
    choose(page, "1. Test")
    assert not page.eval(MENU_OPEN) and page.eval(BOTTOM) == [["1. Test", "true", 3]]
    shown = "document.querySelector('#bottom-body .run-panel:not([hidden])').id === document.querySelector('#bottom-tabs [role=tab][aria-selected=true]').getAttribute('aria-controls')"
    assert page.eval(shown)  # the picked tab's body shown
    listed(page, "#bottom-tabs")
    choose(page, "2. Test", "drop")
    assert page.eval(gathered("#bottom-tabs")) == [["1. Test", "3. Test"]] and page.eval(BOTTOM) == [["1. Test", "true", 2]]  # closed from the list
    listed(page, "#bottom-tabs")
    choose(page, "1. Test", "drop")
    assert page.eval(BOTTOM) == [["3. Test", "true", None]] and page.eval("document.querySelectorAll('#bottom-tabs .tab-more, #bottom-tabs .tab-group').length") == 0  # one left: a plain tab again


@pytest.mark.syngate("ASSASSIN-UI-TABBAR-FRONT")
def test_a_group_fronts_its_tab_last_selected_and_a_run_or_turn_starting_brings_its_tab_to_the_front_selected(server, chrome):
    base, app = server
    held = HeldConnector()
    page = item_page(server, chrome, echo=held)
    run_to(page, 2)
    assert page.eval(BOTTOM) == [["2. Test", "true", 2]]  # the newer run, selected as it started
    listed(page, "#bottom-tabs")
    choose(page, "1. Test")
    assert page.eval(BOTTOM) == [["1. Test", "true", 2]]  # the tab picked fronts its group
    live = held_session(app)
    [other] = sessions(app, "LEAF-001")
    page.eval(f"reloadChats().then(() => {{ attachWire('{other}'); attachWire('{live}'); }})")
    page.wait("document.querySelectorAll('#bottom-tabs [data-wire]').length === 2")
    assert page.eval(BOTTOM) == [["1. Test", "false", 2], [f"{live} log", "true", 2]]  # another group selected: the runs keep the front last selected
    listed(page, "#bottom-tabs", 1)
    choose(page, f"{other} log")
    page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].find((el) => el.getClientRects().length > 0).click()")
    assert page.eval(BOTTOM) == [["1. Test", "true", 2], [f"{other} log", "false", 2]]
    run_to(page, 3)
    assert page.eval(BOTTOM) == [["3. Test", "true", 3], [f"{other} log", "false", 2]]  # a run starting: its console brought to the front, selected
    try:
        call(base, app, "/api/turn", {"uid": "LEAF-001", "text": "again", "connector": "echo", "model": "model-a", "effort": "low"})
        page.wait(f"document.querySelector('#bottom-tabs [data-wire=\"{live}\"] .spinner')", timeout=15)
        assert page.eval(BOTTOM) == [["3. Test", "false", 3], [f"{live} log", "true", 2]]  # a turn starting: its session's log brought to the front, selected
    finally:
        held.go.set()


@pytest.mark.syngate("ASSASSIN-UI-TABBAR-WHEEL")
def test_the_wheel_over_a_strip_wider_than_its_panel_scrolls_it_sideways(page):
    strip = "document.querySelector('#main-panel .tablist')"
    page.eval("(() => { for (let i = 0; i < 24; i++) newAgentTab(); })()")
    assert page.eval(f"{strip}.scrollWidth > {strip}.clientWidth")
    page.eval(f"{strip}.scrollLeft = 0")
    box = page.eval(f"(() => {{ const r = {strip}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    page.tab.mouse.move(*box)
    page.tab.mouse.wheel(0, 200)
    page.wait(f"{strip}.scrollLeft > 0")  # the vertical turn scrolls the strip sideways
    page.tab.mouse.wheel(0, -400)
    page.wait(f"{strip}.scrollLeft === 0")  # and back


@pytest.mark.syngate("ASSASSIN-UI-BOTTOM-GROUPS")
def test_the_bottom_tabs_gather_the_run_consoles_into_one_group_and_the_run_logs_by_their_sessions_item_or_agent(server, chrome):
    _, app = server
    page = item_page(server, chrome)
    run_to(page, 2)
    made = sessions(app, "LEAF-001", "ROOT", "LEAF-001", "agent:commit", "agent:commit")
    assert made == ["LEAF-001/1", "ROOT/1", "LEAF-001/2", "commit/1", "commit/2"]
    page.eval(f"reloadChats().then(() => {json.dumps(made)}.forEach((address) => attachWire(address)))")
    page.wait("document.querySelectorAll('#bottom-tabs [data-wire]').length === 5")
    run_to(page, 3)
    assert page.eval(gathered("#bottom-tabs")) == [["1. Test", "2. Test", "3. Test"], ["LEAF-001/1 log", "LEAF-001/2 log"], ["ROOT/1 log"], ["commit/1 log", "commit/2 log"]]
    assert page.eval(BOTTOM) == [["3. Test", "true", 3], ["LEAF-001/2 log", "false", 2], ["ROOT/1 log", "false", None], ["commit/2 log", "false", 2]]


@pytest.mark.syngate("ASSASSIN-UI-MAIN-GROUPS")
def test_the_chat_tabs_gather_by_their_sessions_item_or_agent_the_content_panels_tab_standing_alone(server, chrome):
    _, app = server
    page = item_page(server, chrome)
    made = sessions(app, "LEAF-001", "ROOT", "LEAF-001", "agent:commit", "agent:commit")
    page.eval(f"reloadChats().then(() => {json.dumps(made)}.forEach((address) => openChatTab(address)))")
    page.wait("document.querySelectorAll('#main-panel [data-chat-tab]').length === 5")
    assert page.eval(gathered("#main-panel .tablist")) == [["Root branch"], ["LEAF-001/1", "LEAF-001/2"], ["ROOT/1"], ["commit/1", "commit/2"]]
    assert page.eval(MAIN) == [["Root branch", "false", None], ["LEAF-001/2", "false", 2], ["ROOT/1", "false", None], ["commit/2", "true", 2]]
    assert listed(page, "#main-panel .tablist") == [["○ LEAF-001/1", True], ["● LEAF-001/2", True]]
    choose(page, "LEAF-001/1")
    assert page.eval("[state.tab, document.querySelector('#main-panel .chat-pane:not([hidden])').dataset.session]") == ["LEAF-001/1", "LEAF-001/1"]
    page.eval("document.getElementById('tab-doc').click()")
    assert page.eval("[state.tab, document.getElementById('doc-pane').hidden]") == [None, False]
