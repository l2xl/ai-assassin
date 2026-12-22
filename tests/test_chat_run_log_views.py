# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The three views of a chat run log tab: the view switch (ASSASSIN-UI-CHAT-RUN-VIEWS), the formatted view's entry labels, payload tree,
embedded JSON and large texts (ASSASSIN-UI-CHAT-RUN-FORMATTED-LABEL, -TREE, -JSON, -TEXT) and the chat view of the dialog the log records
(ASSASSIN-UI-CHAT-RUN-CHAT-VIEW), driven in headless Chrome over entries a test appends to a held session's wire log."""

import json
import time

import pytest

from test_assassin_ui import RUN_TABS, WIRE_COUNT, app, chrome, held_session, page, reload, server, show_bottom  # noqa: F401 -- the page fixtures

PANEL = "document.querySelector('#bottom-body .wire-panel')"
VIEW = f"[[...{PANEL}.querySelectorAll('.wire-views input[type=radio]')].map((el) => [el.value, el.checked]), {PANEL}.querySelector('.wire-log').classList.contains('wire-chat')]"
LABELS = ("[...document.querySelectorAll('#bottom-body .wire-entry.formatted')].map((row) => [row.dataset.n, row.querySelector('.wire-label').textContent,"
          " row.querySelector('.wire-head').title])")
ROW = "document.querySelector('#bottom-body .wire-entry[data-n=\"%s\"]')"
# The rows of a payload tree under `root`, as shown: [key, gloss, mark, value or summary, folded] -- a folded node's rows left out.
TREE_ROWS = ("((root) => { const rows = [], walk = (host) => { for (const el of host.children) {"
             " const own = el.classList.contains('wt-node') ? el.querySelector(':scope > .wt-fold') : el, text = (cls) => own.querySelector(`:scope > .${cls}`)?.textContent ?? null;"
             " if (!el.classList.contains('wt-node') && !el.classList.contains('wt-leaf')) continue;"
             " const folded = el.classList.contains('wt-node') ? own.getAttribute('aria-expanded') !== 'true' : null;"
             " rows.push([text('wt-key'), text('wt-gloss'), text('wt-mark'), text('wt-val') ?? text('wt-sum'), folded]);"
             " if (el.classList.contains('wt-node') && !folded) walk(el.querySelector(':scope > .wt-kids')); } };"
             " walk(root.classList.contains('wt-node') ? root.querySelector(':scope > .wt-kids') : root); return rows; })(%s)")
WIRE_TREE = ROW + ".querySelector('.wire-tree')"


def opened(page, address, view="formatted", count=1):
    """Open the log tab of `address` in `view`, waited until it shows `count` entries, the folded panel shown."""
    page.eval(f"reloadChats().then(() => attachWire('{address}', {{ view: '{view}' }})).then(() => null)")
    page.wait(f"{WIRE_COUNT} === {count}" if view != "chat" else f"document.querySelectorAll('#bottom-body .wire-piece').length === {count}")
    show_bottom(page)


def unfolded(page, n):
    """Unfold entry `n` of the formatted view, waited until its tree is shown."""
    page.eval(f"{ROW % n}.querySelector('.wire-head').click()")
    page.wait(WIRE_TREE % n)


def node(n, *path):
    """The tree node of entry `n` reached by the keys `path`, each a `.wt-key` text, as a page expression."""
    return (f"{json.dumps([str(key) for key in path])}.reduce((at, key) => [...(at.classList.contains('wt-node') ? at.querySelector(':scope > .wt-kids') : at).children]"
            f".find((el) => (el.querySelector(':scope > .wt-fold > .wt-key') ?? el.querySelector(':scope > .wt-key'))?.textContent === key), {WIRE_TREE % n})")


def opening(page, n, *path):
    """Open every folded node of entry `n` along the keys `path` -> the last one, as a page expression."""
    for at in range(1, len(path) + 1):
        if page.eval(f"{node(n, *path[:at])}.querySelector(':scope > .wt-fold').getAttribute('aria-expanded')") != "true":
            fold(page, node(n, *path[:at]))
    return node(n, *path)


