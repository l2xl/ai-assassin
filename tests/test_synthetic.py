# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Synthetic agent library: item seed context and AI connectors."""

import json
import os
import subprocess
import sys
import threading
import time

import pytest

import synthetic
import assassin_ui
import syngatelib

# Stub `claude`: answers the result event a non-interactive stream-json turn closes with, echoing its argv, the prompt read from its
# stdin and the seed file it was handed.
STUB_CLAUDE = """
import json, sys
argv, prompt = sys.argv[1:], json.loads(sys.stdin.readline())["message"]["content"]
if "rc-1" in prompt:
    print(json.dumps({"type": "result", "is_error": True, "result": "model overloaded"})); sys.exit(1)
seed = open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8").read()
print(json.dumps({"type": "result", "result": json.dumps({"argv": argv, "prompt": prompt, "seed": seed}), "session_id": "session-7", "is_error": False}))
"""


TESTS_ON = "\n# Tree features\ntest: enabled\n"
ACTIVE = " (active item)"


def _sections(items, *uids, active=None):
    return "".join(synthetic.item_section(synthetic.item_view(items, uid), "active item" if uid == active else None) for uid in uids)


@pytest.mark.syngate("SYNTHETIC-010")
def test_seed_context_opens_with_the_default_prompt_then_the_ancestry_the_item_and_its_descendants_each_once(syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "SIDE-A", "Side A.\n", parents=("ROOT",), order=10)
    make_item(syngate_dir, "SIDE-B", "Side B.\n", parents=("ROOT",), order=20)
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("SIDE-A", "SIDE-B"), order=20, tests=None)
    make_item(syngate_dir, "NOTE-001", "A note.\n", parents=("SIDE-B",), order=10)
    make_item(syngate_dir, "DEEP-001", "It shall go deep.\n", parents=("NOTE-001",), tests=None)
    items, errors = syngatelib.load_tree(syngate_dir)
    assert not errors
    prompt = synthetic.PROMPTS["default"] + TESTS_ON
    assert synthetic.seed_context(items, "ROOT") == prompt + _sections(items, "ROOT", active="ROOT") + (
        "\n# Descendants\n@SIDE-A — Side A.\n@LEAF-001 — It shall leaf.\n@SIDE-B — Side B.\n@NOTE-001 — A note.\n@DEEP-001 — It shall go deep.\n")
    assert synthetic.seed_context(items, "SIDE-B") == prompt + _sections(items, "ROOT", "SIDE-B", active="SIDE-B") + (
        "\n# Descendants\n@NOTE-001 — A note.\n@DEEP-001 — It shall go deep.\n@LEAF-001 — It shall leaf.\n")
    assert synthetic.seed_context(items, "NOTE-001") == prompt + _sections(items, "ROOT", "SIDE-B", "NOTE-001", active="NOTE-001") + (
        "\n# Descendants\n@DEEP-001 — It shall go deep.\n")
    assert synthetic.seed_context(items, "LEAF-001") == prompt + _sections(items, "ROOT", "SIDE-A", "SIDE-B", "LEAF-001", active="LEAF-001")


@pytest.mark.syngate("SYNTHETIC-SEED-UID")
def test_a_referenced_item_the_seed_context_holds_brings_no_second_copy_and_a_missing_one_is_appended_under_its_uid(syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "SIDE-A", "Side A.\n", parents=("ROOT",), order=10)
    make_item(syngate_dir, "SIDE-B", "Side B", parents=("ROOT",), order=20)
    make_item(syngate_dir, "LEAF-001", "Child title\n\nFull child statement.\n", parents=("SIDE-A",))
    items, _ = syngatelib.load_tree(syngate_dir)
    seed = synthetic.seed_context(items, "SIDE-A")
    assert seed.endswith(_sections(items, "ROOT", "SIDE-A", active="SIDE-A") + "\n# Descendants\n@LEAF-001 — Child title\n")
    assert synthetic.seed_context(items, "SIDE-B").endswith(_sections(items, "SIDE-B", active="SIDE-B"))
    contained = ("ROOT", "SIDE-A")
    extra = _sections(items, "SIDE-B", "LEAF-001")
    assert synthetic.referenced(items, "See @ROOT and @SIDE-A.", contained) == ""
    assert synthetic.referenced(items, "See @ROOT, @SIDE-B and @LEAF-001 and @SIDE-B again, not @GONE.", contained) == extra
    seen = {}

    class Recorder:
        models, efforts, modes = ("model-a",), ("low",), ()

        def dispatch(self, context, text, **_):
            seen["context"] = context
            return "ok", None
    synthetic.query({"rec": Recorder()}, items, "SIDE-A", "Compare @ROOT with @SIDE-B and @LEAF-001.", "rec", "model-a", "low")
    assert seen["context"] == seed + extra


@pytest.mark.syngate("SYNTHETIC-SEED-CONTEXT")
@pytest.mark.parametrize("git", [True, False], ids=["git", "no_git"])
def test_the_seed_context_ends_with_the_key_sources_of_the_selection_each_once(tmp_path, syngate_tree, git):
    syngate_dir, _ = syngate_tree
    if git:
        subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "root.py").write_text("ROOT = 1\n")
    (tmp_path / "src" / "leaf.py").write_text("```\nLEAF = 2")
    (syngate_dir / "ROOT.yml").write_text("---\nparents: []\nsources: [src/root.py]\ntest: enabled\nreview: enabled\n---\nRoot.\n")
    (syngate_dir / "SIDE-A.yml").write_text("---\nparents: [ROOT]\nsources: [src/leaf.py, src/root.py]\n---\nSide A.\n")
    (syngate_dir / "LEAF-001.yml").write_text("---\nparents: [SIDE-A]\nsources: [src/leaf.py, docs/GONE.md]\ntest: ~\n---\nIt shall leaf.\n")
    items, errors = syngatelib.load_tree(syngate_dir)
    assert not errors and synthetic.item_view(items, "SIDE-A")["sources"] == ["src/leaf.py", "src/root.py"]
    prompt = synthetic.PROMPTS["default"] + TESTS_ON
    root_source = "\n# Source src/root.py\n````\nROOT = 1\n````\n"
    leaf_sources = "\n# Source src/leaf.py\n````\n```\nLEAF = 2\n````\n" + "\n# Source docs/GONE.md\n(file not found)\n"
    selection = ("ROOT", "SIDE-A", "LEAF-001")
    outline = "\n# Descendants\n@SIDE-A — Side A.\n@LEAF-001 — It shall leaf.\n"
    assert synthetic.seed_context(items, "ROOT", root=tmp_path) == prompt + _sections(items, "ROOT", active="ROOT") + outline + root_source
    assert synthetic.seed_context(items, "SIDE-A", root=tmp_path) == (
        prompt + _sections(items, "ROOT", "SIDE-A", active="SIDE-A") + "\n# Descendants\n@LEAF-001 — It shall leaf.\n"
        + root_source + leaf_sources.removesuffix("\n# Source docs/GONE.md\n(file not found)\n"))
    seed = synthetic.seed_context(items, "LEAF-001", root=tmp_path)
    assert seed == prompt + _sections(items, *selection, active="LEAF-001") + root_source + leaf_sources
    assert synthetic.apply_call(items, "ROOT", {"tool": "context", "uid": "LEAF-001"}, syngate_dir=syngate_dir) == f"- context of LEAF-001:\n{seed}"
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    app.connectors = {"echo": EchoAnswer()}
    reply = app.chat({"uid": "LEAF-001", "connector": "echo", "model": "model-a", "effort": "low", "modes": ["tree"], "text": "Go."})["reply"]
    offered = synthetic.default_prompt(synthetic.offered_library(tmp_path)) + TESTS_ON
    assert app.git is git and (synthetic.LIBRARY["git"].text in reply) is git
    assert reply == offered + seed.removeprefix(prompt) + "|Go.|model-a|low||None"
    synthetic.apply_call(items, "ROOT", {"tool": "add", "uid": "LEAF-002", "description": "Second\n\nIt shall follow.", "sources": ["src/leaf.py"]}, syngate_dir=syngate_dir)
    assert items["LEAF-002"].sources == ["src/leaf.py"] and synthetic.seed_context(items, "LEAF-002", root=tmp_path).endswith(root_source + "\n# Source src/leaf.py\n````\n```\nLEAF = 2\n````\n")
    synthetic.apply_call(items, "ROOT", {"tool": "edit", "uid": "LEAF-002", "sources": []}, syngate_dir=syngate_dir)
    assert items["LEAF-002"].sources == [] and synthetic.seed_context(items, "LEAF-002", root=tmp_path).endswith("It shall follow.\n" + root_source)


def _library(folder):
    """A prompt library of two skills -- `rules` default, `brief` on request -- and one tool, written as front-matter markdown."""
    folder.mkdir(exist_ok=True)
    (folder / "rules.md").write_text("---\nkind: skill\ndescription: The rules\ndefault: true\n---\n# Rules\nFollow them.\n")
    (folder / "brief.md").write_text("---\nkind: skill\ndescription: Be brief\n---\n\nSay less.\n\n")
    (folder / "echo.md").write_text("---\nkind: tool\ndescription: Echo back\n---\n# Echo\n`{\"tool\": \"echo\"}` echoes.\n")
    (folder / "notes.txt").write_text("not a prompt")
    return synthetic.load_prompts(folder)


@pytest.mark.syngate("SYNTHETIC-PROMPTS")
def test_the_prompt_library_is_read_from_front_matter_markdown_files_by_name_as_skills_and_tools(tmp_path, syngate_tree):
    library = _library(tmp_path / "prompts")
    assert library == {
        "brief": synthetic.prompt("brief", "skill", "Be brief", False, "Say less.\n"),
        "echo": synthetic.prompt("echo", "tool", "Echo back", False, "# Echo\n`{\"tool\": \"echo\"}` echoes.\n"),
        "rules": synthetic.prompt("rules", "skill", "The rules", True, "# Rules\nFollow them.\n")}
    (tmp_path / "prompts" / "bare.md").write_text("No front matter.\n")
    assert synthetic.load_prompts(tmp_path / "prompts")["bare"] == synthetic.prompt("bare", "skill", "", False, "No front matter.\n")
    assert synthetic.LIBRARY == synthetic.load_prompts() and set(synthetic.PROMPTS) == set(synthetic.LIBRARY) | {synthetic.DEFAULT_PROMPT}
    assert all(synthetic.PROMPTS[name] == entry.text for name, entry in synthetic.LIBRARY.items())
    assert synthetic.SKILLS == {name: entry for name, entry in synthetic.LIBRARY.items() if entry.kind == "skill"}
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    assert synthetic.seed_context(items, "ROOT") == synthetic.PROMPTS[synthetic.DEFAULT_PROMPT] + TESTS_ON + _sections(items, "ROOT", active="ROOT")


