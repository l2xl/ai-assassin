# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The answer of a turn may carry text beside its tool calls: the text is split off as a message of the turn, the calls apply."""

import json

import pytest

import syngatelib
import synthetic
from test_assassin_ui import app, chrome, live_chat, open_chat, send, server  # noqa: F401 -- the server fixtures of the page tests
from test_assassin_ui_api import Scripted, turn


class Answering:
    """A connection answering the given reply, recording the steps it is handed."""
    label, models, efforts, modes, library_delivery = "Answering", ("model-a",), ("low",), {}, "text"

    def __init__(self, reply):
        self.reply = reply

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=lambda: False, library=None, images=()):
        return self.reply, "session-1"


@pytest.mark.syngate("SYNTHETIC-ANSWER-MIXED", "split")
def test_text_beside_the_calls_of_an_answer_is_split_off_and_the_calls_apply():
    calls = [{"tool": "remove", "uid": "X"}]
    block = "```syngate\n" + json.dumps(calls) + "\n```"
    assert synthetic.split_reply({"kind": "text", "text": "Both.", "calls": calls}) == ("Both.", calls)
    assert synthetic.split_reply({"kind": "calls", "text": "Both.", "calls": calls}) == ("Both.", calls)
    assert synthetic.parse_reply({"kind": "calls", "text": "Both.", "calls": calls}) == ("calls", calls)
    assert synthetic.parse_reply(f"Here you go:\n{block}\nDone.") == ("calls", calls)
    assert synthetic.split_reply(f"Here you go:\n{block}\nDone.") == ("Here you go:\n\nDone.", calls)
    second = [{"tool": "query", "uid": "LEAF-001"}]
    assert synthetic.split_reply(f"{block}\nthen\n```syngate\n{json.dumps(second)}\n```") == ("then", [*calls, *second])
    assert synthetic.split_reply("Plain prose.") == ("Plain prose.", None)
    assert synthetic.split_reply({"kind": "text", "text": "Talk."}) == ("Talk.", None)
    with pytest.raises(synthetic.protocol_error, match="not valid JSON"):
        synthetic.parse_reply(f"Prose.\n```syngate\n[{{\n```")
    cut = "The two edits.\n```syngate\n[{\"tool\": \"edit\", \"uid\": \"X\", \"description\": \"D"
    with pytest.raises(synthetic.protocol_error, match="cut off"):
        synthetic.parse_reply(cut)