def fold(page, expr):
    page.eval(f"{expr}.querySelector(':scope > .wt-fold').click()")


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-VIEWS")
def test_the_view_switch_of_the_log_tab_head_line_shows_the_entries_raw_formatted_or_as_chat_a_new_tab_formatted_and_the_choice_kept_across_a_reload(page, server):
    base, app = server
    address = held_session(app)
    app.wire.append(address, f"{address}:1", "message", "user", "orchestrator", {"text": "hi"})
    app.wire.append(address, f"{address}:1", "reply", "orchestrator", "user", {"reply": "hello"})
    page.eval(f"reloadChats().then(() => attachWire('{address}')).then(() => null)")
    page.wait(f"{WIRE_COUNT} === 2")
    assert page.eval(VIEW) == [[["raw", False], ["formatted", True], ["chat", False]], False]  # a new tab takes formatted
    assert page.eval(f"{PANEL}.querySelector('.bar .wire-views')?.getAttribute('role')") == "radiogroup"  # in the tab's head line
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-label')].map((el) => el.textContent)") == ["user message that began the turn", "reply that closed the turn"]
    page.eval(f"{PANEL}.querySelector('.wire-views input[value=raw]').click()")
    assert page.eval(VIEW)[0][0] == ["raw", True]
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-entry .wire-kind')].map((el) => el.textContent)") == ["message", "reply"]  # as the log names them
    assert page.eval("document.querySelectorAll('#bottom-body .wire-entry.formatted').length") == 0
    page.eval(f"{PANEL}.querySelector('.wire-views input[value=chat]').click()")
    assert page.eval(VIEW) == [[["raw", False], ["formatted", False], ["chat", True]], True]
    assert page.eval(f"[...{PANEL}.querySelectorAll('.wire-piece .msg-part')].map((el) => el.textContent)") == ["hi", "hello"]  # the dialog, nothing read again
    assert page.eval(WIRE_COUNT) == 0
    app.wire.append(address, f"{address}:2", "message", "user", "orchestrator", {"text": "again"})
    page.wait(f"{PANEL}.querySelectorAll('.wire-piece').length === 3")  # the live follow goes on in every view
    assert page.eval(f"[...{PANEL}.querySelectorAll('.wire-turn')].map((el) => el.textContent)") == [f"turn {address}:1", f"turn {address}:2"]  # its turn separators too
    reload(page)
    page.wait(f"{PANEL}?.querySelectorAll('.wire-piece').length === 3")
    assert page.eval(VIEW) == [[["raw", False], ["formatted", False], ["chat", True]], True]  # the choice kept with the tab
    page.eval(f"{PANEL}.querySelector('.wire-views input[value=raw]').click()")
    reload(page)
    page.wait(f"{WIRE_COUNT} === 3")
    assert page.eval(VIEW)[0] == [["raw", True], ["formatted", False], ["chat", False]] and page.eval("document.querySelectorAll('#bottom-body .wire-kind').length") == 3
    assert page.eval(RUN_TABS) == [[f"{address} log", "true"]]


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-FORMATTED-LABEL")
def test_every_formatted_entry_is_headed_by_words_saying_what_it_is_for_its_kind_origin_and_target_as_recorded_in_the_tooltip(page, server):
    base, app = server
    address = held_session(app)
    turn = f"{address}:1"
    entries = [
        ("message", "user", "orchestrator", {"text": "hi"}, {}),
        ("message", "user", "orchestrator", {"text": "and this", "queued": True}, {}),
        ("decision", "orchestrator", "orchestrator", {"match": None}, {}),
        ("decision", "orchestrator", "orchestrator", {"heavy": {"big.py": 90000, "data.json": 120000}}, {}),
        ("dispatch", "orchestrator", "connection claude_code", {"system": "seed", "text": "hi", "model": "opus", "effort": "high", "modes": ["edit"], "session": None}, {}),
        ("request", "connection claude_code", "cli claude", {"argv": ["claude", "-p"], "system_prompt": "seed", "stdin": "{}"}, {}),
        ("chunk", "cli claude", "connection claude_code", ['{"type":"system","subtype":"init"}', '{"type":"result","subtype":"success"}'], {"answers": 6}),
        ("response", "cli claude", "connection claude_code", {"exit": 0, "stderr": ""}, {"answers": 6}),
        ("request", "connection mix", "POST https://mix.example/v1/chat/completions", {"body": {"model": "m"}, "headers": {}}, {}),
        ("response", "POST https://mix.example/v1/chat/completions", "connection mix", {"status": 200, "finish": "stop", "usage": {}}, {"answers": 9}),
        ("request", "service embed", "embed → local/bge-m3", {"model": "bge-m3", "texts": ["a"]}, {}),
        ("response", "embed → local/bge-m3", "service embed", {"count": 1, "dimension": 1024}, {"answers": 11}),
        ("request", "agent prune", "agents.prune → local/qwen", {"model": "qwen", "system": "judge", "text": "data"}, {}),
        ("answer", "connection claude_code", "orchestrator", {"reply": {"kind": "text", "text": "done"}, "session": "s-1"}, {}),
        ("failure", "agent prune", "orchestrator", {"message": "timed out\nafter 30 s"}, {"stage": "agent prune", "answers": 13}),
        ("reply", "orchestrator", "user", {"reply": "done"}, {}),
        ("dispatch", "orchestrator", "connection claude_code", {"system": "s" * 5000, "text": "big", "model": "sonnet", "effort": "low"}, {}),  # a blob: told by its payload once read
    ]
    for kind, origin, target, payload, more in entries:
        app.wire.append(address, turn, kind, origin, target, payload, **more)
    opened(page, address, count=len(entries))
    labels = page.eval(LABELS)
    assert [label for _, label, _ in labels] == [
        "user message that began the turn", "queued message delivered", "orchestrator decision — no agent matched, the message stays with the DAG",
        "orchestrator decision — 2 heavy files measured, left out of the seed context", "round handed to claude_code — opus · high", "claude CLI started",
        "streamed output — 2 events", "process exited — 0", "HTTP request — POST mix.example/v1/chat/completions", "call ended — HTTP 200",
        "model service call — embed", "model service answered — embed", "agent call — prune", "answer returned to the orchestrator", "failure — agent prune",
        "reply that closed the turn", "round handed to claude_code"]
    for (n, _, tip), (kind, origin, target, _, _) in zip(labels, entries):
        assert tip == f"{kind} · {origin} → {target}", n  # the kind, origin and target as recorded stand in the tooltip
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-entry.formatted .wire-kind, #bottom-body .wire-entry.formatted .wire-route')].length") == 0  # in place of the kind
    head = page.eval(f"[...{ROW % 10}.querySelector('.wire-head').children].map((el) => [el.className, el.textContent])")
    assert [cls for cls, _ in head] == ["wire-n", "wire-time", "wire-label", "wire-outcome", "wire-size"]  # the time, outcome and size follow as in the raw view
    assert head[3][1] == "200" and page.eval(f"{ROW % 9}.querySelector('.wire-outcome').textContent") == "200"  # a request's outcome: the response answering it
    assert page.eval(f"{ROW % 15}.querySelector('.wire-outcome').textContent") == "timed out" and page.eval(f"{ROW % 13}.querySelector('.wire-outcome').textContent") == "failed"
    assert page.eval(f"{ROW % 15}.classList.contains('failure') && !{ROW % 15}.querySelector('.wire-body').hidden")  # a failure marked and unfolded
    unfolded(page, 17)
    assert page.eval(f"{ROW % 17}.querySelector('.wire-label').textContent") == "round handed to claude_code — sonnet · low"  # read from its blob


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-FORMATTED-TREE")
def test_an_unfolded_formatted_entry_shows_its_payload_as_a_tree_of_keyed_and_numbered_rows_each_node_folding_on_its_own_known_keys_glossed(page, server):
    base, app = server
    address = held_session(app)
    body = {"model": "m-1", "messages": [{"role": "system", "content": "seed"}, {"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}}}}], "stream": True}
    app.wire.append(address, f"{address}:1", "request", "connection mix", "POST https://mix.example/v1/chat/completions", {"body": body, "headers": {"Authorization": "redacted"}})
    app.wire.append(address, f"{address}:1", "dispatch", "orchestrator", "connection mix", {"system": "seed", "text": "hi", "model": "m-1", "effort": None, "modes": ["edit", "internet"], "session": None})
    opened(page, address, count=2)
    assert page.eval(f"{ROW % 1}.querySelector('.wire-body').hidden")  # folded to its header line until unfolded
    unfolded(page, 1)
    assert page.eval(TREE_ROWS % (WIRE_TREE % 1)) == [
        ["body", "— the request body", None, "{4}", False],
        ["model", None, None, "m-1", None],
        ["messages", "— the exchange sent", None, "[2]", False],
        ["0 · system", None, None, "{2}", True],  # a list of chat messages: each under its role, folded past the second level
        ["1 · user", None, None, "{2}", True],
        ["tools", "— the tools offered", None, "[1]", False],
        ["0", None, None, "{2}", True],  # an array: numbered rows
        ["stream", None, None, "true", None],
        ["headers", "— the request headers, credentials redacted", None, "{1}", False],
        ["Authorization", None, None, "redacted", None]]
    fold(page, node(1, "body", "messages", "1 · user"))  # a node opened on its own
    assert page.eval(TREE_ROWS % node(1, "body", "messages")) == [["0 · system", None, None, "{2}", True], ["1 · user", None, None, "{2}", False],
                                                                       ["role", None, None, "user", None], ["content", None, None, "hi", None]]
    fold(page, node(1, "body", "messages"))  # and folded on its own, its siblings as they were
    assert page.eval(TREE_ROWS % (WIRE_TREE % 1))[2:4] == [["messages", "— the exchange sent", None, "[2]", True], ["tools", "— the tools offered", None, "[1]", False]]
    fold(page, node(1, "body", "messages"))
    assert page.eval(TREE_ROWS % node(1, "body", "messages"))[1] == ["1 · user", None, None, "{2}", False]  # opened again as it was left
    unfolded(page, 2)
    assert page.eval(TREE_ROWS % (WIRE_TREE % 2)) == [
        ["system", "— the seed context", None, "seed", None], ["text", None, None, "hi", None], ["model", None, None, "m-1", None], ["effort", None, None, "null", None],
        ["modes", "— the permissions on", None, "[2]", False], ["0", None, None, "edit", None], ["1", None, None, "internet", None],
        ["session", "— the connector session", None, "null", None]]


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-FORMATTED-JSON")
def test_a_string_value_that_is_json_and_every_line_of_a_stream_chunk_is_shown_as_a_tree_of_its_own_marked_json_to_any_depth_each_stream_event_labelled(page, server):
    base, app = server
    address = held_session(app)
    stdin = json.dumps({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]}})
    app.wire.append(address, f"{address}:1", "request", "connection claude_code", "cli claude", {"argv": ["claude", "-p"], "system_prompt": "seed", "stdin": stdin})
    lines = [json.dumps({"type": "system", "subtype": "init", "session_id": "s-1"}),
             json.dumps({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "let me look"}]}}),
             json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a.py", "options": json.dumps({"limit": 5})}}]}}),
             json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "1 line"}]}}),
             json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]}}),
             json.dumps({"type": "result", "subtype": "success", "result": "done"}),
             "not json at all"]
    app.wire.append(address, f"{address}:1", "chunk", "cli claude", "connection claude_code", lines, answers=1)
    sse = ['data: {"choices":[{"delta":{"reasoning_content":"hm"}}]}', 'data: {"choices":[{"delta":{"content":"Hel"}}]}',
           'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"c1","function":{"name":"grep","arguments":"{\\"pattern\\":\\"x\\"}"}}]}}]}',
           'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}', "data: [DONE]"]
    app.wire.append(address, f"{address}:1", "chunk", "POST https://mix.example/v1/chat/completions", "connection mix", sse)
    opened(page, address, count=3)
    unfolded(page, 1)
    rows = page.eval(TREE_ROWS % (WIRE_TREE % 1))
    assert rows[2:] == [["stdin", "— the message written to the CLI", "json", "{2}", False],  # parsed in place of the string
                        ["type", None, None, "user", None], ["message", None, None, "{2}", False],
                        ["role", None, None, "user", None], ["content", None, None, "[1]", True]]
    unfolded(page, 2)
    assert page.eval(TREE_ROWS % (WIRE_TREE % 2)) == [  # a row a line, each event labelled by what it is over its parsed tree
        ["0", "— system — init", "json", "{3}", False], ["type", None, None, "system", None], ["subtype", None, None, "init", None], ["session_id", "— the connector session", None, "s-1", None],
        ["1", "— thinking", "json", "{2}", False], ["type", None, None, "assistant", None], ["message", None, None, "{1}", False], ["content", None, None, "[1]", True],
        ["2", "— tool use — Read", "json", "{2}", False], ["type", None, None, "assistant", None], ["message", None, None, "{1}", False], ["content", None, None, "[1]", True],
        ["3", "— tool result", "json", "{2}", False], ["type", None, None, "user", None], ["message", None, None, "{1}", False], ["content", None, None, "[1]", True],
        ["4", "— assistant text", "json", "{2}", False], ["type", None, None, "assistant", None], ["message", None, None, "{1}", False], ["content", None, None, "[1]", True],
        ["5", "— result", "json", "{3}", False], ["type", None, None, "result", None], ["subtype", None, None, "success", None], ["result", None, None, "done", None],
        ["6", None, None, "not json at all", None]]  # a line that is no JSON stays as it is
    deep = opening(page, 2, "2", "message", "content", "0", "input")  # the input of a tool call, opened five levels down
    assert page.eval(TREE_ROWS % deep) == [["file_path", None, None, "a.py", None], ["options", None, "json", "{1}", True]]
    assert page.eval(TREE_ROWS % opening(page, 2, "2", "message", "content", "0", "input", "options")) == [["limit", None, None, "5", None]]  # JSON in JSON, to any depth
    unfolded(page, 3)
    top = page.eval(f"[...{WIRE_TREE % 3}.children].map((el) => [...el.querySelectorAll(':scope > .wt-key, :scope > .wt-gloss, :scope > .wt-mark, :scope > .wt-val, :scope > .wt-fold > *')].map((part) => part.textContent))")
    assert top == [["0", "— reasoning delta", "json", "{1}"], ["1", "— content delta", "json", "{1}"], ["2", "— tool_calls delta", "json", "{1}"],
                   ["3", "— finish — stop", "json", "{1}"], ["4", "data: [DONE]"]]  # a server-sent event by the field of its delta, its `data:` stepped over
    args = opening(page, 3, "2", "choices", "0", "delta", "tool_calls", "0", "function", "arguments")
    assert page.eval(TREE_ROWS % args) == [["pattern", None, None, "x", None]]  # the arguments of a streamed tool call, parsed
    assert page.eval(f"{args}.querySelector(':scope > .wt-fold > .wt-mark')?.textContent") == "json"
    assert page.eval(f"{ROW % 3}.querySelector('.wire-label').textContent") == "streamed output — 5 events"


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-FORMATTED-TEXT")
def test_a_large_text_value_reads_as_wrapped_text_with_real_line_breaks_clamped_to_its_first_lines_its_length_told_and_a_handle_lifting_the_clamp(page, server):
    base, app = server
    address = held_session(app)
    seed = "".join(f'line {i}: say "hi"\tand go — the tab and the quotes as typed\n' for i in range(120))  # past the blob limit
    argv = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--input-format", "stream-json", "--model", "opus", "--append-system-prompt-file", "/tmp/seed.md", "--resume", "s-1"]
    app.wire.append(address, f"{address}:1", "request", "connection claude_code", "cli claude", {"argv": argv, "system_prompt": seed, "stdin": "{}", "note": "a short value"})
    opened(page, address)
    assert page.eval(f"{ROW % 1}.querySelector('.wire-size').textContent").endswith("KiB")  # a blob, its size told in the header
    page.eval(f"{ROW % 1}.querySelector('.wire-head').click()")
    assert page.eval(f"{ROW % 1}.querySelector('.wire-body').textContent").startswith("loading")  # read at its first unfold
    page.wait(WIRE_TREE % 1)
    text = node(1, "system_prompt")
    assert page.eval(f"{text}.querySelector('.wt-text').textContent") == seed  # its line breaks real, its escapes resolved
    assert page.eval(f"{text}.querySelector('.wt-sum').textContent") == f"text · {len(seed)} chars · 121 lines"  # its length told
    assert page.eval(f"getComputedStyle({text}.querySelector('.wt-text')).whiteSpace") == "pre-wrap"  # wrapped to the width
    assert page.eval(f"{text}.querySelector('.wt-text').scrollWidth <= {text}.querySelector('.wt-text').clientWidth")
    clamped = page.eval(f"{text}.querySelector('.wt-text').getBoundingClientRect().height")
    line = page.eval(f"parseFloat(getComputedStyle({text}.querySelector('.wt-text')).lineHeight)")
    assert page.eval(f"{text}.querySelector('.wt-text').classList.contains('clamped')") and clamped <= 9 * line  # clamped to its first lines
    assert page.eval(f"{text}.querySelector('.wt-more').textContent") == f"show all — {len(seed)} chars · 121 lines"
    page.eval(f"{text}.querySelector('.wt-more').click()")
    assert page.eval(f"[{text}.querySelector('.wt-text').classList.contains('clamped'), Boolean({text}.querySelector('.wt-more'))]") == [False, False]
    assert page.eval(f"{text}.querySelector('.wt-text').getBoundingClientRect().height") > 100 * line  # the clamp lifted in place
    words = node(1, "argv")
    assert page.eval(f"{words}.querySelector('.wt-text').textContent") == ("claude\n-p\n--output-format stream-json\n--verbose\n--input-format stream-json\n--model opus"
                                                                           "\n--append-system-prompt-file /tmp/seed.md\n--resume s-1")  # a long command line: one option a line
    assert page.eval(f"{words}.querySelector('.wt-gloss').textContent") == "— the command line" and not page.eval(f"{words}.querySelector('.wt-more')")  # short enough: no clamp
    assert page.eval(f"[{node(1, 'note')}.querySelector('.wt-val').textContent, Boolean({node(1, 'note')}.querySelector('.wt-text'))]") == ["a short value", False]  # a short value stays a value