@pytest.mark.syngate("SYNTHETIC-PROMPTS-DEFAULT")
def test_the_default_prompt_is_composed_of_the_default_skills_the_skills_on_request_and_every_tool(tmp_path):
    library = _library(tmp_path / "prompts")
    assert synthetic.default_prompt(library) == ("# Rules\nFollow them.\n\n# Skills on request\nLoad one with the `skill` tool:\n- `brief`: Be brief\n\n"
                                                 "# Echo\n`{\"tool\": \"echo\"}` echoes.\n")
    assert synthetic.default_prompt({"rules": library["rules"]}) == "# Rules\nFollow them.\n\n# Skills on request\nLoad one with the `skill` tool:\nnone\n"
    shipped = synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    assert shipped == synthetic.default_prompt(synthetic.LIBRARY) and not list(synthetic.PROMPTS_DIR.glob("CLAUDE.md"))
    assert all(entry.text in shipped for entry in synthetic.LIBRARY.values() if entry.kind == "tool" or (entry.default and entry.delivery != "native"))
    assert all(f'"tool": "{tool}"' in shipped for tool in synthetic.CALLS)


@pytest.mark.syngate("SYNTHETIC-SKILL-CALL-TOOL")
def test_the_tool_call_skill_is_a_default_skill_of_every_delivery_stating_the_round_and_no_carrier_of_the_answer():
    skill = synthetic.SKILLS["call_tool"]
    assert skill.default and skill.delivery is None and skill.text.startswith("# Tool calls\n")
    for phrase in ("text answer is your reply and ends the turn", "calls answer", "text said beside them", "applied in order",
                   "first refused one stops the batch", "next prompt", "bounded number of rounds"):
        assert phrase in skill.text
    for carrier in ("```syngate", "plain", '"text":', synthetic.ANSWER_TOOL, "awaited", "background"):  # what one carrier alone needs is a skill of its delivery
        assert carrier not in skill.text
    assert all(skill.text in synthetic.agent_prompt(agent, delivery=delivery) for agent in synthetic.load_agents().values() if not synthetic.is_verdict(agent) for delivery in synthetic.DELIVERIES)


@pytest.mark.syngate("SYNTHETIC-SKILL-SYNGATE")
def test_the_syngate_rules_skill_is_a_default_skill_stating_the_dag_rules():
    skill = synthetic.SKILLS["syngate"]
    assert skill.default and skill.text.startswith("# Syngate DAG rules\n")
    for phrase in ("directed acyclic graph", "testable statement", "split into children", "markdown files", "root-relative link",
                   "tags equal to the item UID", "numbered suffix", "thesis", "never repeats what the design file", "exactly one item",
                   "A design file is never a `sources` entry"):
        assert phrase in skill.text


@pytest.mark.syngate("SYNTHETIC-SKILL-DELEGATE")
def test_the_delegation_skill_is_a_default_skill_handing_a_change_to_the_best_fitting_item_and_on_to_its_separable_children_through_the_agent_call():
    skill = synthetic.SKILLS["delegate"]
    assert skill.default and skill.delivery is None and skill.text.startswith("# Delegation\n")
    shipped = synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    assert skill.text in shipped and synthetic.LIBRARY["agent"].kind == "tool" and synthetic.LIBRARY["agent"].text in shipped
    for phrase in ("change of the project", "fits it best", "the anchored item, the items of its seed context and those the exchange names by `@UID`",
                   "asking for no change stays in this session", "already states", "becomes a new item first", "`add`", "UID semantic",
                   '{"tool": "agent"', "a new session of that item, in its own context", "Only when the fit is the anchored item itself",
                   "with children", "`query`", "separable", "stays with you", "evidence to review", "[turn closed by the harness",
                   "Never send the same prompt again"):
        assert phrase in skill.text
    assert "route" not in synthetic.SKILLS and "first line" not in skill.text  # one skill, and no subagent of the connector's own to anchor
    for told in ("300 characters", "in parallel", "(active item)"):  # the agent tool and the seed context skill tell these
        assert told not in skill.text


@pytest.mark.syngate("SYNTHETIC-SKILL-SEED")
def test_the_seed_context_skill_is_a_default_skill_stating_the_headings_of_the_seed_and_that_what_it_holds_is_not_read_again():
    skill = synthetic.SKILLS["seed_context"]
    assert skill.default and skill.text.startswith("# Seed context\n") and skill.text in synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    for phrase in ("offered prompt library", "# Tree features", "`@UID`", "# Design <path>", "# Source <path>", "already read", "do not open, grep or query again"):
        assert phrase in skill.text


@pytest.mark.syngate("SYNTHETIC-SKILL-DELIVER")
def test_the_delivery_skill_is_a_default_skill_carrying_reworked_items_into_tests_and_sources_by_the_test_switch_the_seed_states(syngate_tree):
    skill = synthetic.SKILLS["deliver"]
    assert skill.default and skill.text.startswith("# Delivery\n") and skill.text in synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    for phrase in ("specification", "`test: enabled|disabled` under Tree features", "Enabled:", "tagged with the leaf's UID", "`test` call",
                   "passes", "Disabled:", "awaits no tests", "your judgement", "list no sources"):
        assert phrase in skill.text
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=(), features=("review",))
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",))
    items, _ = syngatelib.load_tree(syngate_dir)
    assert synthetic.features_section(items) == "\n# Tree features\ntest: disabled\n"
    assert synthetic.seed_context(items, "LEAF-001") == synthetic.PROMPTS["default"] + "\n# Tree features\ntest: disabled\n" + _sections(items, "ROOT", "LEAF-001", active="LEAF-001")
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    assert synthetic.seed_context(items, "LEAF-001").startswith(synthetic.PROMPTS["default"] + TESTS_ON + "\n@ROOT\n")


@pytest.mark.syngate("SYNTHETIC-SKILL-TEST-SETUP")
def test_the_test_setup_skill_is_a_skill_on_request_stating_the_setup_tags_placeholders_and_reports_and_the_api_and_delivery_name_it():
    skill = synthetic.SKILLS["test_setup"]
    assert not skill.default and skill.delivery is None and skill.text.startswith("# Test setup\n")
    shipped = synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    assert skill.text not in shipped and "- `test_setup`: " in shipped
    for phrase in ('"setup": {"run"', '"setup": null', "nearest one wins whole", "`syngate:`", "// syngate: VAULT-DEPOSIT", "@custom:syngate",
                   "exactly one tagged routine", "without a shell", "`{ids}`", "`{names}`", "`{tags}`", "`{uids}`", "`{paths}`", "{names:|}",
                   "`{report}`", "SYNGATE_COVERAGE_FILE", "SYNGATE_SELECT_FILE", "JUnit", "TAP", "CTRF", "exit status", "no result",
                   "--match-test ^({names:|})[(]", "unescaped", "wrapper script", "enclosing `describe` titles"):
        assert phrase in skill.text
    assert "design/" not in skill.text and ".md" not in skill.text  # self-contained for any project
    assert "`test_setup` skill" in synthetic.LIBRARY["syngate_api"].text and "`test_setup` skill" in synthetic.SKILLS["deliver"].text


@pytest.mark.syngate("SYNTHETIC-TOOL-SKILL")
def test_the_skill_call_brings_the_named_skill_back_as_the_next_prompt_and_an_unknown_name_is_refused(tmp_path, syngate_tree):
    assert synthetic.parse_reply({"kind": "calls", "calls": [{"tool": "skill", "name": "syngate"}]}) == ("calls", [{"tool": "skill", "name": "syngate"}])
    with pytest.raises(synthetic.protocol_error, match="missing name"):
        synthetic.parse_reply({"kind": "calls", "calls": [{"tool": "skill"}]})
    shape = next(shape for shape in synthetic.ANSWER_SCHEMA["properties"]["calls"]["items"]["anyOf"] if shape["properties"]["tool"]["const"] == "skill")
    assert shape["required"] == ["tool", "name"] and "uid" not in shape["properties"]
    assert synthetic.apply_call({}, "ROOT", {"tool": "skill", "name": "syngate"}) == "- skill syngate:\n" + synthetic.SKILLS["syngate"].text
    with pytest.raises(syngatelib.tree_error, match="unknown skill 'fly'"):
        synthetic.apply_call({}, "ROOT", {"tool": "skill", "name": "fly"})
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}
    ask = lambda: app.chat({"uid": "ROOT", "connector": "scripted", "model": "model-a", "effort": "low", "text": "Which rules?"})
    app.connectors = {"scripted": (scripted := ScriptedConnection(calls({"tool": "skill", "name": "call_tool"}), {"kind": "text", "text": "Got it."}))}
    result = ask()
    assert scripted.prompts[1] == (synthetic.RESULTS_PREAMBLE + "- skill call_tool:\n" + synthetic.SKILLS["call_tool"].text, "session-1")
    assert result["reply"] == "Got it." and result["session"] == "session-2"  # what was read stays out of the reply
    app.connectors = {"scripted": (scripted := ScriptedConnection(calls({"tool": "skill", "name": "fly"}), {"kind": "text", "text": "No such skill."}))}
    result = ask()
    assert scripted.prompts[1] == (synthetic.RESULTS_PREAMBLE + "- skill fly refused: unknown skill 'fly'", "session-1")
    assert (result["applied"], result["reply"]) == (["- skill fly refused: unknown skill 'fly'"], "No such skill.")


class EchoConnection:
    label, models, efforts, modes = "Echo", ("model-a", "model-b"), ("low", "high"), ("edit",)

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None):
        return f"{context}|{text}|{model}|{effort}|{','.join(modes)}|{session}", "session-1"


class EchoAnswer(EchoConnection):
    """The echo as a structured answer: the seed context it quotes carries the ```syngate example of the tool definitions."""

    def dispatch(self, context, text, **kwargs):
        reply, session = super().dispatch(context, text, **kwargs)
        return {"kind": "text", "text": reply}, session


