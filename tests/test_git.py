# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Git integration: the AI's git tool and its guards, the review refused over uncommitted content and committed itself, and the
commit made with the AI from the status popup."""

import json
import shutil
import subprocess
import sys
import threading

import pytest

import assassin_ui
import syngate
import syngatelib
import synthetic
from ai_scratcher import gitlib
from test_assassin_ui import Page, call, chrome, console, hang_up, watching  # noqa: F401 -- the page fixtures
from test_assassin_ui_api import SETUP, Scripted, calls, refused, turn
from conftest import ranked


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, syngate_tree):
    """A project in a git work tree, its tree -- review on, tests off -- committed as `Add the tree`."""
    if shutil.which("git") is None:
        pytest.skip("no git")
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n[GUIDE.md](GUIDE.md)\n", parents=(), features=("review",))
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",))
    (tmp_path / "GUIDE.md").write_text("# Guide\n")
    (tmp_path / ".gitignore").write_text("assassin_chats.json*\nsyngate_coverage.jsonl\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "tester@example.com"), ("config", "user.name", "Tester"),
                 ("config", "commit.gpgsign", "false"), ("add", "-A"), ("commit", "-q", "-m", "Add the tree")):
        git(tmp_path, *args)
    return tmp_path, syngate_dir, make_item


@pytest.fixture
def repo_server(repo):
    root, syngate_dir, _ = repo
    app = assassin_ui.AssassinApp(root=root, syngate_dir=syngate_dir)
    httpd = assassin_ui.make_server(app, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    stop = watching(app)
    yield f"http://127.0.0.1:{httpd.server_address[1]}", app
    stop.set()
    httpd.shutdown()
    thread.join()
    hang_up(app, httpd)


def run_review(base, app, uid):
    """The console output of a review run of `uid`, awaited to its end."""
    _, job = call(base, app, "/api/run", {"action": "review", "uids": [uid]})
    return "\n".join(console((base, app), job["job"])[0])


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT", "run")
def test_a_git_call_runs_in_the_project_root_without_a_shell_and_its_outcome_comes_back_as_the_next_prompt(repo_server):
    base, app = repo_server
    (app.root / "notes.md").write_text("# Notes\n")
    commit = {"tool": "git", "command": "commit -m 'Add the notes; $(touch pwned)'"}
    app.connectors = {"echo": (scripted := Scripted(calls({"tool": "git", "command": "status --short"}), calls({"tool": "git", "command": "add notes.md"}, commit),
                                                    {"kind": "text", "text": "Committed."}))}
    outcome = turn(base, app, "ROOT", "Commit the notes.", modes=[])  # no switch gates git: its records run with every permission off
    assert scripted.heard[1]["text"] == synthetic.RESULTS_PREAMBLE + "- git status --short:\nexit 0\n?? notes.md"  # the read came back, out of the reply
    assert "\n".join(outcome["applied"]).startswith("- git add notes.md:\nexit 0\n- git commit -m 'Add the notes; $(touch pwned)':\nexit 0\n[main ")
    assert outcome["reply"] == "Committed." and scripted.heard[2]["text"].startswith(synthetic.RESULTS_PREAMBLE + "- git add notes.md:\nexit 0")
    assert git(app.root, "log", "-1", "--format=%s") == "Add the notes; $(touch pwned)\n" and not (app.root / "pwned").exists()  # no shell saw the line


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT", "example")
def test_git_prompt_commit_example_records_its_multiword_subject(repo):
    root, _, _ = repo
    example = {"tool": "git", "command": "commit -m 'Update the guide'"}
    assert f"`{json.dumps(example)}`" in synthetic.LIBRARY["git"].text
    (root / "GUIDE.md").write_text("# Updated guide\n")
    git(root, "add", "GUIDE.md")
    words, records = gitlib.guard(example["command"])
    assert records and gitlib.run(root, words).startswith("exit 0\n")
    assert git(root, "log", "-1", "--format=%s") == "Update the guide\n"


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT", "offer")
def test_the_git_tool_is_offered_only_while_git_finds_a_work_tree_around_the_project_root(repo):
    root, syngate_dir, _ = repo
    assert "git" in synthetic.LIBRARY and "git" in synthetic.offered_library(root) and synthetic.LIBRARY["git"].requires  # the hook of its requirement
    offered = assassin_ui.AssassinApp(root=root, syngate_dir=syngate_dir)
    offered.connectors = {"echo": Scripted()}
    assert offered.git and "git" in offered.library and offered.build_model()["git"] is True
    assert [mode["id"] for mode in offered.build_model()["connectors"]["echo"]["modes"]] == ["tree", "patch", "edit"]  # always offered, no switch of its own
    shutil.rmtree(root / ".git")
    assert "git" in synthetic.LIBRARY and "git" not in synthetic.offered_library(root)
    bare = assassin_ui.AssassinApp(root=root, syngate_dir=syngate_dir)
    tools = [shape["properties"]["tool"]["const"] for shape in synthetic.answer_schema(bare.library)["properties"]["calls"]["items"]["anyOf"]]
    assert not bare.git and "git" not in bare.library and "git" not in tools and "query" in tools
    bare.connectors = {"echo": Scripted(calls({"tool": "git", "command": "status"}), {"kind": "text", "text": "No git here."})}
    assert bare.build_model()["git"] is False
    outcome = bare.chat({**SETUP, "uid": "ROOT", "text": "Status?", "modes": ["tree"]})
    assert (outcome["applied"], outcome["reply"]) == ([f"- git status refused: {assassin_ui.GIT_ABSENT}"], "No git here.")


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT-GUARD", "command")
def test_the_guard_runs_the_listed_reads_and_records_and_refuses_any_other_command_and_any_option_ahead_of_it():
    assert gitlib.guard("log --oneline -5") == (["log", "--oneline", "-5"], False)
    assert gitlib.guard("commit -m 'Two words'") == (["commit", "-m", "Two words"], True)
    assert all(gitlib.guard(name) == ([name], False) for name in gitlib.READS)
    assert all(gitlib.guard(f"{name} --continue" if name in ("merge", "cherry-pick", "revert") else f"{name} --staged x" if name == "restore" else name)[1]
               for name in gitlib.RECORDS)
    for line in ("reset --hard HEAD~1", "checkout -- notes.md", "clean -fd", "rebase -i main", "stash drop", "gc --prune=now", "reflog expire --all",
                 "update-ref -d refs/heads/main", "filter-branch", "config alias.st status", "push --force", "pull", "fetch", "remote add x y", "st",
                 "-c core.pager=evil log", "-C .. status", "--git-dir=/tmp/x status", "", "commit -m 'unclosed"):
        with pytest.raises(gitlib.refused):
            gitlib.guard(line)


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT-GUARD", "option")
def test_the_guard_refuses_every_option_that_discards_rewrites_or_deletes_in_any_abbreviation_or_bundle():
    for line in ("commit --amend", "commit --amen --no-edit", "commit -an -m x", "commit --no-verify -m x", 'commit -m"no"', "add -f secret.key",
                 "add --force .", "mv -f a b", "rm --force a", "rm -rf docs", "branch -D topic", "branch --delete topic", "branch --del topic",
                 "branch -m old new", "branch -M old new", "branch -f main HEAD~1", "tag -d v1", "tag --force v1", "switch -C main",
                 "switch --discard-changes main", "switch --orphan fresh", "merge --abort", "cherry-pick --abort", "revert --abort", "restore notes.md",
                 "restore --staged --worktree notes.md", "restore -SW notes.md", "log --output=../stolen", "diff --no-index /etc/passwd notes.md", "grep -O vi TODO"):
        with pytest.raises(gitlib.refused):
            gitlib.guard(line)
    for line in ("commit -a -m 'Fix -n handling'", "commit --no-edit", "branch topic", "branch -c topic copy", "tag -a v1 -m 'Version one'", "switch -c topic",
                 "merge --no-ff topic", "cherry-pick --continue", "restore --staged notes.md", "rm --cached notes.md", "log -n 3 --oneline", "diff --stat",
                 "grep -n TODO", "add -A", "commit -m x -- --amend"):
        gitlib.guard(line)


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT-TREE")
def test_mv_and_rm_take_no_path_under_the_tree_nor_holding_it_and_no_glob_or_pathspec_magic():
    for line in ("rm syngate/LEAF-001.yml", "rm --cached syngate/ROOT.yml", "rm -r syngate", "rm -r .", "rm -r ./", "mv notes.md syngate/notes.md",
                 "mv syngate/LEAF-001.yml old.yml", "rm 'docs/*.md'", "rm ':(glob)**/ROOT.yml'", "rm :/notes.md", "rm docs/../syngate/ROOT.yml",
                 "rm ../other/file", "rm /etc/hosts", "rm -- syngate/ROOT.yml", "rm --pathspec-from-file=list.txt"):
        with pytest.raises(gitlib.refused):
            gitlib.guard(line)
    for line in ("rm docs/old.md", "mv notes.md docs/notes.md", "add syngate/LEAF-001.yml", "restore --staged syngate/ROOT.yml", "log -- syngate", "rm -r docs"):
        gitlib.guard(line)


@pytest.mark.syngate("SYNGATE-API-REVIEW-COMMITTED")
def test_review_refuses_an_item_whose_footprint_holds_uncommitted_changes_naming_the_files(repo, monkeypatch, capsys):
    root, syngate_dir, make_item = repo
    bound = (syngatelib.ROOT, syngatelib.SYNGATE_DIR)

    def review(uid):
        monkeypatch.setattr(sys, "argv", ["syngate", "--root", str(root), "review", uid])
        return syngate.main()

    try:
        (root / "GUIDE.md").write_text("# Guide\n\nReworded.\n")  # linked by ROOT, so in the seed context of LEAF-001
        (root / "scratch.txt").write_text("unrelated\n")
        assert review("LEAF-001") == 1 and "LEAF-001: uncommitted changes in its review footprint, commit them first: GUIDE.md" in capsys.readouterr().err
        git(root, "commit", "-qam", "Reword the guide")
        make_item(syngate_dir, "LEAF-002", "It shall follow.\n", parents=("ROOT",))  # untracked: below ROOT, beside LEAF-001
        assert review("LEAF-001") == 0 and syngatelib.load_tree(syngate_dir)[0]["LEAF-001"].reviewed  # scratch.txt is in no footprint
        capsys.readouterr()
        assert review("ROOT") == 1
        assert "ROOT: uncommitted changes in its review footprint, commit them first: syngate/LEAF-001.yml, syngate/LEAF-002.yml" in capsys.readouterr().err
    finally:
        syngatelib.ROOT, syngatelib.SYNGATE_DIR = bound
    items = syngatelib.load_tree(syngate_dir)[0]
    located = {("LEAF-001", None): [syngatelib.Location("tests/test_leaf.py", 1, "tests/test_leaf.py::test_leaf", "")]}
    items["LEAF-001"].tests = {None: None}
    assert syngatelib.review_footprint(items, "ROOT", located, root) == {"syngate/ROOT.yml", "syngate/LEAF-001.yml", "syngate/LEAF-002.yml", "GUIDE.md", "tests/test_leaf.py"}
    assert syngatelib.review_footprint(items, "LEAF-002", located, root) == {"syngate/ROOT.yml", "syngate/LEAF-002.yml", "GUIDE.md"}


@pytest.mark.syngate("ASSASSIN-UI-REVIEW-COMMIT", "single")
def test_a_review_run_commits_the_stamped_item_files_alone_after_the_one_commit_since_the_last_review(repo_server):
    base, app = repo_server
    (app.root / "notes.md").write_text("# Notes\n")
    git(app.root, "add", "notes.md")  # staged, in no footprint: it stays staged and out of the review commit
    events = run_review(base, app, "ROOT")
    assert "review commit: [main " in events and "Review: Add the tree" in events
    assert git(app.root, "log", "--format=%s").splitlines() == ["Review: Add the tree", "Add the tree"]
    assert sorted(git(app.root, "show", "--name-only", "--format=", "HEAD").split()) == ["syngate/LEAF-001.yml", "syngate/ROOT.yml"]
    assert git(app.root, "status", "--porcelain").splitlines() == ["A  notes.md"]


@pytest.mark.syngate("ASSASSIN-UI-REVIEW-COMMIT", "several")
def test_after_several_commits_the_ai_formulates_the_review_message_in_the_reviewed_items_chat(repo_server):
    base, app = repo_server
    (app.root / "GUIDE.md").write_text("# Guide\n\nReworded.\n")
    git(app.root, "commit", "-qam", "Reword the guide")
    app.connectors = {"echo": (scripted := Scripted({"kind": "text", "text": "Review: the tree and its guide"}))}
    call(base, app, "/api/chat/ROOT", SETUP)
    events = run_review(base, app, "ROOT")
    assert "Review: the tree and its guide" in events
    assert git(app.root, "log", "--format=%s").splitlines() == ["Review: the tree and its guide", "Reword the guide", "Add the tree"]
    asked = scripted.heard[0]["text"]
    assert "ROOT" in asked and "LEAF-001" in asked and asked.endswith("- Reword the guide\n- Add the tree")
    assert [(m["role"], m.get("agent")) for m in call(base, app, "/api/chats")[1]["chats"]["ROOT/1"]["log"]] == [("user", "review"), ("ai", None)]

    leaf = app.root / "syngate" / "LEAF-001.yml"
    leaf.write_text(leaf.read_text().replace("It shall leaf.", "It shall leaf again."))
    git(app.root, "commit", "-qam", "Reword the leaf")
    (app.root / "GUIDE.md").write_text("# Guide\n\nAgain.\n")
    git(app.root, "commit", "-qam", "Reword the guide again")
    app.connectors = {"echo": Scripted(synthetic.connection_error("claude exited with 1"))}
    events = run_review(base, app, "LEAF-001")  # a chat without a setup of its own runs the first connector's default one
    assert "review commit: no message came from the chat of LEAF-001, the stamps of syngate/LEAF-001.yml are left uncommitted" in events
    assert git(app.root, "status", "--porcelain").splitlines() == [" M syngate/LEAF-001.yml"]


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-COMMIT")
def test_the_popup_offers_the_commit_with_ai_and_holds_the_review_while_its_footprint_is_uncommitted(repo_server, chrome):
    base, app = repo_server
    (app.root / "GUIDE.md").write_text("# Guide\n\nDraft.\n")
    status, body = refused(base, app, "/api/run", {"action": "review", "uids": ["LEAF-001"]})
    assert (status, body["error"], body["files"]) == (409, "commit first: GUIDE.md", ["GUIDE.md"])
    from test_agents import Routed
    app.connectors = {"echo": (scripted := Routed({"kind": "text", "text": "Committed."}))}
    (app.root / ".git" / "info" / "exclude").write_text(f"{app.settings_file.name}\n")  # the server's own settings are no change of the project
    ranked(app, {"default": {"connection": "echo", "model": "model-a"}})  # the route of the commit agent
    page = Page(chrome, f"{base}/?token={app.token}")
    page.wait("document.querySelector('#tree [data-path]')")
    popup = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"] legend .status').click()"
    actions = ("[...document.querySelectorAll('#tests-pop [data-run=\"review\"], #tests-pop [data-commit], #tests-pop .commit-first')]"
               ".map((el) => [el.textContent, el.disabled === true, el.title])")
    page.eval(f"select('LEAF-001', 'ROOT/LEAF-001'); {popup}")
    held = "commit first: the review waits on uncommitted changes of its files"  # git reaches the page as flags, never as the files
    assert page.eval(actions) == [["👀 Mark reviewed", True, held],
                                  ["⎇ Commit with AI", False, "the project holds uncommitted changes — the commit agent commits them in a session of its own, opened in a chat tab"], ["commit first", False, held]]
    page.eval("document.querySelector('#tests-pop [data-commit]').click()")
    tab = "document.querySelector('#main-panel .chat-pane:not([hidden])')"
    page.wait(f"{tab}?.querySelector('.chat-msg.ai')")  # the commit agent's session, in a chat tab of its own, opened at once and selected
    assert page.eval(f"[state.tab, {tab}.dataset.session, {tab}.querySelector('.chat-msg.ai .msg-part').textContent.trim()]") == ["commit/1", "commit/1", "Committed."]
    ran = [entry for entry in scripted.heard if entry["agent"] == "commit"]
    instruction = "Commit the uncommitted changes of the project."
    assert app.chats["commit/1"].log[0]["text"] == instruction
    assert ran[0]["text"].partition("\n\n")[0] == instruction  # the connector can also receive agent startup data
    assert [(m["role"], m.get("session")) for m in app.chats["LEAF-001"].log] == [("link", "commit/1")]  # the item's session keeps the link line alone
    page.eval("document.getElementById('tab-doc').click()")
    link = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"] .chat-msg.link a.session-link')"
    assert page.eval(f"[{link}.dataset.session, {link}.textContent]") == ["commit/1", "→ commit/1"]
    page.eval(f"{link}.click()")
    assert page.eval("state.tab") == "commit/1"  # the link line selects the tab
    git(app.root, "commit", "-qam", "Draft the guide")
    page.wait("state.model.uncommitted === false")  # the page follows the repository
    page.eval(popup)
    assert page.eval(actions) == [["👀 Mark reviewed", False, ""]]


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT-SHELL")
def test_a_git_command_the_tool_does_not_run_but_erasing_nothing_is_refused_with_the_pointer_to_the_shell(repo_server):
    base, app = repo_server
    submodule = {"tool": "git", "command": "submodule add git@example.com:o/r.git r"}
    app.connectors = {"echo": (scripted := Scripted(calls(submodule), {"kind": "text", "text": "Stopped."},
                                                    calls({"tool": "git", "command": "reset --hard HEAD"}), {"kind": "text", "text": "Stopped."}))}
    outcome = turn(base, app, "ROOT", "Add the submodule.", modes=[])
    assert outcome["applied"][0].startswith("- git submodule add git@example.com:o/r.git r refused: 'submodule' is not a command of the git tool")
    assert assassin_ui.GIT_SHELL_HINT in outcome["applied"][0] and "shell tool" in assassin_ui.GIT_SHELL_HINT and "Raw command" in assassin_ui.GIT_SHELL_HINT
    assert assassin_ui.GIT_SHELL_HINT in scripted.heard[1]["text"]  # the pointer reaches the model with the refusal
    outcome = turn(base, app, "ROOT", "Reset it.", modes=[])
    assert "refused" in outcome["applied"][0] and assassin_ui.GIT_SHELL_HINT not in outcome["applied"][0]  # never for a command that erases
    assert "submodule" in synthetic.LIBRARY["git"].text and "shell" in synthetic.LIBRARY["git"].text


@pytest.mark.syngate("SYNTHETIC-TOOL-GIT-PATH")
def test_a_git_call_with_a_path_runs_in_the_submodule_it_names_and_refuses_any_path_that_is_no_work_tree_root_of_the_project(repo_server, tmp_path_factory):
    base, app = repo_server
    origin = tmp_path_factory.mktemp("origin")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "tester@example.com"), ("config", "user.name", "Tester"),
                 ("config", "commit.gpgsign", "false")):
        git(origin, *args)
    (origin / "f.txt").write_text("one\n")
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "One")
    git(app.root, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(origin), "libs/foo")
    git(app.root, "commit", "-q", "-m", "Add the submodule")
    sub = app.root / "libs" / "foo"
    for args in (("config", "user.email", "tester@example.com"), ("config", "user.name", "Tester"), ("config", "commit.gpgsign", "false")):
        git(sub, *args)
    (sub / "f.txt").write_text("two\n")
    where = {"tool": "git", "path": "libs/foo"}
    app.connectors = {"echo": (scripted := Scripted(calls({"tool": "git", "command": "status --short"}, {**where, "command": "status --short"}),
                                                    calls({**where, "command": "add f.txt"}, {**where, "command": "commit -m 'Change inside'"}),
                                                    {"kind": "text", "text": "Done."}))}
    outcome = turn(base, app, "ROOT", "Change the submodule.", modes=[])
    assert scripted.heard[1]["text"] == synthetic.RESULTS_PREAMBLE + "- git status --short:\nexit 0\n m libs/foo\n- git -C libs/foo status --short:\nexit 0\n M f.txt"
    assert "\n".join(outcome["applied"]).startswith("- git -C libs/foo add f.txt:\nexit 0\n- git -C libs/foo commit -m 'Change inside':\nexit 0\n[main ")
    assert git(sub, "log", "-1", "--format=%s") == "Change inside\n" and git(app.root, "log", "-1", "--format=%s") == "Add the submodule\n"  # the root's history stayed
    assert git(app.root, "status", "--short") == " M libs/foo\n"  # its pointer is a change of the project, left to be committed there
    assert gitlib.workdir(app.root, ".") == app.root.resolve() and gitlib.workdir(app.root, "libs/foo") == sub.resolve()
    (app.root / "docs").mkdir()
    (app.root / "linked").symlink_to(origin)
    for path in ("/etc", "..", "libs/../..", str(origin), "linked", "libs/foo/../../..", ".git", ".git/modules", "libs/foo/.git", "syngate", "syngate/sub", "docs", "libs", "missing", "libs/foo/f.txt", ""):
        with pytest.raises(gitlib.refused):
            gitlib.workdir(app.root, path)
    app.connectors = {"echo": (Scripted(calls({**where, "command": "reset --hard"}), {"kind": "text", "text": "Stopped."},
                                        calls({"tool": "git", "path": "docs", "command": "status"}), {"kind": "text", "text": "Stopped."}))}
    assert "- git -C libs/foo reset --hard refused: 'reset' is not a command of the git tool" in turn(base, app, "ROOT", "Reset it.", modes=[])["applied"][0]  # the guard judges the command as ever
    assert "- git -C docs " in turn(base, app, "ROOT", "Look in docs.", modes=[])["applied"][0] and "`path`" in synthetic.LIBRARY["git"].text