# The chat view as shown: per visible piece, its entry and what it holds -- a message as [role, from, text, its entry], a step line as [step, kind, line, its entry].
CHAT = ("[...document.querySelectorAll('#bottom-body .wire-piece:not([hidden])')].map((piece) => [Number(piece.dataset.entry),"
        " [...piece.querySelectorAll('.chat-msg, .chat-step')].map((el) => el.classList.contains('chat-step')"
        " ? ['step', el.querySelector('.step-kind').textContent, el.querySelector('.step-line').textContent.slice(el.querySelector('.step-kind').textContent.length), el.querySelector('.wire-from').textContent, el.classList.contains('dim')]"
        " : [[...el.classList].filter((c) => c !== 'chat-msg').join(' '), el.querySelector('.msg-from')?.textContent ?? '', el.querySelector('.msg-part').textContent, el.querySelector('.wire-from').textContent])])")


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-CHAT-VIEW")
def test_the_chat_view_reads_the_log_as_the_dialog_it_records_each_message_and_step_naming_its_entry_a_click_on_it_showing_the_entry_formatted(page, server):
    base, app = server
    address = held_session(app)
    one, two = f"{address}:1", f"{address}:2"
    seed = "the seed context\n" * 300  # past the blob limit: read when its message is first shown
    add = lambda turn, kind, origin, target, payload, **more: app.wire.append(address, turn, kind, origin, target, payload, **more)  # noqa: E731
    add(one, "message", "user", "orchestrator", {"text": "read a.py"})  # 1
    add(one, "decision", "orchestrator", "orchestrator", {"match": None})  # 2
    add(one, "request", "service embed", "embed → local/bge-m3", {"model": "bge-m3", "texts": ["read a.py"]})  # 3
    add(one, "response", "embed → local/bge-m3", "service embed", {"count": 1, "dimension": 1024}, answers=3)  # 4
    add(one, "dispatch", "orchestrator", "connection claude_code", {"system": seed, "text": "read a.py", "model": "opus", "effort": "high", "modes": [], "session": None})  # 5
    add(one, "request", "connection claude_code", "cli claude", {"argv": ["claude", "-p"], "system_prompt": seed, "stdin": "{}"})  # 6
    add(one, "chunk", "cli claude", "connection claude_code", [  # 7
        json.dumps({"type": "system", "subtype": "init"}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "thinking", "thinking": "I should read it"}]}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": "a.py"}}]}})], answers=6)
    add(one, "chunk", "cli claude", "connection claude_code", [  # 8
        json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "print(1)"}]}}),
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "It prints 1."}]}}),
        json.dumps({"type": "result", "subtype": "success", "result": "It prints 1."})], answers=6)
    add(one, "response", "cli claude", "connection claude_code", {"exit": 0, "stderr": ""}, answers=6)  # 9
    add(one, "answer", "connection claude_code", "orchestrator", {"reply": {"kind": "text", "text": "It prints 1."}, "session": "s-1"})  # 10
    add(one, "request", "agent prune", "agents.prune → local/qwen", {"model": "qwen", "system": "judge", "text": "data"})  # 11
    add(one, "response", "agents.prune → local/qwen", "agent prune", {"answer": {"keep": True}, "session": None}, answers=11)  # 12
    add(one, "reply", "orchestrator", "user", {"reply": "It prints 1."})  # 13
    add(two, "message", "user", "orchestrator", {"text": "and b.py?"})  # 14
    add(two, "dispatch", "orchestrator", "connection mix", {"system": "short seed", "text": "and b.py?", "model": "m-1", "effort": None, "modes": [], "session": None})  # 15
    add(two, "request", "connection mix", "POST https://mix.example/v1/chat/completions", {"body": {"model": "m-1", "messages": [{"role": "user", "content": "and b.py?"}]}, "headers": {}})  # 16
    add(two, "chunk", "POST https://mix.example/v1/chat/completions", "connection mix",
        ['data: {"choices":[{"delta":{"reasoning_content":"Look"}}]}', 'data: {"choices":[{"delta":{"reasoning_content":"ing."}}]}',
         'data: {"choices":[{"delta":{"content":"b.py "}}]}', 'data: {"choices":[{"delta":{"content":"is empty."}}]}', "data: [DONE]"], answers=16)  # 17
    add(two, "response", "POST https://mix.example/v1/chat/completions", "connection mix", {"status": 200, "finish": "stop", "usage": {}}, answers=16)  # 18
    add(two, "answer", "connection mix", "orchestrator", {"reply": {"kind": "text", "text": "b.py is empty."}, "session": None})  # 19
    add(two, "dispatch", "orchestrator", "connection mix", {"system": "short seed", "text": "go on", "model": "m-1", "effort": None, "modes": [], "session": None})  # 20: the seed as before
    add(two, "chunk", "POST https://mix.example/v1/chat/completions", "connection mix", ["event: odd", "something else"], answers=99)  # 21: of no shape the page knows
    add(two, "answer", "connection mix", "orchestrator", {"reply": {"kind": "calls", "calls": [{"tool": "edit", "uid": "LEAF-001"}]}, "session": None})  # 22
    add(two, "failure", "connection mix", "orchestrator", {"message": "HTTP 500\nupstream"}, stage="connection mix")  # 23
    add(two, "reply", "orchestrator", "user", {"error": "the connection failed", "status": 502})  # 24
    page.eval(f"reloadChats().then(() => attachWire('{address}', {{ view: 'chat' }})).then(() => null)")
    page.wait("document.querySelector('#bottom-tabs [data-wire]')")
    show_bottom(page)  # folded by default: its pieces fill once shown
    END = f"(() => {{ const log = {PANEL}.querySelector('.wire-log'); return log.scrollTop + log.clientHeight >= log.scrollHeight - 4; }})()"
    page.wait(f"document.querySelector('#bottom-body .wire-piece[data-entry=\"24\"] .chat-msg') && {END}", timeout=15)
    assert page.eval("[runs.find((r) => r.kind === 'wire').following, document.querySelector('#bottom-body .wire-follow').hidden]") == [True, True]  # kept at its end as its pieces fill
    assert page.eval("document.querySelector('#bottom-body .wire-piece[data-entry=\"5\"]').textContent").startswith("loading ")  # a blob out of view is not read yet
    page.eval(f"{PANEL}.querySelector('.wire-log').scrollTop = 0")
    for _ in range(40):  # read through from the start, every piece filled once it is shown
        time.sleep(0.05)
        page.eval(f"{PANEL}.querySelector('.wire-log').scrollTop += 120")
    page.wait("[...document.querySelectorAll('#bottom-body .wire-piece:not([hidden])')].every((p) => p.querySelector('.chat-msg, .chat-step'))", timeout=15)
    shown = page.eval(CHAT)
    assert shown == [
        [1, [["user", "", "read a.py", "#1"]]],  # the message that began the turn
        [2, [["step", "orchestrator", "no agent matched, the message stays with the DAG", "#2", True]]],  # the decisions, the service and verdict calls as dim step lines
        [3, [["step", "service embed", "asked embed → local/bge-m3", "#3", True]]],
        [4, [["step", "service embed", "answered", "#4", True]]],
        [5, [["step", "seed context", "· 5.0 KiB", "#5", True], ["user delivered", "harness → claude_code · opus · high", "read a.py", "#5"]]],  # the seed folded to a line
        [7, [["step", "reasoning", "I should read it", "#7", False], ["step", "Read", "a.py", "#7", False], ["ai interim", "", "It prints 1.", "#7"]]],  # the answer from the stream
        [11, [["step", "agent prune", "asked agents.prune → local/qwen", "#11", True]]],
        [12, [["step", "agent prune", "answered", "#12", True]]],
        [13, [["ai", "", "It prints 1.", "#13"]]],  # the reply that closed the turn
        [14, [["user", "", "and b.py?", "#14"]]],
        [15, [["step", "seed context", "· 10 B", "#15", True], ["user delivered", "harness → mix · m-1", "and b.py?", "#15"]]],  # shown once per turn
        [17, [["step", "reasoning", "Looking.", "#17", False], ["ai interim", "", "b.py is empty.", "#17"]]],  # the deltas joined
        [20, [["user delivered", "harness → mix · m-1", "go on", "#20"]]],  # the seed unchanged: not shown again
        [22, [["step", "calls", "edit", "#22", False]]],  # a stream of no known shape: the connection's answer in its place
        [23, [["error", "failure — connection mix", "HTTP 500\nupstream", "#23"]]],  # a failure as an error
        [24, [["error", "the turn ended on an error", "the connection failed", "#24"]]]]
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-turn')].map((el) => el.textContent)") == [f"turn {one}", f"turn {two}"]
    assert page.eval(f"{PANEL}.querySelectorAll('.wire-log textarea, .wire-log input, .wire-log [contenteditable], .wire-log .msg-tools').length") == 0  # read-only
    step = "[...document.querySelectorAll('#bottom-body .chat-step')].find((el) => el.querySelector('.step-kind').textContent === 'Read')"
    page.eval(f"{step}.querySelector('.step-line').click()")  # a tool call unfolds to its parsed input and result
    page.wait(f"{step}.querySelector('.step-detail .wire-tree .wt-node')")
    assert page.eval(TREE_ROWS % f"{step}.querySelector('.wire-tree')") == [["input", None, None, "{1}", False], ["file_path", None, None, "a.py", None], ["result", None, None, "print(1)", None]]
    seed_step = "document.querySelector('#bottom-body .wire-piece[data-entry=\"5\"] .chat-step')"
    page.eval(f"{seed_step}.querySelector('.step-line').click()")
    page.wait(f"{seed_step}.querySelector('.step-detail .wt-text')")
    assert page.eval(f"{seed_step}.querySelector('.step-detail .wt-text').textContent") == seed  # the seed context, unfolded from its line
    page.eval("document.querySelector('#bottom-body .wire-piece[data-entry=\"17\"] .wire-from').click()")  # the entry a piece comes from, in the formatted view
    page.wait(f"{WIRE_COUNT} === 24")
    assert page.eval(VIEW) == [[["raw", False], ["formatted", True], ["chat", False]], False]
    assert page.eval(f"[{ROW % 17}.querySelector('.wire-head').getAttribute('aria-expanded'), {ROW % 17}.querySelector('.wire-body').hidden]") == ["true", False]  # at that entry, unfolded
    at = page.eval(f"[{ROW % 17}.getBoundingClientRect().top, {PANEL}.querySelector('.wire-log').getBoundingClientRect().top, {PANEL}.querySelector('.wire-log').getBoundingClientRect().bottom]")
    assert at[1] - 1 <= at[0] < at[2]  # scrolled to it