@pytest.mark.syngate("SYNTHETIC-011")
def test_query_goes_through_the_selected_connection_model_and_effort(syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    items, _ = syngatelib.load_tree(syngate_dir)
    connectors = {"echo": EchoConnection(), "other": None}
    reply, session = synthetic.query(connectors, items, "LEAF-001", "What is missing?", "echo", "model-b", "high", modes=["edit"], session="session-0")
    assert (reply, session) == (synthetic.seed_context(items, "LEAF-001") + "|What is missing?|model-b|high|edit|session-0", "session-1")
    with pytest.raises(synthetic.query_error):
        synthetic.query(connectors, items, "LEAF-001", "hi", "echo", "model-a", "low", modes=["fly"])
    for uid, text, connector, model, effort in (("NOPE", "hi", "echo", "model-a", "low"), ("LEAF-001", "hi", "absent", "model-a", "low"),
                                                ("LEAF-001", "hi", "echo", "model-c", "low"), ("LEAF-001", "hi", "echo", "model-a", "max"),
                                                ("LEAF-001", "  ", "echo", "model-a", "low")):
        with pytest.raises(synthetic.query_error):
            synthetic.query(connectors, items, uid, text, connector, model, effort)


@pytest.mark.syngate("CLAUDE_CODE")
def test_claude_code_connector_dispatches_a_non_interactive_turn(tmp_path):
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_CLAUDE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    reply, session = connector.dispatch("Root.\nIt shall leaf.\n", "What is missing?", model="claude-sonnet-5", effort="low", session="session-6")
    echoed = json.loads(reply)
    assert session == "session-7" and echoed["seed"] == "Root.\nIt shall leaf.\n"
    argv = echoed["argv"]
    assert argv[:5] == ["-p", "--input-format", "stream-json", "--output-format", "stream-json"] and echoed["prompt"] == "What is missing?"
    for flag, value in (("--model", "claude-sonnet-5"), ("--effort", "low"), ("--resume", "session-6")):
        assert argv[argv.index(flag) + 1] == value
    assert "--model" not in json.loads(connector.dispatch("", "Defaults?")[0])["argv"]
    with pytest.raises(synthetic.connection_error, match="model overloaded"):
        connector.dispatch("", "rc-1")


@pytest.mark.syngate("CLAUDE_CODE-010")
def test_claude_code_settings_list_models_by_display_name_efforts_and_modes():
    settings = synthetic.claude_code_connector().settings()
    assert settings["label"] == "Claude Code"
    assert all(model["efforts"] == list(synthetic.CLAUDE_MODEL_EFFORTS[model["id"]]) for model in settings["models"])
    assert not [model for model in settings["models"] if model["name"].startswith("claude")]
    assert [(mode["id"], mode["label"], mode["hint"], mode["default"], mode["advanced"]) for mode in settings["modes"]] == [
        ("internet", "Internet", "search and fetch the web", True, False),
        ("bash", "Raw command", "run shell commands", False, True), ("workflows", "Workflows", "run workflow scripts", False, True)]


@pytest.mark.syngate("AI_CONNECTION-DEFAULT", "settings")
def test_every_connection_reports_a_default_model_with_an_effort_that_model_supports():
    for connector in synthetic.CONNECTORS.values():
        settings = connector().settings()
        models = {model["id"]: model["efforts"] for model in settings["models"]}
        default = settings["default"]
        assert default["model"] in models
        assert default["effort"] is None or default["effort"] in models[default["model"]]


@pytest.mark.syngate("CLAUDE_CODE-DEFAULT")
def test_claude_code_starts_with_sonnet_at_high_effort():
    assert synthetic.claude_code_connector().settings()["default"] == {"model": "sonnet", "effort": "high"}


@pytest.mark.syngate("CLAUDE_CODE-MODEL-SELECT")
def test_claude_models_are_unversioned_aliases_passed_to_the_cli_unchanged(tmp_path):
    settings = synthetic.claude_code_connector().settings()
    assert [model["id"] for model in settings["models"]] == ["fable", "opus", "sonnet", "haiku"]
    assert [model["name"] for model in settings["models"]] == ["fable", "opus", "sonnet", "haiku"]
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_CLAUDE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    argv = json.loads(connector.dispatch("", "Go.", model="opus")[0])["argv"]
    assert argv[argv.index("--model") + 1] == "opus"


@pytest.mark.syngate("CLAUDE_CODE-EFFORT-SELECT")
def test_every_claude_model_offers_all_effort_levels_passed_to_the_cli(tmp_path):
    levels = ["low", "medium", "high", "xhigh", "max"]
    assert all(model["efforts"] == levels for model in synthetic.claude_code_connector().settings()["models"])
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_CLAUDE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    for level in levels:
        argv = json.loads(connector.dispatch("", "Go.", model="haiku", effort=level)[0])["argv"]
        assert argv[argv.index("--effort") + 1] == level
    assert "--effort" not in json.loads(connector.dispatch("", "Go.", model="haiku")[0])["argv"]


def _mode_argv(tmp_path, modes):
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_CLAUDE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    library = {name: entry for name, entry in synthetic.LIBRARY.items() if entry.kind != "skill" or entry.default}  # no skill on request, so no `Skill` tool beside the modes'
    return json.loads(connector.dispatch("", "Go.", modes=modes, library=library)[0])["argv"]


@pytest.mark.syngate("CLAUDE_CODE-020")
def test_claude_code_has_no_edit_mode_of_its_own_and_never_accepts_edits(tmp_path):
    assert "edit" not in synthetic.claude_code_connector.modes
    for modes in ([], list(synthetic.claude_code_connector.modes)):
        argv = _mode_argv(tmp_path, modes)
        assert "--permission-mode" not in argv and "acceptEdits" not in argv


@pytest.mark.syngate("CLAUDE_CODE-030")
def test_internet_mode_allows_the_web_tools(tmp_path):
    argv = _mode_argv(tmp_path, ["internet"])
    assert argv[argv.index("--allowedTools") + 1] == "WebSearch,WebFetch" and "--permission-mode" not in argv
    assert "--allowedTools" not in _mode_argv(tmp_path, [])


@pytest.mark.syngate("CLAUDE_CODE-040")
def test_workflows_mode_allows_the_workflow_tool(tmp_path):
    argv = _mode_argv(tmp_path, ["workflows"])
    assert argv[argv.index("--allowedTools") + 1] == "Workflow"
    combined = _mode_argv(tmp_path, ["internet", "workflows"])
    assert combined[combined.index("--allowedTools") + 1] == "WebSearch,WebFetch,Workflow"


@pytest.mark.syngate("CLAUDE_CODE-BASH-MODE")
def test_raw_command_mode_allows_the_shell_tool(tmp_path):
    argv = _mode_argv(tmp_path, ["bash"])
    assert argv[argv.index("--allowedTools") + 1] == "Bash" and "--permission-mode" not in argv
    assert argv[argv.index("--disallowedTools") + 1] == ",".join(synthetic.claude_code_connector.denied)  # the tree stays closed to the shell too
    bare = _mode_argv(tmp_path, ["internet", "workflows"])
    assert "Bash" not in bare[bare.index("--allowedTools") + 1]


@pytest.mark.syngate("CLAUDE_CODE-050")
def test_the_seed_context_is_the_appended_system_prompt(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB_CLAUDE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    seed = synthetic.seed_context(items, "ROOT")
    echoed = json.loads(connector.dispatch(seed, "Go.")[0])
    assert echoed["seed"] == seed and "--append-system-prompt" not in echoed["argv"]
    assert synthetic.LIBRARY["syngate_api"].text in synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]


@pytest.mark.syngate("CLAUDE_CODE-TREE-GUARD")
def test_tree_files_are_denied_to_read_and_edit_in_every_mode(tmp_path):
    for modes in ([], ["internet"], ["internet", "bash", "workflows"]):
        argv = _mode_argv(tmp_path, modes)
        assert {"Read(syngate/**)", "Edit(syngate/**)", "Write(syngate/**)"} <= set(argv[argv.index("--disallowedTools") + 1].split(","))


@pytest.mark.syngate("CLAUDE_CODE-NO-AGENT")
def test_own_agent_and_task_tools_are_denied_and_never_allowed_in_every_mode(tmp_path):
    for modes in ([], ["internet"], list(synthetic.claude_code_connector.modes)):
        argv = _mode_argv(tmp_path, modes)
        allowed = argv[argv.index("--allowedTools") + 1].split(",") if "--allowedTools" in argv else []
        assert {"Agent", "Task"} <= set(argv[argv.index("--disallowedTools") + 1].split(",")) and not {"Agent", "Task"} & set(allowed)


@pytest.mark.syngate("CLAUDE_CODE-TOOL-SET", "argv")
def test_the_cli_is_named_its_whole_built_in_tool_set_read_the_tools_of_the_modes_and_the_skill_tool(tmp_path):
    named = lambda argv: argv[argv.index("--tools") + 1].split(",")
    assert named(_mode_argv(tmp_path, [])) == ["Read"]
    assert named(_mode_argv(tmp_path, ["internet"])) == ["Read", "WebSearch", "WebFetch"]
    assert named(_mode_argv(tmp_path, ["internet", "bash", "workflows"])) == ["Read", "WebSearch", "WebFetch", "Bash", "Workflow"]
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(tmp_path / "claude_stub.py")), cwd=tmp_path)
    skilled = {"zeta": synthetic.prompt("zeta", "skill", "Use when asked for zeta", False, "Zeta.\n")}
    assert named(json.loads(connector.dispatch("", "Go.", modes=["internet"], library=skilled)[0])["argv"]) == ["Read", "WebSearch", "WebFetch", "Skill"]


# Stub `claude` echoing its arguments and the environment it was started in.
STUB_ENVIRONMENT = """
import json, os, sys
sys.stdin.readline()
print(json.dumps({"type": "result", "result": json.dumps({"argv": sys.argv[1:], "env": dict(os.environ)}), "session_id": "s", "is_error": False}))
"""


