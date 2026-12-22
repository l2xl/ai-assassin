# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Syngate web API: the tree snapshot with git as flags alone, an item's linked or listed file read and saved under it, the `tree` and
`document` events of a subscription, and the `edit`, `create`, `move`, `delete`, `rename` and `run` commands on the syngate socket
[SYNGATE-WEB-API-TREE] [SYNGATE-WEB-API-FILE] [SYNGATE-WEB-API-SUBSCRIBE] [SYNGATE-WEB-API-EDIT] [SYNGATE-WEB-API-CREATE]
[SYNGATE-WEB-API-MOVE] [SYNGATE-WEB-API-DELETE] [SYNGATE-WEB-API-RENAME] [SYNGATE-WEB-API-SAVE] [SYNGATE-WEB-API-RUN]
[SYNGATE-WEB-API-CONTENT]."""

import hashlib
import json
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.request

import pytest

import syngate_web_api
import syngatelib
import synthetic
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests
from wsclient import Socket


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True).stdout


def committed(root):
    """Make the project at `root` a git work tree with everything in it committed."""
    if shutil.which("git") is None:
        pytest.skip("no git")
    (root / ".gitignore").write_text("assassin_chats.json*\nsyngate_coverage.jsonl\n.ai-assassin*\n")
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "tester@example.com"), ("config", "user.name", "Tester"),
                 ("config", "commit.gpgsign", "false"), ("add", "-A"), ("commit", "-q", "-m", "Add the tree")):
        git(root, *args)


def refused(base, app, path):
    """The HTTP status a GET of `path` is refused with."""
    with pytest.raises(urllib.error.HTTPError) as denied:
        call(base, app, path)
    denied.value.close()
    return denied.value.code


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def socket(server):
    sock = Socket(server, "syngate")
    assert sock.hello()["ok"]
    return sock


@pytest.fixture
def watched(server, monkeypatch):
    """The server with the syngate watch running at a short interval."""
    monkeypatch.setattr(syngate_web_api, "WATCH_INTERVAL", 0.05)
    stop = threading.Event()
    threading.Thread(target=server[1].syngate.watch, args=(stop,), daemon=True).start()
    yield server
    stop.set()


def awaited(sock, kind, until=lambda event: True, timeout=5):
    """The first event of `kind` that `until` accepts, the others heard before it skipped."""
    deadline = time.monotonic() + timeout
    while True:
        event = sock.next_event(timeout=max(0.01, deadline - time.monotonic()))
        if event["event"] == kind and until(event):
            return event


@pytest.mark.syngate("SYNGATE-WEB-API-TREE")
def test_the_tree_snapshot_is_the_model_at_the_syngate_version_with_git_as_flags_alone(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n\n[guide](GUIDE.md)\n", parents=("ROOT",), tests=None)
    make_item(syngate_dir, "LEAF-002", "It shall stand apart.\n", parents=("ROOT",), tests=None)
    (app.root / "GUIDE.md").write_text("# Guide\n")
    committed(app.root)
    app.detect_git()
    _, clean = call(base, app, "/api/syngate/tree")
    assert clean["version"] == app.hub.version("syngate")
    assert clean["uncommitted"] is False and {uid: entry["uncommitted"] for uid, entry in clean["items"].items()} == {
        "ROOT": False, "LEAF-001": False, "LEAF-002": False}
    (app.root / "GUIDE.md").write_text("# Guide\n\nEdited.\n")
    _, dirty = call(base, app, "/api/syngate/tree")
    model = app.build_model()
    assert model["uncommitted"] == ["GUIDE.md"]  # the model the server builds names the files, for its own use alone
    assert dirty["uncommitted"] is True  # a flag, never a file list
    assert {uid: entry["uncommitted"] for uid, entry in dirty["items"].items()} == {"ROOT": True, "LEAF-001": True, "LEAF-002": False}
    assert "GUIDE.md" not in json.dumps({**dirty, "items": {uid: {**entry, "description": "", "description_raw": ""} for uid, entry in dirty["items"].items()}})
    assert {uid: {**entry, "uncommitted": None} for uid, entry in dirty["items"].items()} == {
        uid: {**entry, "uncommitted": None} for uid, entry in model["items"].items()}  # otherwise the model as the server builds it
    assert dirty["roots"] == model["roots"] and dirty["counts"] == model["counts"]


@pytest.mark.syngate("SYNGATE-WEB-API-FILE")
def test_a_file_is_served_under_an_item_that_links_it_in_its_statement_or_lists_it_in_its_sources_and_refused_otherwise(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\nSee [the guide](docs/GUIDE.md#usage), [notes](/NOTES.md), [gone](docs/GONE.md) and "
              "[the site](https://example.com/x.md).\n", parents=())
    syngatelib.edit_item(syngatelib.load_tree(syngate_dir)[0], "LEAF-001", {"sources": ["src/leaf.py"]})
    (app.root / "docs").mkdir()
    (app.root / "docs" / "GUIDE.md").write_text("# Guide\n")
    (app.root / "NOTES.md").write_text("# Notes\n")
    (app.root / "src").mkdir()
    (app.root / "src" / "leaf.py").write_text("print('leaf')\n")
    (app.root / "tool.py").write_text("print('tool')\n")
    _, guide = call(base, app, "/api/syngate/file?uid=ROOT&path=docs/GUIDE.md")
    assert guide == {"uid": "ROOT", "path": "docs/GUIDE.md", "text": "# Guide\n", "sha": sha("# Guide\n"), "writable": True,
                     "version": app.hub.version("syngate")}
    assert call(base, app, "/api/syngate/file?uid=ROOT&path=NOTES.md")[1]["text"] == "# Notes\n"  # a root-relative link
    _, source = call(base, app, "/api/syngate/file?uid=LEAF-001&path=src/leaf.py")
    assert source["text"] == "print('leaf')\n" and source["writable"] is False  # a listed source
    assert refused(base, app, "/api/syngate/file?uid=LEAF-001&path=docs/GUIDE.md") == 403  # linked, but by another item
    assert refused(base, app, "/api/syngate/file?uid=ROOT&path=tool.py") == 403  # in the project, linked by none
    assert refused(base, app, "/api/syngate/file?uid=ROOT&path=x.md") == 403  # a link with a scheme names no project file
    assert refused(base, app, "/api/syngate/file?uid=ROOT&path=docs/GONE.md") == 404  # linked, missing
    assert refused(base, app, "/api/syngate/file?uid=NOPE&path=docs/GUIDE.md") == 404
    assert refused(base, app, "/api/syngate/file?path=docs/GUIDE.md") == 400


@pytest.mark.syngate("SYNGATE-WEB-API-CONTENT")
def test_the_content_of_an_item_is_the_query_view_of_it_and_its_descendants_with_their_level_down_to_the_depth_given(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BRANCH", "Branch\n", parents=("ROOT",))
    make_item(syngate_dir, "LEAF-002", "It shall lead.\n", parents=("BRANCH",), order=10)
    make_item(syngate_dir, "LEAF-003", "It shall end.\n", parents=("LEAF-002",), tests=None)
    make_item(syngate_dir, "LEAF-004", "It shall follow.\n", parents=("BRANCH",), order=20, tests=None)
    items = syngatelib.load_tree(syngate_dir)[0]
    view = lambda uid, level: {**synthetic.item_view(items, uid), "level": level}
    _, whole = call(base, app, "/api/syngate/content?uid=BRANCH")
    assert whole == {"uid": "BRANCH", "depth": None, "version": app.hub.version("syngate"),
                     "items": [view("BRANCH", 0), view("LEAF-002", 1), view("LEAF-003", 2), view("LEAF-004", 1)]}
    _, shallow = call(base, app, "/api/syngate/content?uid=BRANCH&depth=1")
    assert shallow["depth"] == 1 and shallow["items"] == [view("BRANCH", 0), view("LEAF-002", 1), view("LEAF-004", 1)]
    assert [entry["uid"] for entry in call(base, app, "/api/syngate/content?uid=BRANCH&depth=0")[1]["items"]] == ["BRANCH"]
    assert refused(base, app, "/api/syngate/content?uid=NOPE") == 404
    assert refused(base, app, "/api/syngate/content?uid=BRANCH&depth=-1") == 400
    assert refused(base, app, "/api/syngate/content?uid=BRANCH&depth=two") == 400
    assert refused(base, app, "/api/syngate/content?depth=1") == 400


@pytest.mark.syngate("SYNGATE-WEB-API-SUBSCRIBE")
def test_a_subscription_hears_the_tree_after_any_change_and_a_subscribed_document_when_it_changes(watched, syngate_tree):
    base, app = watched
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n[guide](GUIDE.md)\n", parents=())
    (app.root / "GUIDE.md").write_text("# Guide\n")
    committed(app.root)
    app.detect_git()
    _, held = call(base, app, "/api/syngate/tree")
    _, guide = call(base, app, "/api/syngate/file?uid=ROOT&path=GUIDE.md")
    sock = socket(watched)
    assert sock.command("subscribe", since=held["version"])["ok"]
    assert sock.command("subscribe", since=guide["version"], uid="ROOT", path="GUIDE.md")["ok"]

    assert sock.command("edit", uid="LEAF-001", description="It shall leaf by the page.")["ok"]  # the page's edit
    tree = awaited(sock, "tree", lambda event: event["items"]["LEAF-001"]["description_raw"] == "It shall leaf by the page.\n")
    assert tree["version"] > held["version"] and tree["uncommitted"] is True
    path = syngate_dir / "LEAF-001.yml"
    path.write_text(path.read_text().replace("by the page", "by an agent on disk"))  # a file changed on disk
    awaited(sock, "tree", lambda event: event["items"]["LEAF-001"]["description_raw"] == "It shall leaf by an agent on disk.\n")
    (app.root / "syngate_coverage.jsonl").write_text(json.dumps({"tags": ["LEAF-001"], "passed": True, "name": "t"}) + "\n")  # a run's records
    awaited(sock, "tree", lambda event: event["items"]["LEAF-001"]["bindings"][0]["records"] == 1)
    git(app.root, "commit", "-qam", "Leaf by an agent")  # a commit
    awaited(sock, "tree", lambda event: event["uncommitted"] is False)

    (app.root / "GUIDE.md").write_text("# Guide\n\nEdited on disk.\n")
    document = awaited(sock, "document")
    assert {name: document[name] for name in ("uid", "path", "text", "sha")} == {
        "uid": "ROOT", "path": "GUIDE.md", "text": "# Guide\n\nEdited on disk.\n", "sha": sha("# Guide\n\nEdited on disk.\n")}

    late = socket(watched)  # a change between the snapshot read and the subscription is not lost
    _, held = call(base, app, "/api/syngate/tree")
    path.write_text(path.read_text().replace("by an agent on disk", "meanwhile"))
    time.sleep(0.3)
    assert late.command("subscribe", since=held["version"])["ok"]
    awaited(late, "tree", lambda event: event["items"]["LEAF-001"]["description_raw"] == "It shall leaf meanwhile.\n")


@pytest.mark.syngate("SYNGATE-WEB-API-EDIT")
def test_edit_changes_the_fields_given_with_their_base_and_is_refused_with_the_stored_values_when_one_changed_meanwhile(server, syngate_tree):
    syngate_dir, _ = syngate_tree
    sock = socket(server)
    edited = sock.command("edit", uid="LEAF-001", sources=["src/leaf.py"], base={"sources": []})
    assert edited["ok"] and edited["result"]["stored"]["sources"] == ["src/leaf.py"]
    assert syngatelib.parse_item((syngate_dir / "LEAF-001.yml").read_text())["sources"] == ["src/leaf.py"]
    path = syngate_dir / "LEAF-001.yml"
    path.write_text(path.read_text().replace("It shall leaf.", "It shall leaf, said the agent."))
    clash = sock.command("edit", uid="LEAF-001", description="It shall leaf, said the user.", base={"description": "It shall leaf.\n"})
    assert clash["ok"] is False and clash["status"] == 409 and clash["current"] == {"description": "It shall leaf, said the agent.\n"}
    assert syngatelib.parse_item(path.read_text())["description"] == "It shall leaf, said the agent.\n"
    assert sock.command("edit", uid="NOPE", description="x")["status"] == 404


@pytest.mark.syngate("SYNGATE-WEB-API-CREATE")
def test_create_adds_an_item_file_under_the_given_parent(server, syngate_tree):
    syngate_dir, _ = syngate_tree
    sock = socket(server)
    created = sock.command("create", uid="LEAF-002", parents=["ROOT"], description="It shall be new.", dir="syngate/sub")
    assert created["ok"] and created["result"]["path"] == "syngate/sub/LEAF-002.yml"
    item = syngatelib.parse_item((syngate_dir / "sub" / "LEAF-002.yml").read_text())
    assert item["parents"] == ["ROOT"] and item["description"] == "It shall be new.\n"
    assert sock.command("create", uid="LEAF-002", parents=["ROOT"])["status"] == 400  # taken
    assert sock.command("create", uid="LEAF-003", parents=["NOPE"])["status"] == 400


def test_create_accepts_test_binding_names(server, syngate_tree):
    syngate_dir, _ = syngate_tree
    sock = socket(server)
    stored = lambda uid: syngatelib.parse_item((syngate_dir / f"{uid}.yml").read_text())
    assert sock.command("create", uid="NAMED", parents=["ROOT"], tests=["api", "page"])["ok"]
    assert stored("NAMED")["test"] == {"api": None, "page": None}
    assert sock.command("create", uid="UNBOUND", parents=["ROOT"], tests=[])["ok"]
    assert "test" not in stored("UNBOUND")
    assert sock.command("create", uid="DEFAULT", parents=["ROOT"])["ok"]
    assert stored("DEFAULT")["test"] is None
    assert sock.command("create", uid="INVALID", parents=["ROOT"], tests=["api", "api"])["status"] == 400


@pytest.mark.syngate("SYNGATE-WEB-API-MOVE")
def test_move_repoints_adds_or_drops_a_parent_link_and_places_the_item_among_its_siblings(server, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BRANCH-A", "Groups.\n", parents=("ROOT",), order=10)
    make_item(syngate_dir, "BRANCH-B", "Groups too.\n", parents=("ROOT",), order=20)
    make_item(syngate_dir, "LEAF-002", "It shall sort.\n", parents=("BRANCH-A",), order=10, tests=None)
    sock = socket(server)
    parents = lambda: syngatelib.load_tree(syngate_dir)[0]["LEAF-001"].parents
    assert sock.command("move", uid="LEAF-001", **{"from": "ROOT"}, to="BRANCH-A", before="LEAF-002")["ok"]  # re-pointed, placed first
    items = syngatelib.load_tree(syngate_dir)[0]
    assert parents() == ["BRANCH-A"] and syngatelib.sorted_children(items, syngatelib.children_map(items), "BRANCH-A") == ["LEAF-001", "LEAF-002"]
    assert sock.command("move", uid="LEAF-001", **{"from": "BRANCH-A"}, to="BRANCH-B", link=True)["ok"]  # one more parent
    assert parents() == ["BRANCH-A", "BRANCH-B"]
    assert sock.command("move", uid="LEAF-001", **{"from": "BRANCH-A"}, to="BRANCH-B")["ok"]  # the link to BRANCH-A dropped
    assert parents() == ["BRANCH-B"]
    assert sock.command("move", uid="BRANCH-A", **{"from": "ROOT"}, to="LEAF-002")["status"] == 400  # under its own descendant


@pytest.mark.syngate("SYNGATE-WEB-API-DELETE")
def test_delete_removes_a_childless_item(server, syngate_tree):
    syngate_dir, _ = syngate_tree
    sock = socket(server)
    assert sock.command("delete", uid="ROOT")["status"] == 400  # it has children
    assert (syngate_dir / "ROOT.yml").exists()
    assert sock.command("delete", uid="LEAF-001")["ok"] and not (syngate_dir / "LEAF-001.yml").exists()
    assert sock.command("delete", uid="LEAF-001")["status"] == 404


@pytest.mark.syngate("SYNGATE-WEB-API-RENAME")
def test_rename_gives_an_item_a_new_uid_its_children_following_it(server, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BRANCH-A", "Groups.\n", parents=("ROOT",))
    make_item(syngate_dir, "LEAF-002", "It shall follow.\n", parents=("BRANCH-A",), tests=None)
    sock = socket(server)
    renamed = sock.command("rename", uid="BRANCH-A", new_uid="BRANCH-B")
    assert renamed["ok"] and renamed["result"]["written"] == ["BRANCH-B", "LEAF-002"]
    assert not (syngate_dir / "BRANCH-A.yml").exists() and (syngate_dir / "BRANCH-B.yml").exists()
    assert syngatelib.parse_item((syngate_dir / "LEAF-002.yml").read_text())["parents"] == ["BRANCH-B"]
    assert sock.command("rename", uid="BRANCH-B", new_uid="LEAF-001")["status"] == 400  # taken
    assert sock.command("rename", uid="NOPE", new_uid="OTHER")["status"] == 404


@pytest.mark.syngate("SYNGATE-WEB-API-SAVE")
def test_save_writes_a_linked_or_listed_file_given_its_sha_or_an_upload_and_refuses_any_other_path(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n[guide](GUIDE.md), [notes](notes.txt)\n", parents=())
    guide, other = app.root / "GUIDE.md", app.root / "OTHER.md"
    guide.write_text("# Guide\n")
    other.write_text("# Other\n")
    (app.root / "notes.txt").write_text("plain\n")
    sock = socket(server)
    saved = sock.command("save", uid="ROOT", path="GUIDE.md", text="# Guide\n\nTyped.\n", base=sha("# Guide\n"))
    assert saved["ok"] and saved["result"]["sha"] == sha("# Guide\n\nTyped.\n") and guide.read_text() == "# Guide\n\nTyped.\n"
    guide.write_text("# Guide\n\nSaid the agent.\n")
    clash = sock.command("save", uid="ROOT", path="GUIDE.md", text="# Guide\n\nTyped more.\n", base=sha("# Guide\n\nTyped.\n"))
    assert clash["status"] == 409 and clash["current"] == {"file": "# Guide\n\nSaid the agent.\n", "sha": sha("# Guide\n\nSaid the agent.\n")}
    assert guide.read_text() == "# Guide\n\nSaid the agent.\n"

    request = urllib.request.Request(base + "/api/upload", data=b"# Guide\n\nUploaded.\n", method="POST", headers={"X-Assassin-Token": app.token})
    with urllib.request.urlopen(request) as response:
        handle = json.loads(response.read())["handle"]
    assert sock.command("save", uid="ROOT", path="GUIDE.md", handle=handle)["ok"] and guide.read_text() == "# Guide\n\nUploaded.\n"
    assert sock.command("save", uid="ROOT", path="GUIDE.md", handle=handle)["status"] == 404  # an upload is taken once

    assert sock.command("save", uid="ROOT", path="OTHER.md", text="# Taken\n", base=sha("# Other\n"))["status"] == 403  # linked by none
    assert sock.command("save", uid="LEAF-001", path="GUIDE.md", text="# Taken\n", base=sha("# Guide\n\nUploaded.\n"))["status"] == 403
    assert sock.command("save", uid="ROOT", path="notes.txt", text="edited\n", base=sha("plain\n"))["status"] == 403  # only markdown
    assert other.read_text() == "# Other\n" and guide.read_text() == "# Guide\n\nUploaded.\n" and (app.root / "notes.txt").read_text() == "plain\n"


@pytest.mark.syngate("SYNGATE-WEB-API-RUN")
def test_run_starts_the_run_of_the_given_items_and_answers_the_id_of_its_runtime_job(server, syngate_tree):
    base, app = server
    sock = socket(server)
    started = sock.command("run", action="test", uids=["LEAF-001"])
    assert started["ok"] and set(started["result"]) == {"job"}
    job = app.jobs.get(started["result"]["job"])
    assert job.argv[len(app.cli_prefix):len(app.cli_prefix) + 2] == ["test", "LEAF-001"]
    deadline = time.monotonic() + 5
    while job.returncode is None:
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert any("stub: test LEAF-001" in line for line in job.lines)
    assert sock.command("run", action="clear", uids=["LEAF-001"])["result"]["job"] == job.id + 1
    assert sock.command("run", action="deploy", uids=["LEAF-001"])["status"] == 400
    assert sock.command("run", action="test", uids=[])["status"] == 400