@pytest.mark.syngate("SYNTHETIC-ANSWER-MIXED", "message")
def test_a_query_hands_the_text_of_a_mixed_answer_to_the_turn_as_a_message_and_returns_the_answer_for_its_calls(syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    reply = {"kind": "calls", "text": "I will remove it.", "calls": [{"tool": "query", "uid": "LEAF-001"}]}
    steps = []
    answer, session = synthetic.query({"mixed": Answering(reply)}, items, "ROOT", "Go.", "mixed", "model-a", "low", on_step=steps.append)
    assert answer == reply and session == "session-1"
    assert steps == [{"kind": "message", "text": "I will remove it."}]
    assert synthetic.parse_reply(answer) == ("calls", reply["calls"])


# The shape a Claude model behind a gateway leaked in place of its call block: native tool-use markup, a stray fence after it.
LEAKED = '\n<invoke name="shell">\n<parameter name="command">git status --short</parameter>\n</invoke>\n```\n'


@pytest.mark.syngate("SYNTHETIC-ANSWER-MARKUP")
def test_calls_written_as_native_tool_markup_without_a_call_block_are_refused_back_to_the_model_within_the_turn(server):
    base, app = server
    with pytest.raises(synthetic.protocol_error, match="tool-use markup"):
        synthetic.parse_reply(LEAKED)
    dsml = '<｜DSML｜function_calls>\n<｜DSML｜invoke name="query">\n</｜DSML｜invoke>\n</｜DSML｜function_calls>'
    bare = {"tool": "query", "uid": "LEAF-001"}
    broken = '{"kind":"calls","calls":[{"tool":"query"} {"tool":"query"}]}'
    malformed = (LEAKED, dsml, bare, json.dumps(bare), json.dumps([bare]), json.dumps(bare) * 2, broken,
                 {"calls": [bare]}, {"kind": "typo", "calls": [bare]}, {"kind": "text", "text": [bare]},
                 {"kind": "text", "text": "Note.", "typo": [bare]})
    for attempt in malformed:
        with pytest.raises(synthetic.protocol_error, match="syngate|answer object"):
            synthetic.parse_reply(attempt)
    for note in ('Write `<invoke name="query">` only as an example.', '```xml\n' + dsml + '\n```',
                 'Example: ' + json.dumps(bare), json.dumps(bare) + ' illustrates a bare call.', '> ' + dsml, 'Use ` ```syngate ` to open the block.'):
        assert synthetic.parse_reply(note) == ("chat", note)
    example = '````markdown\n```syngate\n' + json.dumps([bare]) + '\n```\n````'
    assert synthetic.parse_reply(example) == ('chat', example)
    for note in (LEAKED, dsml, broken, json.dumps(bare), example):
        assert synthetic.parse_reply({"kind": "text", "text": note}) == ("chat", note)
    block = '```syngate\n[{"tool": "query", "uid": "LEAF-001"}]\n```'
    with pytest.raises(synthetic.protocol_error, match='bare tool calls'):
        synthetic.parse_reply(json.dumps(bare) + '\n' + block)
    assert synthetic.parse_reply('<invoke name="query">\n</invoke>\n' + block)[0] == "calls"  # beside a call block the markup is only stripped
    assert synthetic.parse_reply("Write `<invoke>` in a prompt and the model may answer with it.") == (
        "chat", "Write `<invoke>` in a prompt and the model may answer with it.")  # a mention in prose is no markup
    app.connectors = {"echo": (scripted := Scripted(dsml, block, {"kind": "text", "text": "Read it."}))}
    outcome = turn(base, app, "ROOT", "Show the status.")
    assert outcome["applied"][0].startswith("- answer refused: ") and outcome["reply"] == "Read it."
    assert scripted.heard[1]["text"].startswith("Your last answer was refused") and "syngate" in scripted.heard[1]["text"]
    assert 'No calls ran' in scripted.heard[1]['text']
    assert outcome['calls'] == [bare] and len(scripted.heard) == 3


@pytest.mark.syngate("SYNTHETIC-ANSWER-EMPTY", "ends")
def test_a_text_answer_carrying_no_text_ends_the_turn_with_no_reply_rather_than_being_refused(server):
    base, app = server
    for empty in ("", " \n", {"kind": "text"}, {"kind": "text", "text": ""}, {"kind": "text", "text": " \n"}, {"kind": "text", "text": None}):
        assert synthetic.parse_reply(empty) == ("chat", "")
    assert synthetic.parse_reply({"kind": "text", "text": "Talk."}) == ("chat", "Talk.")
    for empty in ({"kind": "text"}, ""):
        app.connectors = {"echo": (scripted := Scripted(empty, {"kind": "text", "text": "Never asked."}))}
        outcome = turn(base, app, "ROOT", "Show the status.")
        assert outcome["reply"] == "" and not outcome.get("applied") and len(scripted.heard) == 1  # ended at once, nothing refused


@pytest.mark.syngate("SYNTHETIC-ANSWER-EMPTY", "chat")
def test_a_text_answer_carrying_no_text_shows_nothing_in_the_chat(server, chrome):
    base, app = server
    leaf = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"]')"
    page = open_chat(server, chrome, echo=Scripted({"kind": "text"}))
    send(page, "LEAF-001", "Show the status.")
    page.wait(f"{leaf}.querySelector('.chat-msg.user') && {leaf}.querySelector('.block-ai .chat-hide')?.textContent.includes('done')")
    assert live_chat(base, app, "LEAF-001")["log"][-1]["text"] == ""
    assert page.eval(f"{leaf}.querySelectorAll('.chat-log .chat-msg.ai').length") == 0


@pytest.mark.syngate("SYNTHETIC-ANSWER-NO-CALLS")
def test_an_empty_call_list_is_admitted_by_the_schema_ends_a_text_answer_and_refuses_a_calls_answer(server):
    base, app = server
    query = {"tool": "query", "uid": "LEAF-001"}
    assert synthetic.parse_reply({"kind": "text", "text": "Done.", "calls": []}) == ("chat", "Done.")  # an empty list is no call
    assert synthetic.parse_reply({"kind": "calls", "calls": [query]}) == ("calls", [query])
    for none in ({"kind": "calls", "calls": []}, {"kind": "calls", "text": "Reading the items first."}):  # a missing list is the empty one
        with pytest.raises(synthetic.protocol_error, match="non-empty"):
            synthetic.parse_reply(none)
    for text in (True, False):
        assert "minItems" not in synthetic.answer_schema(synthetic.LIBRARY, text=text)["properties"]["calls"]  # `calls: []` passes the schema
    app.connectors = {"echo": (scripted := Scripted({"kind": "calls", "calls": []}, {"kind": "text", "text": "Done.", "calls": []}))}
    outcome = turn(base, app, "ROOT", "Show the status.")
    assert outcome["reply"] == "Done." and len(outcome["applied"]) == 1 and "non-empty" in outcome["applied"][0]
    assert len(scripted.heard) == 2 and scripted.heard[1]["text"].startswith("Your last answer was refused")  # the empty text answer ended the turn
    app.connectors = {"echo": (scripted := Scripted({"kind": "calls", "text": "Reading the items first."}, {"kind": "text", "text": "Done."}))}
    outcome = turn(base, app, "ROOT", "Show the status.")
    assert outcome["reply"] == "Done." and len(outcome["applied"]) == 1 and "non-empty" in outcome["applied"][0]  # not ended on the announcement
    assert len(scripted.heard) == 2 and scripted.heard[1]["text"].startswith("Your last answer was refused")