@pytest.mark.syngate("CLAUDE_CODE-ISOLATION", "argv")
def test_every_cli_call_leaves_out_the_setting_sources_the_mcp_servers_the_auto_memory_and_the_bundled_skills(tmp_path):
    stub = tmp_path / "environment_stub.py"
    stub.write_text(STUB_ENVIRONMENT)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    for kwargs in ({}, {"modes": list(synthetic.claude_code_connector.modes)}, {"agent": synthetic.load_agents()["test"]}):
        echoed = json.loads(connector.dispatch("", "Go.", **kwargs)[0])
        argv, env = echoed["argv"], echoed["env"]
        assert argv[argv.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in argv
        assert json.loads(argv[argv.index("--mcp-config") + 1]) == {"mcpServers": {}}
        assert env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1" and env["CLAUDE_CODE_DISABLE_BUNDLED_SKILLS"] == "1"


# Stub `claude` answering through structured output, the reply text being something else entirely.
STUB_STRUCTURED = """
import json
print(json.dumps({"type": "result", "result": "the text the model also printed", "structured_output": {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]},
                  "session_id": "session-8", "is_error": False}))
"""


@pytest.mark.syngate("CLAUDE_CODE-060")
def test_the_answer_schema_carries_the_kind_and_every_tool_call_and_no_text_and_the_structured_output_is_the_answer(tmp_path):
    stub = tmp_path / "environment_stub.py"
    stub.write_text(STUB_ENVIRONMENT)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)

    def handed(**kwargs):
        """The schema a dispatch hands the CLI."""
        argv = json.loads(connector.dispatch("", "Go.", **kwargs)[0])["argv"]
        return json.loads(argv[argv.index("--json-schema") + 1])

    schema, worker = handed(), synthetic.load_agents()["test"]
    assert set(schema["properties"]) == {"kind", "calls"} and schema["additionalProperties"] is False  # no field for text, and none admitted
    assert schema == synthetic.answer_schema(synthetic.LIBRARY, text=False) and schema["properties"]["kind"]["enum"] == ["text", "calls"]
    for answer in (schema, synthetic.ANSWER_SCHEMA):
        shapes = {shape["properties"]["tool"]["const"]: shape["required"] for shape in answer["properties"]["calls"]["items"]["anyOf"]}
        assert shapes == {tool: ["tool", *fields] for tool, fields in synthetic.CALLS.items()}
    agent = handed(agent=worker)  # the turn of an off-context agent alike
    assert set(agent["properties"]) == {"kind", "calls"} and agent == synthetic.agent_schema(worker, text=False) and agent != schema
    assert {shape["properties"]["tool"]["const"] for shape in agent["properties"]["calls"]["items"]["anyOf"]} == set(synthetic.agent_calls(worker))
    structured = tmp_path / "structured_stub.py"
    structured.write_text(STUB_STRUCTURED)
    answer, session = synthetic.claude_code_connector(cli=(sys.executable, str(structured)), cwd=tmp_path).dispatch("", "Go.")
    assert (answer, session) == ({"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}, "session-8")
    assert synthetic.parse_reply(answer) == ("calls", [{"tool": "query", "uid": "ROOT"}])
    assert synthetic.parse_reply({"kind": "text", "text": "Talk."}) == ("chat", "Talk.")
    for mixed in ({"kind": "text", "text": "Both.", "calls": [{"tool": "remove", "uid": "X"}]}, {"kind": "calls", "text": "Both.", "calls": [{"tool": "remove", "uid": "X"}]}):
        assert synthetic.parse_reply(mixed) == ("calls", [{"tool": "remove", "uid": "X"}])  # the text beside the calls is split off
    with pytest.raises(synthetic.protocol_error, match="missing"):
        synthetic.parse_reply({"kind": "calls", "calls": [{"tool": "context"}]})


class ScriptedConnection:
    """Answers the scripted structured answers in turn, keeping every prompt it was handed."""
    label, models, efforts, modes = "Scripted", ("model-a",), ("low",), ()

    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        self.prompts.append((text, session))
        return self.answers[min(len(self.prompts), len(self.answers)) - 1], f"session-{len(self.prompts)}"


@pytest.mark.syngate("SYNTHETIC-021")
def test_the_results_of_every_call_go_back_into_the_session_until_a_text_answer_ends_the_turn(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}
    query, add = {"tool": "query", "uid": "ROOT"}, {"tool": "add", "uid": "LEAF-002", "description": "Second\n\nIt shall follow."}
    agent = {"tool": "agent", "uid": "LEAF-002", "prompt": "Check it."}
    ask = lambda connection: app.chat({"uid": "ROOT", "connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"], "text": "Add a second leaf."})

    app.connectors = {"scripted": (scripted := ScriptedConnection(calls(query), calls(add, query), calls(agent), {"kind": "text", "text": "Checked."},
                                                                  {"kind": "text", "text": "Done."}))}
    result = ask(scripted)
    assert [session for _, session in scripted.prompts] == [None, "session-1", "session-2", None, "session-3"]
    assert scripted.prompts[3][0] == "Check it." and scripted.prompts[4][0] == synthetic.RESULTS_PREAMBLE + "- agent LEAF-002 (session LEAF-002/1): Checked."
    assert scripted.prompts[0][0] == "Add a second leaf."
    for prompt, children in ((scripted.prompts[1][0], ["LEAF-001"]), (scripted.prompts[2][0], ["LEAF-001", "LEAF-002"])):
        assert prompt.startswith(synthetic.RESULTS_PREAMBLE) and json.loads(prompt.split("- ROOT: ", 1)[1])["children"] == children
    assert scripted.prompts[2][0].split("\n")[1] == "- added LEAF-002 under ROOT"
    assert result["session"] == "session-5" and result["calls"] == [query, add, query, agent]
    assert (result["applied"], result["reply"]) == (["- added LEAF-002 under ROOT", "- agent LEAF-002 (session LEAF-002/1): Checked."], "Done.")  # what was read stays out of the reply

    app.connectors = {"scripted": (changing := ScriptedConnection(calls(dict(add, uid="LEAF-003")), {"kind": "text", "text": "Added."}))}
    result = ask(changing)  # an answer of changing calls alone does not end the turn: its results go back too
    assert changing.prompts[1] == (synthetic.RESULTS_PREAMBLE + "- added LEAF-003 under ROOT", "session-1") and len(changing.prompts) == 2
    assert (result["applied"], result["reply"], result["session"]) == (["- added LEAF-003 under ROOT"], "Added.", "session-2")

    app.connectors = {"scripted": (looping := ScriptedConnection(calls(query)))}  # the same read every round: the stall breaker closes it after three, and the closing prompt is answered with calls again
    with pytest.raises(assassin_ui.ApiError, match="kept querying") as refused:
        ask(looping)
    assert len(looping.prompts) == 4 and refused.value.extra["session"] == "session-4"

    app.connectors = {"scripted": (unknown := ScriptedConnection(calls(query, {"tool": "query", "uid": "LEAF-009"}), {"kind": "text", "text": "No such leaf."}))}
    result = ask(unknown)
    assert unknown.prompts[1][0].startswith(synthetic.RESULTS_PREAMBLE + "- ROOT: ") and unknown.prompts[1][0].endswith("\n- query LEAF-009 refused: unknown UID 'LEAF-009'")
    assert (result["applied"], result["reply"]) == (["- query LEAF-009 refused: unknown UID 'LEAF-009'"], "No such leaf.") and len(unknown.prompts) == 2


# Stub `syngate test`: records one coverage line per addressed binding -- `two` failing with a log -- and keeps the argv it was run with.
STUB_RUNNER = """
import json, sys
argv = sys.argv[1:]
open(sys.argv[0] + ".argv", "a").write(" ".join(argv) + "\\n")
bound = {"LEAF-001": ["one", "two"], "LEAF-002": [""]}
with open(argv[argv.index("--coverage-out") + 1], "a") as out:
    for leaf in argv[1:argv.index("--build-dir")]:
        uid, _, name = leaf.partition(":")
        if name and name not in bound[uid]:
            print(f"{uid}: no binding named {name}")
            continue
        for binding in ([name] if name else bound[uid]):
            failed = binding == "two"
            out.write(json.dumps({"tags": [uid] + ([binding] if binding else []), "passed": not failed, "name": "", "log": "boom" if failed else ""}) + "\\n")
"""


@pytest.mark.syngate("SYNTHETIC-TOOL-SYNGATE")
def test_a_test_call_runs_the_bound_routines_through_the_page_runner_and_reports_the_outcome(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests={"one": None, "two": None})
    make_item(syngate_dir, "LEAF-002", "It shall follow.\n", parents=("ROOT",), order=10, tests=None)
    stub = tmp_path / "runner_stub.py"
    stub.write_text(STUB_RUNNER)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir, cli_prefix=[sys.executable, str(stub)])
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}
    everything, narrowed = {"tool": "test", "uid": "@"}, {"tool": "test", "uid": "LEAF-001", "name": "two"}
    ask = lambda: app.chat({"uid": "ROOT", "connector": "scripted", "model": "model-a", "effort": "low", "text": "Run the tests."})

    matched, undeclared = {"tool": "test", "uid": "LEAF-*"}, {"tool": "test", "uid": "LEAF-001", "name": "three"}
    app.connectors = {"scripted": (scripted := ScriptedConnection(calls(everything), calls(narrowed), calls(matched, undeclared), {"kind": "text", "text": "Done."}))}
    (tmp_path / app.run_coverage).write_text(json.dumps({"tags": ["LEAF-001", "three"], "passed": True, "name": "earlier", "log": ""}) + "\n")
    result = ask()
    runs = (tmp_path / "runner_stub.py.argv").read_text().splitlines()
    assert [run.split(" --build-dir")[0] for run in runs] == ["test LEAF-001 LEAF-002", "test LEAF-001:two", "test LEAF-001 LEAF-002", "test LEAF-001:three"]
    assert not any(run.endswith(f"--coverage-out {app.run_coverage}") for run in runs)  # every run records apart, folded into the page's after
    outcome, again, unrun = scripted.prompts[1][0], scripted.prompts[2][0], scripted.prompts[3][0]
    assert outcome == synthetic.RESULTS_PREAMBLE + "- LEAF-001:one: pass\n- LEAF-001:two: fail\n- LEAF-002: pass\nLEAF-001:two output:\nboom"
    assert again == synthetic.RESULTS_PREAMBLE + "- LEAF-001:two: fail\nLEAF-001:two output:\nboom"
    assert unrun == synthetic.RESULTS_PREAMBLE + ("- LEAF-001:one: pass\n- LEAF-001:two: fail\n- LEAF-002: pass\nLEAF-001:two output:\nboom\n"  # a glob addresses its leaves
                                                  "- LEAF-001:three: fail\nLEAF-001:three output:\nLEAF-001: no binding named three")  # no record: the runner's own words
    assert result["calls"] == [everything, narrowed, matched, undeclared] and result["applied"][-1].endswith("no binding named three") and result["reply"] == "Done." and result["session"] == "session-4"
    axes = syngatelib.compute_axes(app._load(), syngatelib.load_coverage([app.run_coverage])[0])
    assert (axes["LEAF-001"]["test"], axes["LEAF-002"]["test"], axes["ROOT"]["test"]) == (syngatelib.TEST_FAILED, syngatelib.TEST_PASSED, syngatelib.TEST_FAILED)

    app.connectors = {"scripted": (busy := ScriptedConnection(calls(everything), {"kind": "text", "text": "Later."}))}
    app.jobs.start([sys.executable, "-c", "import time; time.sleep(60)"], cwd=tmp_path)
    try:
        result = ask()
        assert busy.prompts[1][0].startswith(synthetic.RESULTS_PREAMBLE + "- test ROOT refused: a run is already in progress")
        assert result["applied"][0].startswith("- test ROOT refused: a run is already in progress") and result["reply"] == "Later."
        assert len((tmp_path / "runner_stub.py.argv").read_text().splitlines()) == 4
    finally:
        app.jobs.cancel()

    items = app._load()
    assert synthetic.parse_reply({"kind": "calls", "calls": [named := {"tool": "edit", "uid": "LEAF-002", "tests": ["api", "page"]}]}) == ("calls", [named])
    assert synthetic.apply_call(items, "ROOT", named, syngate_dir=syngate_dir) == "- edited LEAF-002"  # the bindings the routines are tagged with
    assert app._load()["LEAF-002"].tests == {"api": None, "page": None} and synthetic.item_view(items, "LEAF-002")["tests"] == ["api", "page"]
    with pytest.raises(syngatelib.tree_error):
        synthetic.apply_call(items, "ROOT", {"tool": "edit", "uid": "LEAF-002", "tests": ["", "api"]}, syngate_dir=syngate_dir)


@pytest.mark.syngate("SYNTHETIC-TOOL-TEST-CALL")
def test_a_test_call_runs_its_uids_as_one_run_and_every_test_call_of_a_batch_as_a_run_of_its_own(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests={"one": None, "two": None})
    make_item(syngate_dir, "LEAF-002", "It shall follow.\n", parents=("ROOT",), order=10, tests=None)
    stub = tmp_path / "runner_stub.py"
    stub.write_text(STUB_RUNNER)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir, cli_prefix=[sys.executable, str(stub)])
    listed, narrowed = {"tool": "test", "uid": ["LEAF-002", "@"]}, {"tool": "test", "uid": "LEAF-001", "name": "two"}
    assert synthetic.parse_reply({"kind": "calls", "calls": [listed, narrowed]}) == ("calls", [listed, narrowed])
    app.connectors = {"scripted": (scripted := ScriptedConnection({"kind": "calls", "calls": [listed, narrowed]}, {"kind": "text", "text": "Done."}))}
    result = app.chat({"uid": "ROOT", "connector": "scripted", "model": "model-a", "effort": "low", "text": "Run the tests."})
    runs = (tmp_path / "runner_stub.py.argv").read_text().splitlines()
    assert [run.split(" --build-dir")[0] for run in runs] == ["test LEAF-002 LEAF-001", "test LEAF-001:two"]  # the list in one run, the next call in its own
    first = "- LEAF-002: pass\n- LEAF-001:one: pass\n- LEAF-001:two: fail\nLEAF-001:two output:\nboom"
    second = "- LEAF-001:two: fail\nLEAF-001:two output:\nboom"
    assert scripted.prompts[1][0] == synthetic.RESULTS_PREAMBLE + first + "\n" + second
    assert result["applied"] == [first, second] and result["reply"] == "Done."

    with pytest.raises(synthetic.protocol_error, match="single UID"):  # `name` narrows one UID alone
        synthetic.parse_reply({"kind": "calls", "calls": [{"tool": "test", "uid": ["LEAF-001", "LEAF-002"], "name": "two"}]})
    with pytest.raises(synthetic.protocol_error):
        synthetic.parse_reply({"kind": "calls", "calls": [{"tool": "test", "uid": []}]})


class DelegatedConnection(ScriptedConnection):
    """The parent's scripted answers; a delegated `Do …` prompt is answered only once two of them are out at the same time, `Hold`
    once released."""
    models = ("model-a", "model-b")

    def __init__(self, *answers):
        super().__init__(*answers)
        self.gate, self.release = threading.Barrier(2, timeout=5), threading.Event()

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        if text == "Hold":
            self.release.wait(5)
            return {"kind": "text", "text": "Held."}, None
        if not text.startswith("Do "):
            return super().dispatch(context, text, model, effort, modes, session, on_step)
        on_step({"kind": "reasoning", "text": f"On it: {text}", "at": 0.0})
        try:
            self.gate.wait()
        except threading.BrokenBarrierError:
            return {"kind": "text", "text": "alone"}, None
        return {"kind": "text", "text": f"did: {text}"}, f"session-{model}"


def _awaited(predicate):
    deadline = time.monotonic() + 5
    while not predicate() and time.monotonic() < deadline:
        time.sleep(0.02)
    return predicate()


class HaltedConnection(ScriptedConnection):
    """Answers the `held` prompt once released, telling whether the turn was stopped by then."""

    def __init__(self, held, *answers):
        super().__init__(*answers)
        self.held, self.release, self.halted = held, threading.Event(), None

    def dispatch(self, context, text, stopped=lambda: False, **kwargs):
        if text == self.held:
            self.release.wait(5)
            self.halted = stopped()
        return super().dispatch(context, text, **kwargs)


@pytest.mark.syngate("CLAUDE_CODE-080", "gate")
def test_a_stop_closes_the_turns_gate_so_no_call_run_or_delegation_is_applied_past_it(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    setup = {"connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}
    batch = {"kind": "calls", "calls": [{"tool": "add", "uid": "LEAF-002", "description": "Late.\n"}, {"tool": "test", "uid": "LEAF-001"},
                                        {"tool": "agent", "uid": "LEAF-001", "prompt": "Do the leaf"}]}

    app.connectors = {"scripted": (connection := HaltedConnection("Go.", batch, {"kind": "text", "text": "Never."}))}
    turn = app.start_turn({**setup, "uid": "ROOT", "text": "Go."})["turn"]
    assert _awaited(lambda: app._turn(turn).taking)  # the round out with its connection
    app.stop_turn(turn)
    connection.release.set()
    outcome = app.turn_snapshot(turn, wait=5)
    assert connection.halted is True and (outcome["status"], outcome["error"]) == (409, "turn stopped")
    assert "LEAF-002" not in app._load() and app.jobs.current is None and "LEAF-001/1" not in app.chats
    closing = app.chats_snapshot()["chats"]["ROOT/1"]["log"][-1]  # the closing message also carries the turn's timing and activity (`log_fields`)
    assert len(connection.prompts) == 1 and (closing["role"], closing["text"]) == ("stopped", "turn stopped")

    connection = HaltedConnection("Hold", {"kind": "calls", "calls": [{"tool": "agent", "uid": "LEAF-001", "prompt": "Hold"}]}, {"kind": "text", "text": "Never."})
    app.connectors = {"scripted": connection}
    parent = app.start_turn({**setup, "uid": "ROOT", "text": "Delegate."})["turn"]
    assert _awaited(lambda: "LEAF-001/1" in app.chats and app.chats["LEAF-001/1"].running)
    app.stop_turn(parent)
    assert app.chats["LEAF-001/1"].turn.stopped
    connection.release.set()
    stopped = app.turn_snapshot(parent, wait=5)
    assert (stopped["status"], stopped["applied"], stopped["error"]) == (409, ["- agent LEAF-001 (session LEAF-001/1): turn stopped"], "turn stopped")


@pytest.mark.syngate("SYNTHETIC-TOOL-AGENT")
def test_the_agent_calls_of_a_batch_run_in_parallel_each_a_new_session_of_its_item_and_report_back_as_the_next_prompt_naming_it(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    make_item(syngate_dir, "LEAF-002", "It shall follow.\n", parents=("ROOT",), order=10, tests=None)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}
    leaf = {"tool": "agent", "uid": "LEAF-001", "prompt": "Do the leaf", "model": "model-b"}
    other = {"tool": "agent", "uid": "LEAF-002", "prompt": "Do the other"}
    setup = {"connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}

    app.connectors = {"scripted": (connection := DelegatedConnection(calls(leaf, other), {"kind": "text", "text": "All done."}))}
    started = app.start_turn({**setup, "uid": "ROOT", "text": "Split the work."})
    outcome = app.turn_snapshot(started["turn"], wait=10)
    chats = app.chats_snapshot()["chats"]
    reports = ["- agent LEAF-001 (session LEAF-001/1): did: Do the leaf", "- agent LEAF-002 (session LEAF-002/1): did: Do the other"]
    assert started["turn"] == "ROOT/1:1" and outcome["applied"] == reports and outcome["reply"] == "All done."
    assert connection.prompts[1][0] == synthetic.RESULTS_PREAMBLE + "\n".join(reports)
    for child, prompt, model in (("LEAF-001", "Do the leaf", "model-b"), ("LEAF-002", "Do the other", "model-a")):
        whole = app.chat_snapshot(f"{child}/1")  # a session of its own, begun by the calling turn, and not the item's live one
        assert chats[f"{child}/1"]["filed"] and chats[f"{child}/1"]["origin"] == whole["origin"] == "ROOT/1:1" and child not in app.chats
        assert whole["log"][0] == {"role": "user", "text": prompt, "agent": "ROOT/1:1"}
        assert (whole["log"][1]["text"], whole["model"], whole["session"]) == (f"did: {prompt}", model, f"session-{model}")
    agents = [step for step in outcome["steps"] if step["kind"] == "agent"]
    assert _without_at(agents) == [{"kind": "agent", "uid": child, "session": f"{child}/1", "prompt": prompt, "report": f"did: {prompt}"}  # the link, never the steps
                                   for child, prompt in (("LEAF-001", "Do the leaf"), ("LEAF-002", "Do the other"))]

    held = app.start_turn({**setup, "uid": "LEAF-001", "text": "Hold"})["turn"]  # the item's live session runs a turn: a busy item refuses nothing
    connection.prompts.clear()
    connection.answers = [calls(dict(other, prompt="Hold"), dict(leaf, prompt="Hold"), {"tool": "agent", "uid": "@", "prompt": "Me"}), {"kind": "text", "text": "Noted."}]
    threading.Timer(0.3, connection.release.set).start()
    result = app.chat({**setup, "uid": "ROOT", "text": "Again."})
    busy = ("- agent LEAF-002 (session LEAF-002/2): Held.\n- agent LEAF-001 (session LEAF-001/3): Held.\n"
            "- agent ROOT refused: the anchored item runs this turn — delegate to another item or do the work in this turn")
    assert ("\n".join(result["applied"]), result["reply"]) == (busy, "Noted.") and connection.prompts[1][0] == synthetic.RESULTS_PREAMBLE + busy  # the refusal ends the batch and comes back
    assert held == "LEAF-001/2:1" and app.turn_snapshot(held, wait=5)["reply"] == "Held."
    assert [m["text"] for m in app.chats["LEAF-001"].log] == ["Hold", "Held."] and app.chats["LEAF-001"] is app.chats["LEAF-001/2"]  # the live session went on untouched

    connection.release.clear()
    app.connectors["scripted"].answers = [calls(dict(other, prompt="Hold"))]
    parent = app.start_turn({**setup, "uid": "ROOT", "text": "Once more."})["turn"]
    assert _awaited(lambda: "LEAF-002/3" in app.chats and app.chats["LEAF-002/3"].running)
    app.stop_turn(parent)
    assert _awaited(lambda: app.chats["LEAF-002/3"].turn.stopped)
    connection.release.set()
    stopped = app.turn_snapshot(parent, wait=5)
    assert (stopped["status"], stopped["applied"], stopped["error"]) == (409, ["- agent LEAF-002 (session LEAF-002/3): turn stopped"], "turn stopped")

    connection.release.clear()
    connection.prompts.clear()
    connection.answers = [calls(dict(other, prompt="Hold")), {"kind": "text", "text": "Answered first."}, {"kind": "text", "text": "Received."}]
    waiting = app.start_turn({**setup, "uid": "ROOT", "text": "Await another."})["turn"]
    assert _awaited(lambda: "LEAF-002/4" in app.chats and app.chats["LEAF-002/4"].running)
    app.start_turn({**setup, "uid": "ROOT", "text": "Newer question.", "queue": True})
    try:
        assert app.turn_snapshot(waiting, wait=2).get("reply") == "Answered first."
        assert app.chats["LEAF-002/4"].running and "Newer question." in connection.prompts[-1][0]
    finally:
        connection.release.set()
    assert _awaited(lambda: app.chats["ROOT/1"].log[-1]["text"] == "Received.")
    assert "LEAF-002/4" in connection.prompts[-1][0] and "Held." in connection.prompts[-1][0]

    connection.prompts.clear()
    connection.answers = [calls({"tool": "agent", "uid": "@", "prompt": "Me"}), {"kind": "text", "text": "Alone then."}]
    itself = app.turn_snapshot(app.start_turn({**setup, "uid": "ROOT", "text": "Delegate to yourself."})["turn"], wait=5)
    assert (itself["applied"], itself["reply"]) == (["- agent ROOT refused: the anchored item runs this turn — delegate to another item or do the work in this turn"], "Alone then.")


@pytest.mark.syngate("SYNTHETIC-TOOL-AGENT-BACKGROUND")
def test_a_background_agent_call_is_answered_at_once_the_parent_turn_ends_while_the_child_runs_and_its_report_heads_the_next_message(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    setup = {"connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}
    hold = {"tool": "agent", "uid": "LEAF-001", "prompt": "Hold"}
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}

    assert synthetic.parse_reply(calls({**hold, "background": True}))[0] == "calls"
    with pytest.raises(synthetic.protocol_error, match="background"):
        synthetic.parse_reply(calls({**hold, "background": "yes"}))
    shapes = synthetic.ANSWER_SCHEMA["properties"]["calls"]["items"]["anyOf"]
    assert next(shape for shape in shapes if shape["properties"]["tool"] == {"const": "agent"})["properties"]["background"] == {"type": "boolean"}

    app.connectors = {"scripted": (connection := DelegatedConnection(calls({**hold, "background": True}), {"kind": "text", "text": "Carry on."},
                                                                      {"kind": "text", "text": "Next answered."}))}
    started = app.start_turn({**setup, "uid": "ROOT", "text": "Start it."})
    outcome = app.turn_snapshot(started["turn"], wait=5)
    line = "- agent LEAF-001: started in the background (session LEAF-001/1)"
    assert (outcome["applied"], outcome["reply"]) == ([line], "Carry on.") and connection.prompts[1][0] == synthetic.RESULTS_PREAMBLE + line
    assert app.chats["LEAF-001/1"].running and not app.chats["LEAF-001/1"].turn.stopped and not app.chats["ROOT"].running
    assert app.chats_snapshot()["chats"]["ROOT/1"]["agents"] == [{"uid": "LEAF-001", "session": "LEAF-001/1", "turn": "LEAF-001/1:1"}]

    connection.release.set()
    assert _awaited(lambda: app.chats["ROOT"].reports)
    kept = app.chats_snapshot()["chats"]["ROOT/1"]
    assert "agents" not in kept and kept["log"][-1] == {"role": "ai", "agent_report": "LEAF-001", "session": "LEAF-001/1", "text": "Held."}  # the report linking the session, no transcript
    report = "Report of the background subagent @LEAF-001 (session LEAF-001/1):\nHeld.\n\n"
    assert app.chats["ROOT"].reports == [report]

    app.save_chats()
    again = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    assert again.chats["ROOT"].reports == [report]  # an unreported report survives a restart

    assert app.turn_snapshot(app.start_turn({**setup, "uid": "ROOT", "text": "Next."})["turn"], wait=5)["reply"] == "Next answered."
    assert connection.prompts[2] == (report + "Next.", "session-2") and app.chats["ROOT"].reports == []
    assert [m["text"] for m in app.chats["ROOT"].log if m["role"] == "user"] == ["Start it.", "Next."]  # the log keeps what the user typed


STUB_AWAITED = """
import json, sys, time
open("started", "w").write("the first answer, given before the subagent reported")
time.sleep(0.3)
print(json.dumps({"type": "result", "result": "the agent reported", "structured_output": {"kind": "text", "text": "the agent reported"}, "session_id": "session-9", "is_error": False}))
"""


@pytest.mark.syngate("CLAUDE_CODE-070")
def test_a_turn_lasts_until_the_process_exits_and_its_answer_is_the_last_one(tmp_path):
    stub = tmp_path / "awaited_stub.py"
    stub.write_text(STUB_AWAITED)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path)
    started = time.monotonic()
    answer, session = connector.dispatch("", "Launch an agent.")
    assert time.monotonic() - started >= 0.3 and (tmp_path / "started").exists()
    assert (answer, session) == ({"kind": "text", "text": "the agent reported"}, "session-9") and connector.live == {}


# Stub `claude` that honours the interrupt control request the way the CLI does: it records the request, answers it, closes the turn
# with an error result and exits once its stdin is closed. The deaf one ignores its stdin and sleeps with a child of its own.
STUB_COOPERATIVE = """
import json, os, sys
here = os.path.dirname(os.path.abspath(sys.argv[0]))
for line in sys.stdin:
    event = json.loads(line)
    if event["type"] == "control_request" and event["request"]["subtype"] == "interrupt":
        open(os.path.join(here, "interrupted"), "w").write(event["request_id"])
        print(json.dumps({"type": "control_response", "response": {"subtype": "success", "request_id": event["request_id"]}}), flush=True)
        print(json.dumps({"type": "result", "subtype": "error_during_execution", "is_error": True, "result": None, "session_id": "session-cut"}), flush=True)
sys.exit(1)
"""
STUB_DEAF = """
import os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(sys.argv[0]))
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
open(os.path.join(here, "child"), "w").write(str(child.pid))
time.sleep(30)
"""


def _stopped_dispatch(connector, **kwargs):
    """The failure of a dispatch of `connector` run on its own thread and interrupted once its process is live."""
    failures = []

    def turn():
        try:
            connector.dispatch("", "Never answers.", **kwargs)
        except synthetic.connection_error as err:
            failures.append(str(err))

    thread = threading.Thread(target=turn)
    thread.start()
    assert _awaited(lambda: thread.ident in connector.live)
    connector.interrupt(thread.ident)
    thread.join(5)
    assert not thread.is_alive() and connector.live == {}
    return failures


@pytest.mark.syngate("CLAUDE_CODE-080", "interrupt")
def test_an_interrupted_turn_asks_its_process_to_interrupt_kills_a_deaf_one_with_its_group_and_fails_as_a_connection_error(tmp_path):
    cooperative = tmp_path / "cooperative_stub.py"
    cooperative.write_text(STUB_COOPERATIVE)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(cooperative)), cwd=tmp_path)
    assert _stopped_dispatch(connector) == ["claude exited with 1"]
    assert (tmp_path / "interrupted").read_text().startswith("stop-")

    deaf = tmp_path / "deaf_stub.py"
    deaf.write_text(STUB_DEAF)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(deaf)), cwd=tmp_path)
    connector.grace = 0.3
    started = time.monotonic()
    assert _stopped_dispatch(connector) == ["claude exited with -9"] and time.monotonic() - started >= 0.3
    child = int((tmp_path / "child").read_text())

    def gone():
        try:
            os.kill(child, 0)
            return False
        except ProcessLookupError:
            return True
    assert _awaited(gone)

    connector = synthetic.claude_code_connector(cli=(sys.executable, str(tmp_path / "no_such_stub.py")), cwd=tmp_path)
    with pytest.raises(synthetic.connection_error, match="turn stopped"):
        connector.dispatch("", "Stopped before I start.", stopped=lambda: True)


# Stub `claude` streaming the events of `events.json` next to it, one NDJSON line each: "await" holds the stream until a `go` file
# appears there, {"write"|"remove": path} changes a project file, then the result event closes the turn; its argv lands in `argv.json`.
STUB_STREAM = """
import json, os, sys, time
here = os.path.dirname(os.path.abspath(sys.argv[0]))
json.dump(sys.argv[1:], open(os.path.join(here, "argv.json"), "w"))
event = None
for event in json.load(open(os.path.join(here, "events.json"))):
    if event == "await":
        deadline = time.time() + 10
        while not os.path.exists(os.path.join(here, "go")) and time.time() < deadline:
            time.sleep(0.02)
        if not os.path.exists(os.path.join(here, "go")):
            sys.exit(3)
    elif "write" in event:
        os.makedirs(os.path.dirname(event["write"]) or ".", exist_ok=True)
        open(event["write"], "wb").write(event["text"].encode("latin-1"))
    elif "remove" in event:
        os.remove(event["remove"])
    else:
        print(json.dumps(event), flush=True)
if not isinstance(event, dict) or event.get("type") != "result":
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "Done.",
                      "structured_output": {"kind": "text"}, "session_id": "session-s"}), flush=True)
"""


def _streaming(tmp_path, events, **kwargs):
    """A connector whose `claude` streams `events` in the project folder `tmp_path/project`."""
    (tmp_path / "events.json").write_text(json.dumps(events))
    (tmp_path / "claude_stub.py").write_text(STUB_STREAM)
    (tmp_path / "project").mkdir(exist_ok=True)
    return synthetic.claude_code_connector(cli=(sys.executable, str(tmp_path / "claude_stub.py")), cwd=tmp_path / "project",
                                           transcripts_dir=tmp_path / "transcripts", **kwargs)


def _said(*content, parent=None, role="assistant"):
    return {"type": role, "message": {"role": role, "content": list(content)}, "parent_tool_use_id": parent}


def _use(ident, name, **given):
    return {"type": "tool_use", "id": ident, "name": name, "input": given}


def _result(ident, content, parent=None):
    return _said({"type": "tool_result", "tool_use_id": ident, "content": content}, parent=parent, role="user")


def _without_at(steps):
    return [{**{key: value for key, value in step.items() if key not in ("at", "seconds")},
             **({"steps": _without_at(step["steps"])} if "steps" in step else {})} for step in steps]


def _announced(connector, text, go=None, **kwargs):
    """(answer, the top-level steps in order, a copy of every announcement) of one dispatch, every announcement touching `go`."""
    announced, steps = [], []

    def on_step(step):
        if go:
            go.touch()
        announced.append(json.loads(json.dumps(step)))
        if not any(step is known for known in steps):
            steps.append(step)
    answer, _ = connector.dispatch("", text, on_step=on_step, **kwargs)
    return answer, steps, announced


@pytest.mark.parametrize("source,window,expected", [
    ("stream", 200_000, {"context_tokens": 63, "context_window": 200_000}),
    ("transcript", 200_000, {"context_tokens": 63, "context_window": 200_000}),
    ("stream", True, {}),
    ("stream", None, {}),
    ("absent", 200_000, {}),
])
def test_claude_context_usage_measures_the_latest_main_request(tmp_path, source, window, expected):
    model = "claude-sonnet-5"

    def assistant(ident, usage=None, **extra):
        message = {"id": ident, "model": model, "content": []}
        if usage is not None:
            message["usage"] = usage
        return {"type": "assistant", "message": message, **extra}

    latest = {"input_tokens": 3, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 40, "output_tokens": 10}
    older = assistant("older", {"input_tokens": 90}, uuid="older")
    child = assistant("child", {"input_tokens": 900}, uuid="child", parent_tool_use_id="agent", isSidechain=True)
    models = {"claude-haiku-4-5": {"contextWindow": 30_000}}
    if window is not None:
        models[model] = {"contextWindow": window}
    closing = {"type": "result", "session_id": "session-s", "result": "Done.", "duration_ms": 1500, "total_cost_usd": 0.03,
               "usage": {"input_tokens": 100, "cache_creation_input_tokens": 200, "cache_read_input_tokens": 300, "output_tokens": 50},
               "modelUsage": models}
    events = [older, assistant("latest", latest if source == "stream" else None),
              assistant("latest"), child, closing]
    connector = _streaming(tmp_path, events)
    if source == "transcript":
        path = connector.transcript_path("session-s")
        path.parent.mkdir()
        path.write_text("\n".join(map(json.dumps, [older, assistant("latest", latest, uuid="latest"), child])))

    _, steps, _ = _announced(connector, "Go.", model="sonnet")
    assert len(steps) == 1
    step = steps[0]
    assert step.pop("at") >= 0
    assert step == {"kind": "usage", "seconds": 1.5, "cost_usd": 0.03, "input_tokens": 600,
                    "cached_tokens": 300, "output_tokens": 50, **expected}


@pytest.mark.syngate("CLAUDE_CODE-090")
def test_a_turn_streams_its_messages_tool_calls_results_and_subagents_as_steps_when_they_happen(tmp_path):
    events = [_said({"type": "thinking", "thinking": "Let me look."}), "await",
              _said(_use("t1", "Read", file_path="README.md")), _result("t1", "readme text"),
              _said(_use("a1", "Agent", description="Check", prompt="@LEAF-001 check it\nthoroughly")),
              _said(_use("t2", "Grep", pattern="x"), parent="a1"), _result("t2", [{"type": "text", "text": "found"}], parent="a1"),
              _said({"type": "text", "text": "Found it."}, parent="a1"), _said({"type": "text", "text": "leaf checked"}, parent="a1"),
              _result("a1", [{"type": "text", "text": "leaf checked"}]),
              _said({"type": "text", "text": "Running it."}, _use("w1", "Workflow", script="run()")),
              _said(_use("t3", "Bash", command="ls"), parent="w1"), _result("t3", "inside", parent="w1"),
              _result("w1", "workflow done"),
              _said({"type": "text", "text": "Done."}), _said(_use("s1", "StructuredOutput", kind="text")), "not json"]
    answer, steps, announced = _announced(_streaming(tmp_path, events), "Go.", go=tmp_path / "go")
    assert answer == {"kind": "text", "text": "Done."}
    assert announced[0] == {"kind": "reasoning", "text": "Let me look.", "at": announced[0]["at"]}
    assert _without_at(steps) == [
        {"kind": "reasoning", "text": "Let me look."},
        {"kind": "tool", "name": "Read", "input": {"file_path": "README.md"}, "result": "readme text"},
        {"kind": "agent", "uid": "LEAF-001", "prompt": "@LEAF-001 check it\nthoroughly", "report": "leaf checked",
         "steps": [{"kind": "tool", "name": "Grep", "input": {"pattern": "x"}, "result": "found"}, {"kind": "message", "text": "Found it."}]},
        {"kind": "message", "text": "Running it."},
        {"kind": "workflow", "input": {"script": "run()"}, "result": "workflow done"}]
    assert all(isinstance(step["seconds"], float) and step["seconds"] >= 0 for step in (steps[1], steps[2]["steps"][0]))
    ats = [step["at"] for step in steps]
    assert ats == sorted(ats) and all(isinstance(at, float) for at in ats)
    launches = [step for step in announced if step["kind"] == "agent"]
    assert (launches[0]["prompt"], launches[0]["report"], launches[0]["steps"]) == ("@LEAF-001 check it\nthoroughly", None, [])
    assert launches[-1]["report"] == "leaf checked" and [step["kind"] for step in launches[-1]["steps"]] == ["tool", "message"]
    assert "leaf checked" in [step["text"] for launch in launches for step in launch["steps"] if step["kind"] == "message"]
    assert [step["result"] for step in announced if step["kind"] == "tool" and step["name"] == "Read"] == [None, "readme text"]
    _, steps, _ = _announced(_streaming(tmp_path, [_said(_use("a2", "Task", prompt="No anchor here\n@LATE-001 below"))]), "Go.")
    assert _without_at(steps) == [{"kind": "agent", "uid": None, "prompt": "No anchor here\n@LATE-001 below", "report": None, "steps": []}]



@pytest.mark.syngate("CLAUDE_CODE-ANSWER-TEXT")
def test_the_text_written_ahead_of_a_text_answer_or_of_the_streams_end_is_the_reply_and_the_text_ahead_of_a_call_is_a_message(tmp_path):
    said = lambda text: _said({"type": "text", "text": text})
    answer = lambda **given: _said(_use("s1", "StructuredOutput", **given))
    note, reply, thought = said("Reading the guide."), said("All done."), _said({"type": "thinking", "thinking": "Now the tool."})
    read, read_back = _said(_use("t1", "Read", file_path="README.md")), _result("t1", "readme text")
    closing = {"type": "result", "subtype": "success", "is_error": False, "result": "The last words of the CLI."}
    message, reasoning = {"kind": "message", "text": "Reading the guide."}, {"kind": "reasoning", "text": "Now the tool."}
    tool = {"kind": "tool", "name": "Read", "input": {"file_path": "README.md"}, "result": "readme text"}
    query = [{"tool": "query", "uid": "ROOT"}]

    def fed(*events):
        """(the steps of a turn fed the events, the number of announcements heard after each of them, the text it wrote as its answer's)."""
        heard, counts = [], []
        turn = synthetic.turn_steps(heard.append)
        for event in events:
            turn.feed(json.dumps(event))
            counts.append(len(heard))
        return _without_at(turn.steps), counts, turn.text

    assert fed(reply, answer(kind="text"), closing) == ([], [0, 0, 0], "All done.")  # the text ahead of a text answer is the reply, no step
    assert fed(_said({"type": "text", "text": "All done."}, _use("s1", "StructuredOutput", kind="text")), closing) == ([], [0, 0], "All done.")
    assert fed(reply, closing) == ([], [0, 0], "All done.")  # no answer tool called: the text ahead of the stream's end
    assert fed(said("First."), said("Second."), answer(kind="text"), closing)[2] == "First.\n\nSecond."
    assert fed(reply, answer(kind="text", text="In the tool."), closing)[2] == "All done."  # never a field of the answer tool
    assert fed(answer(kind="text", text="In the tool."), closing)[2] == ""  # nothing written ahead of a text answer: it carries no text
    assert fed(reply, answer(kind="text"), said("Bye."), closing) == ([], [0, 0, 0, 0], "All done.")  # nor is what was written past the answer
    # a text is held back until what follows tells which it is: a message once a call follows
    assert fed(note, read, read_back, reply, answer(kind="text"), closing) == ([message, tool], [0, 2, 3, 3, 3, 3], "All done.")
    assert fed(note, read, read_back, answer(kind="text"), closing)[2] == ""  # what a call made a message is no reply
    assert fed(note, answer(kind="calls", calls=query), closing) == ([message], [0, 1, 1], "")
    assert fed(reply, thought, answer(kind="text"), closing) == ([reasoning], [0, 0, 1, 1], "All done.")  # the reasoning behind a reply stays a step
    assert fed(note, thought, read) == ([message, reasoning, {**tool, "result": None}], [0, 0, 3], None)  # and keeps its place behind a message
    dispatched = lambda *events: _announced(_streaming(tmp_path, list(events)), "Go.")
    answered, steps, _ = dispatched(note, read, read_back, reply, answer(kind="text"))
    assert answered == {"kind": "text", "text": "All done."} and _without_at(steps) == [message, tool]  # the text put back into the answer
    assert dispatched(reply, answer(kind="text", text="In the tool."))[0] == {"kind": "text", "text": "All done."}
    assert dispatched(note, read, read_back, answer(kind="text"))[0] == {"kind": "text", "text": ""}  # the harness refuses it as empty
    assert dispatched(reply)[0] == {"kind": "text", "text": "All done."}


@pytest.mark.syngate("CLAUDE_CODE-ANSWER-REASONING")
def test_the_reasoning_since_the_last_call_is_the_reply_of_a_text_answer_with_nothing_written_ahead_of_it(tmp_path):
    thought = lambda words: _said({"type": "thinking", "thinking": words})
    answer = lambda **given: _said(_use("s1", "StructuredOutput", **given))
    read, read_back = _said(_use("t1", "Read", file_path="README.md")), _result("t1", "readme text")
    closing = {"type": "result", "subtype": "success", "is_error": False, "result": "The last words of the CLI."}

    def text_of(*events):
        """The text a turn fed the events took as its answer's."""
        turn = synthetic.turn_steps()
        for event in events:
            turn.feed(json.dumps(event))
        return turn.text

    assert text_of(thought("The reply, thought."), answer(kind="text"), closing) == "The reply, thought."
    assert text_of(thought("First."), thought("Second."), answer(kind="text"), closing) == "First.\n\nSecond."
    assert text_of(thought("Look."), read, read_back, thought("Done."), answer(kind="text"), closing) == "Done."  # since the last call only
    assert text_of(thought("Look."), read, read_back, answer(kind="text"), closing) == ""  # reasoning ahead of a call is no reply
    # a text written ahead of the empty answer call is the reply as before
    assert text_of(thought("Thinking."), _said({"type": "text", "text": "All done."}), answer(kind="text"), closing) == "All done."
    assert text_of(_said({"type": "text", "text": "All done."}), answer(kind="text"), closing) == "All done."
    dispatched = lambda *events: _announced(_streaming(tmp_path, list(events)), "Go.")
    answered, steps, _ = dispatched(thought("The reply, thought."), answer(kind="text"))
    assert answered == {"kind": "text", "text": "The reply, thought."} and {"kind": "reasoning", "text": "The reply, thought."} in _without_at(steps)


@pytest.mark.syngate("CLAUDE_CODE-ANSWER-ASKED")
def test_the_text_written_before_the_cli_asked_for_the_answer_tool_stays_the_answers_and_a_text_written_again_is_not_dropped(tmp_path):
    text = lambda words: {"type": "text", "text": words}
    nudge = _said(text("[structured-output-enforce] call the StructuredOutput tool"), role="user")
    first, again, thought = _said(text("All done.")), _said(text("All done, again.")), _said({"type": "thinking", "thinking": "Now the tool."})
    answer = lambda **given: _said(_use("s1", "StructuredOutput", **given))
    closing = {"type": "result", "subtype": "success", "is_error": False, "result": "The last words of the CLI."}

    def fed(*events):
        """(the steps of a turn fed the events, the text it wrote as its answer's)."""
        turn = synthetic.turn_steps()
        for event in events:
            turn.feed(json.dumps(event))
        return _without_at(turn.steps), turn.text

    # the tool alone answers the CLI's request: the text written before it is the reply, generated once
    assert fed(first, nudge, answer(kind="text"), closing) == ([], "All done.")
    assert fed(first, nudge, thought, answer(kind="text"), closing) == ([{"kind": "reasoning", "text": "Now the tool."}], "All done.")
    assert fed(first, nudge, answer(kind="calls", calls=[{"tool": "query", "uid": "ROOT"}])) == ([{"kind": "message", "text": "All done."}], "")
    # a text written again is the instructions' fault and stays in sight: the connector drops none
    assert fed(first, nudge, again, answer(kind="text"), closing) == ([], "All done.\n\nAll done, again.")
    answered, steps, _ = _announced(_streaming(tmp_path, [first, nudge, answer(kind="text")]), "Go.")
    assert answered == {"kind": "text", "text": "All done."} and steps == []


@pytest.mark.syngate("CLAUDE_CODE-100")
def test_reasoning_is_requested_through_the_effort_of_a_model_that_has_one_and_recorded_only_when_it_comes(tmp_path):
    connector = _streaming(tmp_path, [_said({"type": "thinking", "thinking": "Pondering."}), _said({"type": "thinking", "thinking": "", "signature": "x"})])
    _, steps, _ = _announced(connector, "Go.", model="opus", effort="high")
    assert _without_at(steps) == [{"kind": "reasoning", "text": "Pondering."}]
    argv = lambda: json.loads((tmp_path / "argv.json").read_text())
    assert argv()[argv().index("--effort") + 1] == "high" and "--verbose" in argv()
    connector.model_efforts = {**connector.model_efforts, "haiku": ()}
    connector.dispatch("", "Go.", model="haiku", effort="high")
    assert "--effort" not in argv() and argv()[argv().index("--model") + 1] == "haiku"
    connector.dispatch("", "Go.", effort="low")
    assert argv()[argv().index("--effort") + 1] == "low"
    events = [_said({"type": "text", "text": "No thinking."}, _use("t1", "Read", file_path="README.md"))]
    _, steps, _ = _announced(_streaming(tmp_path, events), "Go.", model="sonnet", effort="max")
    assert [step["kind"] for step in steps] == ["message", "tool"] and argv()[argv().index("--effort") + 1] == "max"


def _jsonl(path, *entries):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((entry if isinstance(entry, str) else json.dumps(entry)) + "\n" for entry in entries))


@pytest.mark.syngate("CLAUDE_CODE-110")
def test_the_subagents_own_turns_are_read_from_the_session_transcript_once_the_turn_ends(tmp_path, monkeypatch):
    events = [_said(_use("a1", "Agent", prompt="@LEAF-002 Dig\ndeep")), _said({"type": "thinking", "thinking": "Digging."}, parent="a1"),
              _result("a1", "dug"), _said(_use("a2", "Task", prompt="Read the guide")), _result("a2", "read"),
              _said(_use("a3", "Agent", prompt="Untold")), _result("a3", "nothing kept")]
    connector = _streaming(tmp_path, events)
    stamp = "2026-10-10T10:00:00.000Z"
    sidechain = lambda agent, entry: {**entry, "isSidechain": True, "agentId": agent, "parentUuid": None, "timestamp": stamp}
    session = tmp_path / "transcripts" / "session-s"
    _jsonl(session / "subagents" / "agent-x1.jsonl",
           sidechain("x1", {"type": "user", "message": {"role": "user", "content": "@LEAF-002 Dig\ndeep"}}),
           sidechain("x1", {"type": "attachment", "attachment": {}}), "not json",
           sidechain("x1", _said({"type": "thinking", "thinking": "Digging."})), sidechain("x1", _said(_use("g1", "Grep", pattern="dig"))),
           sidechain("x1", _result("g1", "hit")), sidechain("x1", _said({"type": "text", "text": "dug"})))
    (session / "subagents" / "agent-x1.meta.json").write_text(json.dumps({"agentType": "general-purpose", "toolUseId": "a1"}))
    _jsonl(session.with_suffix(".jsonl"), {"type": "user", "message": {"role": "user", "content": "Go."}},
           sidechain("y2", {"type": "user", "message": {"role": "user", "content": "Read the guide"}}),
           sidechain("y2", _said(_use("r1", "Read", file_path="docs/GUIDE.md"))), sidechain("y2", _result("r1", "guide text")),
           sidechain("z9", {"type": "user", "message": {"role": "user", "content": "Somebody else's prompt"}}),
           sidechain("z9", _said(_use("r9", "Read", file_path="elsewhere"))))
    _, steps, announced = _announced(connector, "Go.")
    assert _without_at(steps) == [
        {"kind": "agent", "uid": "LEAF-002", "prompt": "@LEAF-002 Dig\ndeep", "report": "dug", "steps": [
            {"kind": "reasoning", "text": "Digging."}, {"kind": "tool", "name": "Grep", "input": {"pattern": "dig"}, "result": "hit"}]},
        {"kind": "agent", "uid": None, "prompt": "Read the guide", "report": "read", "steps": [
            {"kind": "tool", "name": "Read", "input": {"file_path": "docs/GUIDE.md"}, "result": "guide text"}]},
        {"kind": "agent", "uid": None, "prompt": "Untold", "report": "nothing kept", "steps": []}]
    assert all(isinstance(step["at"], float) for agent in steps for step in agent["steps"])
    assert _without_at(list({step["prompt"]: step for step in announced}.values())) == _without_at(steps)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    assert synthetic.claude_transcripts_dir("/home/me/my_project.d") == synthetic.Path.home() / ".claude" / "projects" / "-home-me-my-project-d"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    assert synthetic.claude_transcripts_dir("/srv/app") == tmp_path / "config" / "projects" / "-srv-app"
    assert synthetic.claude_code_connector(cwd=tmp_path).transcripts_dir is None


@pytest.mark.syngate("SYNTHETIC-SEED-DESIGN")
def test_the_design_files_the_statements_link_follow_them_each_once_under_a_design_line(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    (tmp_path / "docs").mkdir()
    (tmp_path / "DESIGN.md").write_text("# Design\nWhole.\n")
    (tmp_path / "docs" / "PART.md").write_text("Part.")
    make_item(syngate_dir, "ROOT", "Root\n\n[DESIGN.md](DESIGN.md), [web](https://example.com/X.md)\n", parents=())
    make_item(syngate_dir, "SIDE-A", "Side A\n\n[part](docs/PART.md#usage) and [again](DESIGN.md), [gone](docs/GONE.md)\n", parents=("ROOT",))
    make_item(syngate_dir, "LEAF-001", "It shall leaf, see [part](docs/PART.md).\n", parents=("SIDE-A",), tests=None)
    items, errors = syngatelib.load_tree(syngate_dir)
    assert not errors
    statements = synthetic.seed_context(items, "ROOT", root=tmp_path).split("\n# Design ")[0]
    design = "\n# Design DESIGN.md\n````\n# Design\nWhole.\n````\n"
    part = "\n# Design docs/PART.md\n````\nPart.\n````\n"
    assert synthetic.seed_context(items, "ROOT", root=tmp_path) == statements + design  # no descendant-only link
    assert synthetic.seed_context(items, "LEAF-001", root=tmp_path).split("\n# Design ", 1)[1] == (design + part).removeprefix("\n# Design ")
    items["SIDE-A"].sources.append("docs/PART.md")
    seed = synthetic.seed_context(items, "LEAF-001", root=tmp_path)
    assert seed.endswith(design + "\n# Source docs/PART.md\n````\nPart.\n````\n") and "# Design docs/PART.md" not in seed  # a key source is not repeated as a design file


class Briefed(ScriptedConnection):
    """Answers a delegating parent from its script and a delegated child at once, keeping every text a child was started with."""

    def __init__(self, *answers):
        super().__init__(*answers)
        self.briefs = []

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        if text.startswith(synthetic.DELEGATION_TEXT.split("{")[0]) or text == "Use the tag v2.":
            self.briefs.append(text)
            return {"kind": "text", "text": "Leaf delivered."}, "session-child"
        return super().dispatch(context, text, model, effort, modes, session, on_step)


@pytest.mark.syngate("SYNTHETIC-TOOL-AGENT-STATEMENT")
def test_an_agent_call_without_a_prompt_starts_the_items_session_on_its_statement_and_a_prompt_past_the_bound_is_refused(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    make_item(syngate_dir, "LEAF-001", "Tagged release\nThe release shall carry a tag.\n", parents=("ROOT",), tests=None)
    app = assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir)
    calls = lambda *batch: {"kind": "calls", "calls": list(batch)}
    setup = {"uid": "ROOT", "connector": "scripted", "model": "model-a", "effort": "low", "modes": ["tree"]}
    bare, short = {"tool": "agent", "uid": "LEAF-001"}, {"tool": "agent", "uid": "LEAF-001", "prompt": "Use the tag v2."}
    long = {"tool": "agent", "uid": "LEAF-001", "prompt": "Tag the release. " * 20}
    assert synthetic.parse_reply(calls(bare)) == ("calls", [bare])  # the prompt is optional
    app.connectors = {"scripted": (connection := Briefed(calls(bare), {"kind": "text", "text": "Handed on."}))}
    outcome = app.chat({**setup, "text": "Release it."})
    assert connection.briefs == [synthetic.DELEGATION_TEXT.format(uid="LEAF-001")] and "@LEAF-001" in connection.briefs[0]
    assert (outcome["applied"], outcome["reply"]) == (["- agent LEAF-001 (session LEAF-001/1): Leaf delivered."], "Handed on.")
    assert app.chat_snapshot("LEAF-001/1")["log"][0]["text"] == connection.briefs[0]
    app.connectors = {"scripted": (connection := Briefed(calls(short), {"kind": "text", "text": "Handed on."}))}
    app.chat({**setup, "text": "Release it."})
    assert connection.briefs == ["Use the tag v2."]  # a short prompt goes as it is
    app.connectors = {"scripted": (connection := Briefed(calls(long), {"kind": "text", "text": "Kept."}))}
    outcome = app.chat({**setup, "text": "Release it."})
    assert connection.briefs == [] and outcome["applied"][0].startswith("- agent LEAF-001 refused: ") and outcome["reply"] == "Kept."
    assert f"at most {assassin_ui.DELEGATION_PROMPT_LIMIT} characters" in outcome["applied"][0] and "statement" in outcome["applied"][0]
    assert connection.prompts[-1][0].startswith(synthetic.RESULTS_PREAMBLE + "- agent LEAF-001 refused: ")  # the refusal comes back to the model


@pytest.mark.syngate("SYNTHETIC-SKILL-REPLY")
def test_the_reply_format_skill_is_a_default_skill_asking_long_or_secondary_lists_to_go_collapsed():
    skill = synthetic.SKILLS["reply"]
    assert skill.default and skill.delivery is None and skill.text.startswith("# Reply format\n") and skill.text in synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    assert "answer" not in synthetic.SKILLS and skill.text in synthetic.native_prompt(synthetic.read_library())
    for phrase in ("Do not repeat that log", "never list the calls, tools or commands you ran", "never write the same line twice",
                   "the same file edited several times", "Lead with what the user needs", "more than about five entries", "the tests run",
                   "<details>\n<summary>14 tests passed</summary>\n\n- test_one", "</details>", "<details open>", "never collapse the whole answer"):
        assert phrase in skill.text


@pytest.mark.syngate("SYNTHETIC-SKILL-ASSESS")
def test_the_assessment_skill_is_a_default_skill_weighing_the_task_against_the_model_along_its_family_and_across_families_and_recommending_through_the_setup_call():
    skill = synthetic.SKILLS["assess"]
    assert skill.default and skill.text.startswith("# Model assessment\n") and skill.text in synthetic.PROMPTS[synthetic.DEFAULT_PROMPT]
    assert skill.text in synthetic.native_prompt(synthetic.read_library())  # a native connection carries the default skills too
    for phrase in ("against the model your chat runs on", "first when the session opens", "lighter or heavier", '`{"tool": "models"}`',
                   '`{"tool": "setup", "connection"', "Along the family", "Across families", "tiers of different families are not compared",
                   "sole call of its answer", "at most once", "costs nothing but that answer", "costs the session its cache"):
        assert phrase in skill.text


@pytest.mark.syngate("SYNTHETIC-SKILL-ASSESS-CONTRADICTION")
def test_the_assessment_skill_tells_a_turn_to_give_a_contradiction_notice_before_it_changes_anything():
    skill = synthetic.SKILLS["assess"]
    assert skill.default and "## Contradiction notice\n" in skill.text
    notice = skill.text.split("## Contradiction notice\n", 1)[1]
    for phrase in ("Before you change anything", "give a contradiction notice", "contradicts a statement of your context", "a design file",
                   "before the first call that changes the tree or the project", "Where the message contradicts none, give none"):
        assert phrase in notice
