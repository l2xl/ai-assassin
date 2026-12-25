# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin UI: loopback HTTP server over syngatelib and the Synthetic harness.

The app serves the tree model as JSON, writes per-field item edits and
drag-and-drop placements through the canonical writer, scaffolds and deletes
items, and drives review/clear through the CLI as a streamed subprocess -- all
gated by a per-session token and a loopback Host check."""

import base64
import hashlib
import http.client
import http.server
import io
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import wave
from urllib.parse import parse_qs, urlencode, urlsplit

import pytest

import assassin_ui
import syngatelib
import synthetic
from ui_browser import Page, chrome  # noqa: F401 -- fixture re-exported to the page suites
from wsclient import Socket

# Stub CLI: echoes its argv tail and exits with the code named by an rc=N
# argument (charset-valid as a UID pattern), standing in for `syngate.py review/clear` runs.
STUB = [sys.executable, "-c",
        "import sys; print('stub:', *sys.argv[1:]); rc = [a for a in sys.argv if a.startswith('rc-')]; sys.exit(int(rc[0][3:]) if rc else 0)"]


@pytest.fixture
def app(tmp_path, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n", parents=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), tests=None)
    return assassin_ui.AssassinApp(root=tmp_path, syngate_dir=syngate_dir, cli_prefix=STUB)


def watching(app):
    """Start the watches `serve` runs -- those publishing the changes of the engine, the page and the tree to the page's sockets -- -> the
    Event stopping them."""
    stop = threading.Event()
    for watch in (app.frontend.watch, app.syngate.watch):
        threading.Thread(target=watch, args=(stop,), daemon=True).start()
    return stop


@pytest.fixture
def server(app):
    httpd = assassin_ui.make_server(app, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    stop = watching(app)
    yield f"http://127.0.0.1:{httpd.server_address[1]}", app
    stop.set()
    httpd.shutdown()
    thread.join()
    hang_up(app, httpd)


def hang_up(app, httpd):
    """End the component sockets the test's page holds and close the listener, so a page left open in the shared Chrome holds no socket
    of a server gone: Chrome counts the WebSockets of every tab together."""
    with app.hub.lock:
        sockets = [sock for component in app.hub.components.values() for sock in component.sockets]
    for sock in sockets:
        sock.link.close(1001)
    httpd.server_close()


@pytest.fixture
def page(server, chrome):
    base, app = server
    opened = Page(chrome, f"{base}/?token={app.token}")
    opened.wait("document.querySelector('#tree [data-path]')")
    return opened


# The page's REST routes of before the backend API, by the AssassinApp operation each called: what `call` still maps a path of onto that
# operation in process. A session's address, and a turn by it.
ADDRESS = r"[A-Za-z0-9_\-]+/\d+"
TURN = rf"/api/turn/({ADDRESS}:\d+)"


def _number(value, name, cast=float):
    try:
        return cast(value)
    except (TypeError, ValueError):
        raise assassin_ui.ApiError(400, f"'{name}' must be a number") from None


def _job(app, job_id):
    job = app.jobs.get(job_id)
    if job is None:
        raise assassin_ui.ApiError(404, f"no such job {job_id}")
    return job


def _retired(app, path, payload):
    """The operation the retired route `path` -- a GET, or a POST of `payload` -- called, as a thunk giving its answer; None for any other
    path. The mapping of the path and its query args is the route's own, word for word."""
    route, query = urlsplit(path).path, parse_qs(urlsplit(path).query)
    arg = lambda name, default: (query.get(name) or [default])[0]
    if payload is None:
        if route == "/api/tree":
            return app.build_model
        if route == "/api/chats":
            since = query.get("since")
            return lambda: app.chats_snapshot(_number(since[0], "since", int) if since else None, min(_number(arg("wait", "0"), "wait"), 30))
        if (match := re.fullmatch(rf"/api/chat/({ADDRESS})", route)):
            return lambda: app.chat_snapshot(match.group(1))
        if (match := re.fullmatch(TURN, route)):
            return lambda: app.turn_snapshot(match.group(1), min(_number(arg("wait", "0"), "wait"), 30))
        if (match := re.fullmatch(r"/api/job/(\d+)", route)):
            return lambda: _job(app, int(match.group(1))).snapshot()
        return None
    if (match := re.fullmatch(r"/api/item/([A-Za-z0-9_\-]+)", route)):
        return lambda: app.save_item(match.group(1), payload)
    if (match := re.fullmatch(r"/api/move/([A-Za-z0-9_\-]+)", route)):
        return lambda: app.move_item(match.group(1), payload)
    if (match := re.fullmatch(r"/api/delete/([A-Za-z0-9_\-]+)", route)):
        return lambda: app.delete_item(match.group(1))
    simple = {"/api/new": app.create_item, "/api/run": app.start_run, "/api/chat": app.chat, "/api/turn": app.start_turn}
    if route in simple:
        return lambda: simple[route](payload)
    if (match := re.fullmatch(rf"/api/chat/({ADDRESS}|[A-Za-z0-9_\-]+)", route)):
        return lambda: app.update_chat(match.group(1), payload)
    if (match := re.fullmatch(TURN + "/stop", route)):
        return lambda: app.stop_turn(match.group(1), withdraw=not payload.get("send"))
    return None


def call(base, app, path, payload=None, token=True, raw=False):
    """(status, JSON answer) of `path` on the `server` fixture's (base, app) -- a GET, or a POST of `payload` --, a refusal raised as the
    urllib.error.HTTPError it was over HTTP. A route of the backend API (or any path no retired route names) goes over HTTP, `token` the
    session token sent (True: the app's, False: none) and `raw` the body undecoded. A retired REST route of the page -- `/api/tree`,
    `/api/chats`, `/api/chat/…`, `/api/turn…`, `/api/job/<id>`, `/api/run`, `/api/item/…`, `/api/new`, `/api/move/…`, `/api/delete/…` --
    is no longer served: the functionality tests driving the service layer through it have it mapped onto the AssassinApp operation the
    route called, in process, with the route's own refusals (an ApiError's status and fields, anything else a 500), so their routines
    read as they did; the transport, the token and the fences are the backend API's, tested where it is exposed."""
    if (operation := _retired(app, path, payload)) is not None:
        try:
            return 200, operation()
        except assassin_ui.ApiError as exc:
            status, body = exc.status, {"error": str(exc), **exc.extra}
        except Exception as exc:
            status, body = 500, {"error": f"{type(exc).__name__}: {exc}"}
        raise urllib.error.HTTPError(base + path, status, body["error"], {}, io.BytesIO(json.dumps(body).encode()))
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode() if payload is not None else None,
        method="POST" if payload is not None else "GET",
    )
    if token:
        request.add_header("X-Assassin-Token", app.token if token is True else token)
    with urllib.request.urlopen(request) as response:
        body = response.read()
        return response.status, body if raw else json.loads(body)


def live_chat(base, app, uid):
    """The live session of the item `uid` as the chats API tells it."""
    listed = call(base, app, "/api/chats")[1]
    return listed["chats"][listed["live"][uid]]


def filed_chats(base, app, uid):
    """The sessions of the item `uid` filed behind its live one, as the chats API lists them, in the order of their numbers."""
    listed = call(base, app, "/api/chats")[1]
    return sorted((chat for address, chat in listed["chats"].items() if chat["uid"] == uid and address != listed["live"].get(uid)), key=lambda chat: chat["number"])


def console(server, job):
    """(lines, return code) of the run `job` as the runtime socket streams it to the page: its snapshot, then its output until its end."""
    sock = Socket(server, "runtime")
    sock.hello()
    assert sock.command("subscribe", job=job)["ok"]
    event = sock.next_event(10)
    lines, returncode = list(event["lines"]), event["returncode"]
    while returncode is None:
        event = sock.next_event(10)
        if event["event"] == "output":
            lines[event["offset"] - len(event["lines"]):] = event["lines"]
        returncode = event.get("returncode")
    sock.close()
    return lines, returncode


@pytest.mark.syngate("ASSASSIN-UI-SERVER")
def test_requests_without_token_or_loopback_host_are_refused(server):
    base, app = server
    with pytest.raises(urllib.error.HTTPError) as missing:
        call(base, app, "/api/syngate/tree", token=False)
    assert missing.value.code == 401
    with pytest.raises(urllib.error.HTTPError) as forged:
        call(base, app, "/api/syngate/tree", token="forged")
    assert forged.value.code == 401
    port = int(base.rsplit(":", 1)[1])
    conn = http.client.HTTPConnection("127.0.0.1", port)  # DNS-rebinding defense: loopback Host names only
    conn.request("GET", "/api/syngate/tree", headers={"Host": "evil.example", "X-Assassin-Token": app.token})
    assert conn.getresponse().status == 403
    conn.close()
    assert call(base, app, "/api/syngate/tree")[0] == 200
    status, _ = call(base, app, f"/?token={app.token}", token=False, raw=True)
    assert status == 200  # the page's URL carries the token, equivalent to the header
    assert Socket(server, "syngate", host="evil.example").status == 403  # a component socket stands behind the same fences
    forged = Socket(server, "syngate")
    assert forged.hello("forged") is None and forged.close_code == 1008
    assert Socket(server, "syngate").hello()["ok"]


def _hold(port):
    """A listening socket on the loopback `port`, or None when another process already holds it."""
    held = socket.socket()
    try:
        held.bind(("127.0.0.1", port))
    except OSError:
        held.close()
        return None
    held.listen()
    return held


@pytest.mark.syngate("ASSASSIN-UI-PORT")
def test_the_port_is_derived_from_the_project_root_and_an_explicit_port_is_bound_exactly(app, tmp_path, monkeypatch):
    derived = assassin_ui.project_port(tmp_path)
    assert derived == assassin_ui.project_port(tmp_path / "." ) == assassin_ui.project_port(str(tmp_path))
    assert assassin_ui.DEFAULT_PORT < derived <= assassin_ui.DEFAULT_PORT + assassin_ui.PORT_SPAN
    assert {assassin_ui.project_port(tmp_path / f"p{n}") for n in range(20)} != {derived}  # a hash of the root, not one port for all
    ports = list(assassin_ui.project_ports(tmp_path))
    assert ports[0] == derived and sorted(ports) == list(range(assassin_ui.DEFAULT_PORT + 1, assassin_ui.DEFAULT_PORT + assassin_ui.PORT_SPAN + 1))

    holding = [_hold(derived)]
    following = next(port for port in ports[1:] if (probe := _hold(port)) and not probe.close())
    httpd = assassin_ui.make_server(app)  # the derived port held: the next free one of the range
    assert httpd.server_address[1] == following
    httpd.server_close()

    monkeypatch.setattr(assassin_ui, "PORT_SPAN", 3)
    holding += [_hold(port) for port in assassin_ui.project_ports(tmp_path)]
    httpd = assassin_ui.make_server(app)  # the whole range held: an ephemeral port
    assert httpd.server_address[1] not in set(assassin_ui.project_ports(tmp_path))
    httpd.server_close()

    taken = next(held for held in holding if held)
    with pytest.raises(OSError):
        assassin_ui.make_server(app, port=taken.getsockname()[1])  # an explicit port is that port or nothing
    for held in holding:
        if held:
            held.close()
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    port = free.getsockname()[1]
    free.close()
    httpd = assassin_ui.make_server(app, port=port)
    assert httpd.server_address[1] == port
    httpd.server_close()

    seen = {}
    monkeypatch.setattr(assassin_ui, "serve", lambda **kwargs: seen.update(kwargs) or 0)
    monkeypatch.setattr(sys, "argv", ["assassin", "--no-browser"])
    assassin_ui.main()
    assert seen["port"] is None  # without --port the root decides
    monkeypatch.setattr(sys, "argv", ["assassin", "--port", "9123"])
    assassin_ui.main()
    assert seen["port"] == 9123


@pytest.mark.syngate("ASSASSIN-UI-SERVER-REUSE")
def test_a_second_assassin_on_a_served_root_opens_the_running_server_and_a_dead_record_is_replaced(app, tmp_path, monkeypatch):
    record, opened, made = tmp_path / assassin_ui.SERVER_FILE, [], []
    monkeypatch.setattr(assassin_ui.webbrowser, "open", opened.append)
    make_server = assassin_ui.make_server
    monkeypatch.setattr(assassin_ui, "make_server", lambda app, port=None, fd=None: made.append(make_server(app, port, fd)) or made[-1])

    def started():
        before = len(made)
        thread = threading.Thread(target=assassin_ui.serve, kwargs={"port": 0, "open_browser": False, "root": tmp_path, "reload": False}, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while len(made) == before or not record.is_file() or json.loads(record.read_text())["port"] != made[-1].server_address[1]:
            assert time.monotonic() < deadline, "the server never wrote its record"
            time.sleep(0.02)
        return made[-1], thread

    def stopped(httpd, thread):
        httpd.shutdown()
        thread.join(10)
        assert not record.exists()  # removed when the server stops

    httpd, thread = started()
    stored = json.loads(record.read_text())
    assert stored == {"pid": os.getpid(), "port": httpd.server_address[1], "token": httpd.RequestHandlerClass.app.token}
    url = f"http://127.0.0.1:{stored['port']}/?token={stored['token']}"
    assert assassin_ui.serve(port=0, open_browser=True, root=tmp_path, reload=False) == 0
    assert opened == [url] and len(made) == 1  # the running server is opened, no second one is bound
    stopped(httpd, thread)

    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    record.write_text(json.dumps({"pid": gone.pid, "port": stored["port"], "token": stored["token"]}))
    httpd, thread = started()  # a record whose process is gone is ignored and replaced
    assert json.loads(record.read_text())["pid"] == os.getpid() and len(made) == 2
    silent = _hold(0)
    silent_port = silent.getsockname()[1]
    silent.close()
    stopped(httpd, thread)

    record.write_text(json.dumps({"pid": os.getpid(), "port": silent_port, "token": "stale"}))
    httpd, thread = started()  # a live pid whose server does not answer is ignored and replaced
    assert json.loads(record.read_text())["token"] == httpd.RequestHandlerClass.app.token and opened == [url]
    stopped(httpd, thread)


@pytest.mark.syngate("ASSASSIN-UI-BOOTSTRAP")
def test_a_project_without_item_files_is_bootstrapped_with_a_root_item_named_after_it(tmp_path, monkeypatch):
    project = tmp_path / "my-app"
    project.mkdir()
    (project / "README.md").write_text("An app.\n\n# My App\n\n## Usage\n")
    monkeypatch.delenv("SYNGATE_ROOT", raising=False)
    monkeypatch.chdir(project)
    root = assassin_ui.bootstrap()
    items, errors = syngatelib.load_tree(project / "syngate")
    assert root == project.resolve() and errors == [] and list(items) == ["MY-APP"]
    assert items["MY-APP"].parents == [] and items["MY-APP"].description == "My App\n\n[README.md](README.md)\n"
    assert syngatelib.features(items) == {"test": False, "review": False}
    assert assassin_ui.AssassinApp(root=root).build_model()["roots"] == ["MY-APP"]

    bare = tmp_path / "2048"
    (bare / "syngate").mkdir(parents=True)
    assert assassin_ui.bootstrap(bare) == bare.resolve()
    items, errors = syngatelib.load_tree(bare / "syngate")
    assert errors == [] and list(items) == ["PROJECT"] and items["PROJECT"].description == "2048\n"

    kept = tmp_path / "kept"
    (kept / "syngate" / "area").mkdir(parents=True)
    (kept / "syngate" / "area" / "BROKEN.yml").write_text("parents: [unclosed\n")
    before = {path: path.read_bytes() for path in kept.rglob("*") if path.is_file()}
    assert assassin_ui.bootstrap(kept) == kept.resolve()
    assert {path: path.read_bytes() for path in kept.rglob("*") if path.is_file()} == before


@pytest.mark.syngate("ASSASSIN-UI-REVIEW-CLEAR")
def test_edit_of_a_stamped_field_clears_the_review(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    frozen = syngatelib.Item(uid="LEAF-002", path=syngate_dir / "LEAF-002.yml", description="Frozen\n\nIt shall freeze.\n", parents=["ROOT"], tests={None: "a" * 64})
    frozen.reviewed = syngatelib.compute_stamp(frozen)
    syngatelib.write_item(frozen)
    status, result = call(base, app, "/api/item/LEAF-002", {"order": 30, "sources": ["src/leaf.py"]})
    assert status == 200 and result["stamp_fresh"] is True  # order and sources sit outside the stamp
    status, result = call(base, app, "/api/item/LEAF-002", {"description": "Frozen v2\n\nIt shall freeze harder."})
    assert status == 200 and result["stamp_fresh"] is None
    expected = syngatelib.Item(uid="LEAF-002", path=frozen.path, description="Frozen v2\n\nIt shall freeze harder.\n",
                           parents=["ROOT"], order=30, sources=["src/leaf.py"], tests={None: None})
    assert (syngate_dir / "LEAF-002.yml").read_text() == syngatelib.dump_item(expected)  # canonical writer, stamp and sha dropped
    make_item(syngate_dir, "BRANCH-A", "Groups.\n", parents=("ROOT",))
    syngatelib.write_item(frozen)
    call(base, app, "/api/move/LEAF-002", {"from": "ROOT", "to": "BRANCH-A", "before": None})
    moved = syngatelib.parse_item((syngate_dir / "LEAF-002.yml").read_text())
    assert moved["parents"] == ["BRANCH-A"] and "review" not in moved and moved["test"] is None


@pytest.mark.syngate("ASSASSIN-UI-FIELD-SAVE", "guard")
def test_save_rejects_unknown_parent_and_cycle(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    before = (syngate_dir / "ROOT.yml").read_text()
    for parents in (["NOPE"], ["LEAF-001"]):  # unknown parent; child-of-own-child cycle
        with pytest.raises(urllib.error.HTTPError) as denied:
            call(base, app, "/api/item/ROOT", {"description": "Root branch\n", "parents": parents, "order": 0, "tests": None})
        assert denied.value.code == 400
    assert (syngate_dir / "ROOT.yml").read_text() == before


@pytest.mark.syngate("ASSASSIN-UI-FIELD-SAVE", "cas")
def test_partial_save_touches_only_named_fields_and_refuses_to_clobber_disk_edits(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    path = syngate_dir / "LEAF-001.yml"
    status, result = call(base, app, "/api/item/LEAF-001", {"sources": ["src/leaf.py"], "base": {"sources": []}})
    assert status == 200 and result["stored"]["sources"] == ["src/leaf.py"]
    on_disk = syngatelib.parse_item(path.read_text())
    assert on_disk == {"description": "It shall leaf.\n", "parents": ["ROOT"], "sources": ["src/leaf.py"], "test": None}
    path.write_text(path.read_text().replace("It shall leaf.", "It shall leaf, said the agent."))
    status, _ = call(base, app, "/api/item/LEAF-001", {"sources": ["src/leaf.py", "docs/LEAF.md"], "base": {"sources": ["src/leaf.py"]}})
    assert status == 200  # an on-disk edit of another field rebases silently
    assert syngatelib.parse_item(path.read_text())["description"] == "It shall leaf, said the agent.\n"
    with pytest.raises(urllib.error.HTTPError) as clash:
        call(base, app, "/api/item/LEAF-001", {"description": "It shall leaf, said the user.", "base": {"description": "It shall leaf.\n"}})
    assert clash.value.code == 409
    assert json.loads(clash.value.read())["current"] == {"description": "It shall leaf, said the agent.\n"}
    assert syngatelib.parse_item(path.read_text())["description"] == "It shall leaf, said the agent.\n"


def _orders(syngate_dir, *uids):
    return [syngatelib.parse_item((syngate_dir / f"{uid}.yml").read_text()).get("order", 0) for uid in uids]


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-DROP", "reorder")
def test_move_takes_a_free_order_key_else_renumbers_the_family(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    for uid, order in (("KID-A", 10), ("KID-B", 11), ("KID-C", 30)):
        make_item(syngate_dir, uid, "It shall sort.\n", parents=("ROOT",), order=order, tests=None)
    _, moved = call(base, app, "/api/move/LEAF-001", {"from": "ROOT", "to": "ROOT", "before": "KID-C"})
    assert moved["written"] == ["LEAF-001"] and _orders(syngate_dir, "LEAF-001") == [20]
    _, tree = call(base, app, "/api/tree")
    assert tree["items"]["ROOT"]["children"] == ["KID-A", "KID-B", "LEAF-001", "KID-C"]
    _, unmoved = call(base, app, "/api/move/LEAF-001", {"from": "ROOT", "to": "ROOT", "before": "KID-C"})
    assert unmoved["written"] == []
    _, moved = call(base, app, "/api/move/KID-C", {"from": "ROOT", "to": "ROOT", "before": "KID-B"})  # no integer between 10 and 11
    assert moved["written"] == ["KID-B", "KID-C", "LEAF-001"]
    assert _orders(syngate_dir, "KID-A", "KID-C", "KID-B", "LEAF-001") == [10, 20, 30, 40]


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-DROP", "reparent")
def test_move_repoints_or_adds_the_parent_link_and_guards_the_dag(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BRANCH-A", "Groups.\n", parents=("ROOT",))
    make_item(syngate_dir, "BRANCH-B", "Groups too.\n", parents=("BRANCH-A",))
    call(base, app, "/api/move/LEAF-001", {"from": "ROOT", "to": "BRANCH-A", "before": "BRANCH-B"})
    _, tree = call(base, app, "/api/tree")
    assert tree["items"]["LEAF-001"]["parents"] == ["BRANCH-A"]
    assert tree["items"]["BRANCH-A"]["children"] == ["LEAF-001", "BRANCH-B"]
    call(base, app, "/api/move/LEAF-001", {"from": "BRANCH-A", "to": "BRANCH-B", "before": None, "link": True})
    _, tree = call(base, app, "/api/tree")
    assert tree["items"]["LEAF-001"]["parents"] == ["BRANCH-A", "BRANCH-B"]
    before = (syngate_dir / "BRANCH-A.yml").read_text()
    for target in ("BRANCH-B", "LEAF-001"):  # under its own descendant; under a test-bearing leaf
        with pytest.raises(urllib.error.HTTPError) as denied:
            call(base, app, "/api/move/BRANCH-A", {"from": "ROOT", "to": target, "before": None})
        assert denied.value.code == 400
    assert (syngate_dir / "BRANCH-A.yml").read_text() == before


@pytest.mark.syngate("ASSASSIN-UI-FILE-MANAGE")
def test_new_and_delete_manage_item_files(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    status, _ = call(base, app, "/api/new", {"uid": "LEAF-003", "parents": ["ROOT"], "dir": "syngate/sub"})
    assert status == 200
    created = syngatelib.parse_item((syngate_dir / "sub" / "LEAF-003.yml").read_text())
    assert created["parents"] == ["ROOT"] and created["test"] is None
    with pytest.raises(urllib.error.HTTPError) as duplicate:
        call(base, app, "/api/new", {"uid": "LEAF-003", "parents": ["ROOT"]})
    assert duplicate.value.code == 400
    with pytest.raises(urllib.error.HTTPError) as populated:
        call(base, app, "/api/delete/ROOT", {})
    assert populated.value.code == 400  # has children
    status, _ = call(base, app, "/api/delete/LEAF-003", {})
    assert status == 200 and not (syngate_dir / "sub" / "LEAF-003.yml").exists()


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "stream")
def test_review_runs_cli_and_streams_output_until_exit(server):
    base, app = server
    sock = Socket(server, "syngate")
    sock.hello()
    started = sock.command("run", action="review", uids=["rc-3", "LEAF-001"])
    assert started["ok"]
    lines, returncode = console(server, started["result"]["job"])
    assert any(line.startswith("stub: review rc-3 LEAF-001") for line in lines)
    assert returncode == 3
    status, snapshot = call(base, app, f"/api/runtime/job/{started['result']['job']}")
    assert snapshot["returncode"] == 3 and snapshot["running"] is False and snapshot["lines"] == lines
    assert "--build-dir" in snapshot["command"]  # review forwards the build dir


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "single_flight")
def test_concurrent_runs_are_refused_while_busy(server):
    base, app = server
    app.cli_prefix = [sys.executable, "-c", "import sys, time; print('held'); sys.stdout.flush(); time.sleep(30)"]
    _, job = call(base, app, "/api/run", {"action": "clear", "uids": ["LEAF-001"]})
    try:
        with pytest.raises(urllib.error.HTTPError) as busy:
            call(base, app, "/api/run", {"action": "clear", "uids": ["LEAF-001"]})
        assert busy.value.code == 409
    finally:
        app.jobs.cancel()
    status, snapshot = call(base, app, f"/api/job/{job['job']}")
    assert snapshot["running"] is False


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "branch")
def test_a_branch_run_addresses_every_leaf_below_it(server, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BRANCH-A", "Groups.\n", parents=("ROOT",))
    make_item(syngate_dir, "BRANCH-B", "Groups nothing yet.\n", parents=("ROOT",))
    make_item(syngate_dir, "LEAF-002", "It shall nest.\n", parents=("BRANCH-A",), tests=None)
    _, job = call(base, app, "/api/run", {"action": "test", "uids": ["ROOT"]})
    body = "\n".join(console(server, job["job"])[0])
    assert f"stub: test LEAF-002 LEAF-001 --build-dir {app.build_dir} --coverage-out {app.run_coverage}" in body
    _, job = call(base, app, "/api/run", {"action": "review", "uids": ["BRANCH-A"]})
    body = "\n".join(console(server, job["job"])[0])
    assert "stub: review LEAF-002 BRANCH-A --build-dir" in body  # the branch stamps after its children
    with pytest.raises(urllib.error.HTTPError) as barren:
        call(base, app, "/api/run", {"action": "test", "uids": ["BRANCH-B"]})
    assert barren.value.code == 400


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-FILE-VIEW", "read")
def test_linked_files_are_served_only_from_inside_the_project(server, tmp_path_factory):
    base, app = server
    (app.root / "docs").mkdir()
    (app.root / "docs" / "GUIDE.md").write_text("# Guide\n")
    (app.root / "tool.py").write_text("print('hi')\n")
    (app.root / "data.json").write_text('{"a": 1}\n')
    (app.root / "blob.bin").write_bytes(b"\x00\x01\x02")
    (app.root / assassin_ui.SETTINGS_FILE).write_text("{}")
    (app.root / ".git").mkdir(exist_ok=True)
    (app.root / ".git" / "config").write_text("[core]\n")
    outside = tmp_path_factory.mktemp("outside") / "LEAK.md"
    outside.write_text("# Leak\n")
    (app.root / "docs" / "LINK.md").symlink_to(outside)
    listed = ["tool.py", "data.json", "blob.bin", assassin_ui.SETTINGS_FILE, ".git/config", "docs/LINK.md", "docs/GONE.md"]
    (app.syngate_dir / "LEAF-001.yml").write_text(f"---\nparents: [ROOT]\ntest: ~\nsources: [{', '.join(listed)}]\n---\n"
                                                  "It shall leaf, see [the guide](docs/GUIDE.md) and [above](../GUIDE.md).\n")
    read = lambda path: call(base, app, f"/api/syngate/file?uid=LEAF-001&path={path}")  # a file is read under the item linking or listing it
    status, served = read("docs/GUIDE.md")
    assert status == 200 and served["text"] == "# Guide\n" and served["writable"] is True
    for path, text in (("tool.py", "print('hi')\n"), ("data.json", '{"a": 1}\n')):  # any text file, tracked or not, is served read-only
        status, served_text = read(path)
        assert status == 200 and served_text["text"] == text and served_text["writable"] is False
    sock = Socket(server, "syngate")
    sock.hello()
    for path, sha in (("docs/GUIDE.md", served["sha"]), ("docs/GONE.md", None)):  # a file shown is followed by its sha
        assert sock.command("subscribe", uid="LEAF-001", path=path)["ok"]
        assert sock.next_event(5)["sha"] == sha
    for path, code in (("blob.bin", 415), (assassin_ui.SETTINGS_FILE, 403), (".git/config", 403), ("../GUIDE.md", 400), ("docs/../tool.py", 403),
                       ("docs/LINK.md", 404), ("docs/GONE.md", 404), ("README.md", 403)):  # binary; server's own files; git; traversal; symlink escape; missing; unlinked
        with pytest.raises(urllib.error.HTTPError) as denied:
            read(path)
        assert denied.value.code == code, path


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-FILE-VIEW", "save")
def test_file_save_is_a_compare_and_swap_limited_to_markdown(server):
    base, app = server
    guide = app.root / "GUIDE.md"
    guide.write_text("# Guide\n")
    (app.root / "notes.txt").write_text("plain\n")
    (app.syngate_dir / "LEAF-001.yml").write_text("---\nparents: [ROOT]\ntest: ~\nsources: [notes.txt]\n---\nIt shall leaf, see [the guide](GUIDE.md).\n")
    sha = lambda text: hashlib.sha256(text.encode()).hexdigest()
    sock = Socket(server, "syngate")
    sock.hello()
    saved = sock.command("save", uid="LEAF-001", path="GUIDE.md", text="# Guide\n\nTyped.\n", base=sha("# Guide\n"))  # with the sha it was loaded at
    assert saved["result"] == {"uid": "LEAF-001", "path": "GUIDE.md", "sha": sha("# Guide\n\nTyped.\n")} and guide.read_text() == "# Guide\n\nTyped.\n"
    guide.write_text("# Guide\n\nSaid the agent.\n")
    clash = sock.command("save", uid="LEAF-001", path="GUIDE.md", text="# Guide\n\nTyped more.\n", base=sha("# Guide\n\nTyped.\n"))
    assert clash["status"] == 409 and clash["current"] == {"file": "# Guide\n\nSaid the agent.\n", "sha": sha("# Guide\n\nSaid the agent.\n")}
    assert guide.read_text() == "# Guide\n\nSaid the agent.\n"
    foreign = sock.command("save", uid="LEAF-001", path="notes.txt", text="edited\n", base=sha("plain\n"))
    assert foreign["status"] == 403 and (app.root / "notes.txt").read_text() == "plain\n"


def linked_media(app):
    """Write a linked one-pixel PNG and one second of silent PCM audio, and return the audio writer."""
    (app.root / "pixel.png").write_bytes(base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aG1sAAAAASUVORK5CYII="))

    def audio(seconds):
        with wave.open(str(app.root / "sound.wav"), "wb") as wav:
            wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(16000 * seconds))

    audio(1)
    (app.syngate_dir / "LEAF-001.yml").write_text("---\nparents: [ROOT]\ntest: ~\n---\nA [picture](pixel.png) and [sound](sound.wav).\n")
    return audio


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-FILE-VIEW", "media_access")
def test_linked_media_uses_the_item_scoped_file_access_rules(server, tmp_path_factory):
    base, app = server
    linked_media(app)
    outside = tmp_path_factory.mktemp("media") / "outside.png"
    outside.write_bytes((app.root / "pixel.png").read_bytes())
    (app.root / "outside.png").symlink_to(outside)
    leaf = app.syngate_dir / "LEAF-001.yml"
    leaf.write_text(leaf.read_text() + "[Outside](outside.png) and [text](plain.txt).\n")
    (app.root / "plain.txt").write_text("plain")

    def open_file(route, path, uid="LEAF-001", headers=None):
        query = urlencode({"uid": uid, "path": path})
        return urllib.request.urlopen(urllib.request.Request(f"{base}/api/syngate/{route}?{query}", headers=headers if headers is not None
                                                             else {"X-Assassin-Token": app.token}))

    for path, mime in (("pixel.png", "image/png"), ("sound.wav", "audio/wav")):
        with open_file("file", path) as response:
            served = json.load(response)
        assert served["media_type"] == mime and served["writable"] is False
        with open_file("file-media", path) as response:
            assert response.headers.get_content_type() == mime and response.read() == (app.root / path).read_bytes()
            assert response.headers["X-Content-Type-Options"] == "nosniff" and "sandbox" in response.headers["Content-Security-Policy"]
    with open_file("file-media", "sound.wav", headers={"X-Assassin-Token": app.token, "Range": "bytes=0-3"}) as response:
        assert response.status == 206 and response.read() == b"RIFF"
        assert response.headers["Content-Range"] == f"bytes 0-3/{(app.root / 'sound.wav').stat().st_size}"
    for path, uid, headers, code in (("pixel.png", "LEAF-001", {}, 401), ("pixel.png", "ROOT", None, 403),
                                     ("outside.png", "LEAF-001", None, 404), ("plain.txt", "LEAF-001", None, 415)):
        with pytest.raises(urllib.error.HTTPError) as denied:
            open_file("file-media", path, uid, headers)
        assert denied.value.code == code
    sock = Socket(server, "syngate")
    sock.hello()
    assert sock.command("save", uid="LEAF-001", path="sound.wav", text="overwrite", base=served["sha"])["status"] == 403


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-FILE-VIEW", "media_view")
def test_linked_images_and_audio_open_inline_and_follow_disk_changes(server, chrome):
    base, app = server
    audio = linked_media(app)
    page = Page(chrome, f"{base}/?token={app.token}")
    page.wait(f"{LEAF_BLOCK}?.querySelectorAll('.block-text a.filelink').length === 2")
    page.eval(f"{LEAF_BLOCK}.querySelectorAll('.block-text a.filelink').forEach((link) => link.click())")
    image, player = (f"{LEAF_BLOCK}.querySelector('.file-view {tag}')" for tag in ("img", "audio"))
    page.wait(f"{image}?.naturalWidth === 1 && {player}?.duration === 1")
    assert page.eval(f"{player}.controls && !{player}.autoplay")
    page.eval(f"{image}.dispatchEvent(new MouseEvent('dblclick', {{ bubbles: true }}))")
    assert page.eval("state.editing") is None
    audio(2)
    page.wait(f"{player}?.duration === 2")


@pytest.mark.syngate("ASSASSIN-UI-SCRIPT-POLICY")
def test_the_page_runs_only_its_own_nonced_script(server):
    base, app = server
    request = urllib.request.Request(base + "/", headers={"X-Assassin-Token": app.token})
    with urllib.request.urlopen(request) as response:
        policy, page = response.headers["Content-Security-Policy"], response.read().decode()
    nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
    assert "default-src 'none'" in policy and f'<script nonce="{nonce}">' in page and "<script>" not in page


@pytest.mark.syngate("ASSASSIN-UI-BROWSER-FIXTURE")
def test_the_page_script_loads_and_renders_without_an_uncaught_error(server, chrome):
    base, app = server
    opened = Page(chrome, f"{base}/?token={app.token}")
    opened.wait("document.querySelector('#tree [data-path]') && document.querySelector('#doc [data-path]')")
    field = opened.tab.locator('#search')
    field.click()
    opened.tab.keyboard.type('LEAF')
    assert field.input_value() == 'LEAF'
    assert opened.errors == []


PATHS = "[...document.querySelectorAll('%s [data-path]')].map((el) => el.dataset.path)"


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-TITLE", "layout")
def test_a_row_title_is_the_first_line_in_the_text_colour_cut_with_an_ellipsis_where_the_row_runs_out_of_room(page, syngate_tree):
    syngate_dir, make_item = syngate_tree
    first = "A title that runs past the edge of a narrow outline"
    make_item(syngate_dir, "LEAF-002", f"{first}\n\nIt shall fit where there is room.\n", parents=("ROOT",), tests=None)
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-002\"] .title')")
    look = "(() => { const el = document.querySelector('#tree [data-uid=\"LEAF-002\"] .title');" \
           " return [el.textContent, el.title, getComputedStyle(el).textOverflow, el.scrollWidth > el.clientWidth]; })()"
    page.eval("setTreeWidth(600)")
    assert page.eval(look) == [first, first, "ellipsis", False]  # room enough: the whole line
    page.eval("setTreeWidth(300)")
    assert page.eval(look) == [first, first, "ellipsis", True]  # no room: cut, the whole line in the tooltip
    page.eval("setTreeWidth(600)")
    assert page.eval(look)[3] is False
    assert page.eval("getComputedStyle(document.querySelector('#tree [data-uid=\"LEAF-002\"] .title')).color === getComputedStyle(document.body).color") is True  # the full-size text colour


@pytest.fixture
def violated_page(page, syngate_tree):
    """The page with LEAF-002 selected: reviewed, but its stamped routine is gone -- test unknown, review violated."""
    syngate_dir, _ = syngate_tree
    frozen = syngatelib.Item(uid="LEAF-002", path=syngate_dir / "LEAF-002.yml", description="Frozen\n\nIt shall freeze.\n", parents=["ROOT"], tests={None: "a" * 64})
    frozen.reviewed = syngatelib.compute_stamp(frozen)
    syngatelib.write_item(frozen)
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-002\"]')")
    page.eval("select('LEAF-002', 'ROOT/LEAF-002')")
    return page


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-TITLE", "plain")
def test_a_row_title_shows_the_plain_text_of_a_first_line_holding_links_and_formatting(page, syngate_tree):
    syngate_dir, make_item = syngate_tree
    lines = {"LEAF-002": ("[Title](http://titlelink.com) row", "Title row"),
             "LEAF-003": ("**Bold** and `code` with ![alt](http://x.io/i.png) and [a *b*][ref] <https://z.io>", "Bold and code with alt and a b https://z.io"),
             "LEAF-004": ("# [![logo](i.png)](http://x.io) snake_case_name", "logo snake_case_name")}
    for uid, (first, _) in lines.items():
        make_item(syngate_dir, uid, f"{first}\n\nIt shall hold.\n", parents=("ROOT",), tests=None)
    for uid in lines:
        page.wait(f"document.querySelector('#tree [data-uid=\"{uid}\"] .title')")
    look = "(uid) => { const el = document.querySelector('#tree [data-uid=\"' + uid + '\"] .title'); return [el.textContent, el.title, el.querySelector('a') === null]; }"
    for uid, (_, plain) in lines.items():
        assert page.eval(f"({look})('{uid}')") == [plain, plain, True]


LABEL = "(() => { const el = document.querySelector('%s'), mark = el.querySelector('.status');" \
        " return [mark.className, mark.previousElementSibling.textContent, [...mark.children].map((c) => c.className + ':' + c.textContent), mark.parentElement.lastElementChild === mark]; })()"


@pytest.mark.syngate("ASSASSIN-UI-LABEL")
def test_row_and_panel_label_an_item_by_one_status_icon_and_id(violated_page, server, syngate_tree):
    page, (_, app), (syngate_dir, _) = violated_page, server, syngate_tree
    routines = app.root / "scripts" / "tests"
    routines.mkdir(parents=True)
    (routines / "test_leaf.py").write_text('import pytest\n\n\n@pytest.mark.syngate("LEAF-003")\ndef test_leaf():\n    pass\n')
    sha = syngatelib.routine_sha(syngatelib.discover_bindings(app.root)[("LEAF-003", None)][0])
    approved = syngatelib.Item(uid="LEAF-003", path=syngate_dir / "LEAF-003.yml", description="Approved\n\nIt shall pass.\n", parents=["ROOT"], tests={None: sha})
    approved.reviewed = syngatelib.compute_stamp(approved)
    syngatelib.write_item(approved)
    for uid in ("LEAF-001", "LEAF-003"):
        with open(app.run_coverage, "a") as coverage:
            coverage.write(json.dumps({"tags": [uid], "passed": True, "name": "", "log": ""}) + "\n")
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-003\"] .status.green')")
    for place in ("#tree [data-uid=\"%s\"]", "#doc .block[data-uid=\"%s\"] legend"):
        assert page.eval(LABEL % (place % "LEAF-002")) == ["status gray review_violated", "LEAF-002", ["eyes:👀", "seal:❗"], True]  # test unknown, review violated; the UID first, the icon closing the label
        assert page.eval(LABEL % (place % "LEAF-001")) == ["status green not_reviewed", "LEAF-001", [], True]  # passed but not reviewed: empty square
        assert page.eval(LABEL % (place % "LEAF-003")) == ["status green reviewed", "LEAF-003", ["eyes:👀"], True]  # passed and reviewed
    assert page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .status').title") == "test passed · not reviewed"
    circle = "(() => { const s = getComputedStyle(document.querySelector('%s .status')); return [s.borderRadius, s.width === s.height, Math.abs(parseFloat(s.width) - (1.15 * parseFloat(s.fontSize) + 2)) < 0.1]; })()"
    for place in ("#tree [data-uid=\"LEAF-001\"]", "#doc .block[data-uid=\"LEAF-001\"] legend"):
        assert page.eval(circle % place) == ["50%", True, True]  # a circle 1.15 times the glyph size plus 2px, in either pane


ROW_PARTS = "[...document.querySelector('#tree [data-uid=\"LEAF-002\"]').querySelectorAll('.twist, .status, .node-uid, .chat-state, .dupmark, .title')]" \
            ".map((el) => el.dataset.act || el.className.split(' ')[0])"
MENU_ENTRIES = "[document.getElementById('status-menu').matches(':popover-open'), [...document.querySelectorAll('#status-menu [data-row-act]')].map((el) => el.dataset.rowAct)]"
MENU_OPEN = "document.getElementById('status-menu').matches(':popover-open')"


CONTEXT_MENU = "document.querySelector('#tree [%s]').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true }))"


def open_row_menu(page, uid):
    """Right-click the row of `uid` and return whether the page took the click from the browser's own menu."""
    return page.eval(CONTEXT_MENU % f'data-uid="{uid}"') is False


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW")
def test_a_tree_row_joins_title_chat_state_and_the_label_closing_the_line_whose_uid_yields_room_first_and_drags_the_row(violated_page, syngate_tree):
    page, (syngate_dir, make_item) = violated_page, syngate_tree
    assert page.eval(ROW_PARTS) == ["twist", "title", "chat-state", "node-uid", "status"]
    assert page.eval("document.querySelectorAll('#tree .row .tools, #tree .row [data-act=\"menu\"]').length") == 0  # no menu button on the row
    assert page.eval("Boolean(document.querySelector('#tree .row-problems'))") is False
    closing = "(() => { const row = document.querySelector('#tree [data-uid=\"LEAF-001\"]'), at = (el) => el.getBoundingClientRect(), icon = row.querySelector('.status'), uid = row.querySelector('.node-uid'), title = row.querySelector('.title');" \
              " return [row.lastElementChild === icon.parentElement, at(title).right <= at(uid).left, at(uid).right <= at(icon).left, at(row).right - at(icon).right >= 0 && at(row).right - at(icon).right < 8]; })()"
    assert page.eval(closing) == [True, True, True, True]  # left to right, the label at the right end, its icon the last thing on the line
    handle = "(() => { const row = document.querySelector('#tree [data-uid=\"%s\"]'), handle = row.lastElementChild;" \
             " return [handle.contains(row.querySelector('.node-uid')) && handle.contains(row.querySelector('.status')), handle.draggable]; })()"
    assert page.eval(handle % "LEAF-002") == [True, True]  # the label is the drag handle
    assert page.eval(handle % "ROOT") == [True, False]  # but a root's
    first = "A title that runs past the edge of a narrow outline"
    make_item(syngate_dir, "LEAF-003", f"{first}\n\nIt shall fit where there is room.\n", parents=("ROOT",), tests=None)
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-003\"] .title')")
    cut = "(() => { const row = document.querySelector('#tree [data-uid=\"LEAF-003\"]'), uid = row.querySelector('.node-uid'), el = row.querySelector('.title');" \
          " return [uid.scrollWidth > uid.clientWidth, el.scrollWidth - el.clientWidth <= 1]; })()"
    spare = "(() => { const el = document.querySelector('#tree [data-uid=\"LEAF-003\"] .title'), probe = el.cloneNode(true);" \
            " probe.style.cssText = 'position:absolute;visibility:hidden;flex:none;overflow:visible;text-overflow:clip;white-space:nowrap';" \
            " el.parentElement.append(probe); const need = probe.getBoundingClientRect().width; probe.remove(); return el.clientWidth - need; })()"
    page.eval("setTreeWidth(600)")
    assert page.eval(cut) == [False, True]  # room enough: both whole
    page.eval(f"setTreeWidth(600 - Math.floor({spare}) - 20)")
    assert page.eval(cut) == [True, True]  # a little short of room: the UID is cut first, the title still whole
    page.eval("setTreeWidth(300)")
    assert page.eval(cut) == [True, False]  # then the title too
    page.eval("setTreeWidth(600)")
    style = "(() => { const row = document.querySelector('#tree [data-uid=\"LEAF-003\"]'), css = (sel) => getComputedStyle(row.querySelector(sel));" \
            " return [css('.node-uid').color !== css('.title').color, parseFloat(css('.node-uid').fontSize) < parseFloat(css('.title').fontSize)]; })()"
    assert page.eval(style) == [True, True]  # the UID smaller and dimmer than the title


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-MENU")
def test_a_right_click_on_a_row_opens_a_drop_down_of_the_item_actions_fit_for_the_row_which_holds_no_menu_button(violated_page):
    page = violated_page
    assert page.eval("document.querySelectorAll('#tree .row [data-act=\"menu\"], #tree .row .tools').length") == 0  # no menu button on the row
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-002\"] .cell-title').click()")
    assert page.eval(MENU_OPEN) is False  # a left click only selects
    assert open_row_menu(page, "LEAF-002")  # the click is taken from the browser's own menu
    assert page.eval("state.selected") == "LEAF-002"
    assert open_row_menu(page, "LEAF-002")
    assert page.eval(MENU_ENTRIES) == [True, ["add-parent", "add", "delete"]]  # structure edits only behind the explicit menu
    assert page.eval("[document.querySelectorAll(':popover-open').length, document.activeElement.textContent]") == [1, "⇑ Add parent"]  # opened twice: one menu, its first entry focused
    page.eval(KEY % ("document.activeElement", "ArrowDown"))
    assert page.eval("document.activeElement.textContent") == "+ Add child"
    page.eval(KEY % ("document.activeElement", "Escape"))
    assert page.eval(f"[{MENU_OPEN}, document.activeElement.dataset.uid]") == [False, "LEAF-002"]  # closed, the focus back on the row it came from
    open_row_menu(page, "ROOT")
    assert page.eval(MENU_ENTRIES) == [True, ["add"]]  # the root has no parent to add and an item with children cannot be deleted
    page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")  # the frame of the selection's own scroll passes
    page.eval("document.getElementById('doc-pane').dispatchEvent(new Event('scroll'))")
    assert page.eval(MENU_OPEN) is False  # a scroll of either pane closes it
    box = page.tab.locator('#tree [data-uid="LEAF-001"] .title').bounding_box()
    page.tab.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.tab.mouse.down(button="right")
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .title').dispatchEvent(new MouseEvent('contextmenu', { bubbles: true, cancelable: true, button: 2, buttons: 2 }))")  # raised on the press, as on Linux
    page.tab.mouse.up(button="right")
    page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")
    assert page.eval(f"[{MENU_OPEN}, state.selected]") == [True, "LEAF-001"]  # a real right click: the release does not dismiss the menu


@pytest.mark.syngate("ASSASSIN-UI-TREE-MENU-ADD-CHILD")
def test_add_child_opens_the_new_uid_row_under_the_item(violated_page):
    page = violated_page
    open_row_menu(page, "ROOT")
    page.eval("document.querySelector('#status-menu [data-row-act=\"add\"]').click()")
    assert page.eval("Boolean(document.querySelector('#tree .row.adding .new-uid'))")


@pytest.mark.syngate("ASSASSIN-UI-TREE-MENU-ADD-PARENT")
def test_add_parent_links_one_more_parent_keeping_the_old_one(violated_page):
    page = violated_page
    open_row_menu(page, "LEAF-001")
    page.eval("document.querySelector('#status-menu [data-row-act=\"add-parent\"]').click()")
    search = "(() => { const rows = [...document.querySelectorAll('#tree .row')], i = rows.findIndex((r) => r.dataset.uid === 'LEAF-001');" \
             " return [rows[i + 1].classList.contains('adding'), [...rows[i + 1].querySelectorAll('datalist option')].map((o) => o.value)]; })()"
    assert page.eval(search) == [True, ["LEAF-002"]]  # the search row sits right under the item and offers the items it may hang from
    page.eval("(() => { const input = document.querySelector('#tree .row.adding .new-uid'); input.value = 'LEAF-002'; input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true })); })()")
    page.wait("state.model.items['LEAF-001'].parents.length === 2")
    assert page.eval("[state.model.items['LEAF-001'].parents, state.model.items['LEAF-002'].children]") == [["ROOT", "LEAF-002"], ["LEAF-001"]]  # linked, the old parent kept


ASK = "window.asked = []; window.confirm = (text) => { window.asked.push(text); return %s; }"


@pytest.mark.syngate("ASSASSIN-UI-TREE-MENU-DELETE")
def test_delete_is_offered_for_a_childless_item_only_and_removes_its_file_after_a_confirmation_naming_it(violated_page, syngate_tree):
    page, (syngate_dir, _) = violated_page, syngate_tree
    open_row_menu(page, "ROOT")
    assert "delete" not in page.eval(MENU_ENTRIES)[1]  # an item with children keeps its file
    open_row_menu(page, "LEAF-002")
    page.eval(ASK % "false")
    page.eval("document.querySelector('#status-menu [data-row-act=\"delete\"]').click()")
    assert page.eval("window.asked") == ["Delete LEAF-002 and its file syngate/LEAF-002.yml? This cannot be undone."]
    assert (syngate_dir / "LEAF-002.yml").exists() and page.eval(f"[{MENU_OPEN}, state.selected]") == [False, "LEAF-002"]  # declined: nothing happens
    open_row_menu(page, "LEAF-002")
    page.eval(ASK % "true")
    page.eval("document.querySelector('#status-menu [data-row-act=\"delete\"]').click()")
    page.wait("!document.querySelector('#tree [data-uid=\"LEAF-002\"]')")
    assert not (syngate_dir / "LEAF-002.yml").exists() and page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001"] and page.eval("state.selected") is None


@pytest.mark.syngate("ASSASSIN-UI-TREE-MENU-UNLINK")
def test_unlink_is_offered_under_each_parent_of_a_multi_parent_item_and_drops_that_one_link(violated_page, syngate_tree):
    page, (syngate_dir, make_item) = violated_page, syngate_tree
    make_item(syngate_dir, "BR-001", "Branch\n", parents=("ROOT",), header="Branch")
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT", "BR-001"), header="First leaf", tests=None)
    page.wait("document.querySelector('#tree [data-uid=\"BR-001\"]')")
    page.eval("state.expanded.add('BR-001'); persistExpanded(); render()")
    menu_at = lambda path: page.eval(CONTEXT_MENU % f'data-path="{path}"')
    entries = "[...document.querySelectorAll('#status-menu [data-row-act]')].map((el) => el.dataset.rowAct + ':' + el.textContent)"
    menu_at("ROOT/BR-001/LEAF-001")
    assert page.eval(entries) == ["add-parent:⇑ Add parent", "add:+ Add child", "unlink:⊖ Unlink from BR-001", "delete:✕ Delete item"]  # the parent the row sits under
    menu_at("ROOT/LEAF-001")
    assert page.eval(entries)[2] == "unlink:⊖ Unlink from ROOT"
    menu_at("ROOT/BR-001/LEAF-001")
    page.eval("document.querySelector('#status-menu [data-row-act=\"unlink\"]').click()")
    page.wait("!document.querySelector('#tree [data-path=\"ROOT/BR-001/LEAF-001\"]')")
    assert page.eval("[state.model.items['LEAF-001'].parents, state.model.items['BR-001'].children]") == [["ROOT"], []] and (syngate_dir / "LEAF-001.yml").exists()
    assert page.eval(PATHS % "#tree") == ["ROOT", "ROOT/BR-001", "ROOT/LEAF-001", "ROOT/LEAF-002"]  # the item stays under its other parent
    menu_at("ROOT/LEAF-001")
    assert page.eval(MENU_ENTRIES) == [True, ["add-parent", "add", "delete"]]  # one parent left: nothing to unlink


SCROLL_SPY ="window.scrolled = []; Element.prototype.scrollIntoView = function () { window.scrolled.push(this.className.split(' ')[0]); }"


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-CLICK")
def test_a_single_click_selects_the_row_without_activating_or_scrolling_to_its_panel(violated_page):
    page = violated_page
    page.eval(SCROLL_SPY)
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .cell-title').click()")
    selection = "[state.selected, document.querySelector('#tree .row.selected').dataset.uid, [...document.querySelectorAll('#doc .block.selected')].map((b) => b.dataset.uid), window.scrolled.includes('block')]"
    assert page.eval(selection) == ["LEAF-001", "LEAF-001", [], False]


@pytest.mark.syngate("ASSASSIN-UI-TREE-ROW-DOUBLE-CLICK")
def test_a_double_click_activates_the_panel_and_scrolls_to_it_only_when_out_of_view(violated_page):
    page = violated_page
    page.eval(SCROLL_SPY)
    dblclick = "document.querySelector('#tree [data-uid=\"%s\"] .cell-title').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))"
    page.eval(dblclick % "LEAF-001")
    assert page.eval("[state.selected, document.querySelector('#doc .block.selected').dataset.uid, window.scrolled.includes('block')]") == ["LEAF-001", "LEAF-001", False]  # the panel is in view: activated, not scrolled
    page.eval("document.getElementById('doc-pane').style.height = '40px'; window.scrolled = []")
    page.eval(dblclick % "LEAF-002")
    assert page.eval("[state.selected, window.scrolled.includes('block')]") == ["LEAF-002", True]  # the panel is out of view: scrolled to


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-LABEL")
def test_a_block_carries_the_status_label_without_title_or_menu_at_the_right_edge_of_its_content_over_its_text(violated_page):
    page = violated_page
    label = "(() => { const block = document.querySelector('#doc .block[data-uid=\"LEAF-002\"]'), frame = block.querySelector('.block-frame'), tag = block.querySelector('legend .tag'), text = block.querySelector('.block-body .block-text');" \
            " const at = tag.getBoundingClientRect(), body = text.getBoundingClientRect(), edge = frame.getBoundingClientRect().right - parseFloat(getComputedStyle(frame).paddingRight), uid = getComputedStyle(tag.firstElementChild);" \
            " return [[...tag.children].filter((e) => !e.classList.contains('status')).map((e) => e.textContent).join(''), tag.querySelectorAll('button:not(.status)').length, Math.abs(at.right - edge) < 2, at.top <= body.top + 3 && at.bottom > body.top," \
            " uid.color === getComputedStyle(document.querySelector('#tree .node-uid')).color, parseFloat(uid.fontSize) < parseFloat(getComputedStyle(text).fontSize)]; })()"
    assert page.eval(label) == ["LEAF-002", 0, True, True, True, True]  # at the right edge of the content, level with the text's first line, the UID small and dim as in the outline


POPUP = "(() => { const pop = document.getElementById('tests-pop'); return [pop.matches(':popover-open'), pop.dataset.uid, pop.getAttribute('aria-label')," \
        " [...pop.querySelectorAll('.status-lines > div')].map((el) => [el.className, el.textContent]), [...pop.querySelectorAll('[data-run]')].map((el) => el.dataset.run + ':' + el.textContent + ':' + el.disabled)," \
        " [...pop.querySelectorAll('.section-label')].map((el) => el.textContent), [...pop.querySelectorAll('.popup-uid')].map((el) => el.textContent)]; })()"


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP", "label")
def test_the_status_icon_on_the_block_label_opens_the_popup_listing_status_bindings_runs_and_run_actions(violated_page):
    page = violated_page
    assert page.eval("document.querySelectorAll('#doc .block-status, #doc .tip, #tree [data-act=\"tests\"]').length") == 0  # nothing else shows the status
    icon = "document.querySelector('#doc .block[data-uid=\"%s\"] legend .status')"
    page.eval(f"{icon % 'LEAF-002'}.click()")
    opened, uid, label, lines, runs, sections, shown = page.eval(POPUP)
    assert (opened, uid, label, sections, shown) == (True, "LEAF-002", "status, tests and review of LEAF-002", ["run"], ["LEAF-002"])  # the UID, the status lines, the run section
    assert lines == [["tip-unknown", "not run"], ["tip-review_violated", "⚠ review violated"]]  # the test and the review status: no binding lines, no problems
    assert runs == ["test:▶ Run test:false", "review:👀 Mark reviewed:false", "clear:✕ Clear review:false"]
    place = f"(() => {{ const at = {icon % 'LEAF-002'}.getBoundingClientRect(), el = document.getElementById('tests-pop'), pop = el.getBoundingClientRect(); return [pop.top >= at.bottom, pop.left <= at.left + 1 && pop.right >= at.right - 1, el.scrollWidth <= el.clientWidth]; }})()"
    assert page.eval(place) == [True, True, True] and page.eval("[state.selected, state.panel, Boolean(document.querySelector('#doc .block.editing'))]") == ["LEAF-002", True, False]
    assert page.eval("document.querySelectorAll('#tests-pop input, #tests-pop select, #tests-pop textarea, #tests-pop details').length") == 0  # no editors, no test runs
    page.eval(f"{icon % 'ROOT'}.click()")
    opened, uid, label, lines, runs, sections, shown = page.eval(POPUP)
    assert (opened, uid, sections, shown) == (True, "ROOT", ["run"], ["ROOT"])  # a branch: its tally of the leaves below
    assert lines[:2] == [["tip-unknown", "not run"], ["tip-unknown", "2 items below not run"]] and runs[0] == "test:▶ Run tests of 2 leaf items:false" and runs[1] == "review:👀 Mark reviewed with 2 items below:false"
    assert page.eval("document.querySelectorAll(':popover-open').length") == 1
    page.eval("window.asked = []; window.confirm = (text) => { window.asked.push(text); return false; }")
    page.eval("document.querySelector('#tests-pop [data-run=\"review\"]').click()")
    assert page.eval("window.asked") == ["Run the tests of the 2 leaf items under ROOT and mark ROOT and every item below it reviewed?"] and page.eval(POPUP)[0] is False


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP", "row")
def test_the_status_icon_in_the_tree_row_opens_the_same_popup_selecting_the_row_only(violated_page):
    page = violated_page
    page.eval(SCROLL_SPY)
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .status').click()")
    opened, uid, label, lines, runs, sections, shown = page.eval(POPUP)
    assert (opened, uid, label, lines[0], runs[0], shown) == (True, "LEAF-001", "status, tests and review of LEAF-001", ["tip-unknown", "not run"], "test:▶ Run test:false", ["LEAF-001"])
    assert page.eval("[state.selected, state.panel, document.querySelectorAll('#doc .block.selected').length, window.scrolled.includes('block')]") == ["LEAF-001", False, 0, False]  # a row selection, the document left alone
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-002\"] .status .eyes').click()")
    assert page.eval(POPUP)[1] == "LEAF-002" and page.eval("document.querySelectorAll(':popover-open').length") == 1
    page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")  # the frame of the selection's own scroll passes
    page.eval("document.getElementById('tree-pane').dispatchEvent(new Event('scroll'))")
    assert page.eval(POPUP)[0] is False


def heard(text):
    """The user's text as the fake connectors read it: the harness's tree-off line, heading it while the Tree permission is off, stripped."""
    return text.removeprefix(assassin_ui.TREE_OFF + "\n")


class EchoConnector:
    models, efforts, modes = ("model-a", "model-b"), ("low", "high"), {"edit": True, "internet": True, "workflows": False}

    def __init__(self, label="Echo"):
        self.label = label

    def settings(self):
        return {"label": self.label, "models": [{"id": model, "name": model.removeprefix("model-")} for model in self.models], "efforts": list(self.efforts),
                "modes": [{"id": mode, "label": mode.capitalize(), "hint": mode + " hint", "default": default, "advanced": mode == "workflows"}
                          for mode, default in self.modes.items()]}

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        return {"kind": "text", "text": f"{context}|{heard(text)}|{model}|{effort}|{','.join(modes)}|{session}"}, "session-1"


SETUP = "document.querySelector('.chat-setup').textContent"


def item_page(server, chrome, **connectors):
    base, app = server
    app.connectors = connectors or {"echo": EchoConnector()}
    page = Page(chrome, f"{base}/?token={app.token}")
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"]')")
    page.wait("document.querySelector('#doc .block[data-uid=\"LEAF-001\"] .chat-input')")
    return page


def enter_reply(page, uid):
    """Activate the block by its handle -- or, already active, put the focus in its reply line."""
    page.eval(f"(() => {{ const block = document.querySelector('#doc .block[data-uid=\"{uid}\"]');"
              " block.classList.contains('chatting') ? block.querySelector('.chat-input').focus() : block.querySelector('.block-handle').click(); })()")


def open_chat(server, chrome, **connectors):
    page = item_page(server, chrome, **connectors)
    enter_reply(page, "LEAF-001")
    return page


def edit_leaf(page, text):
    page.eval("(() => { select('LEAF-001', 'ROOT/LEAF-001'); startEditing('ROOT/LEAF-001'); })()")
    page.eval(f"(() => {{ const text = document.querySelector('#doc .block.editing textarea'); text.value = '{text}'; text.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")


LEAF_BLOCK = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"]')"


# The mounts of the chat component for LEAF-001: its block of the document and the chat tab of its first session, each by the selector of the
# mount's block and as the JS expression of it -- one host markup, so one set of selectors reads either.
MOUNT_CSS = {"block": '#doc .block[data-uid="LEAF-001"]', "tab": '#main-panel .chat-pane[data-session="LEAF-001/1"] > .block'}
MOUNTS = {mount: f"document.querySelector('{css}')" for mount, css in MOUNT_CSS.items()}
EDITED = {"block": "ROOT/LEAF-001", "tab": "tab:LEAF-001/1"}  # what the page holds as edited while the thesis of the mount is its editor
both_mounts = pytest.mark.parametrize("mount", ["block", "tab"])


def mounted(page, mount):
    """The JS expression of the block `mount` holds the chat of LEAF-001's first session in, its chat tab opened and selected first."""
    if mount == "tab":
        page.eval("openChatTab('LEAF-001/1')")
        page.wait(f"{MOUNTS['tab']}?.querySelector('.chat-input')")
    return MOUNTS[mount]


def edit_thesis(page, host, text):
    """Open the description editor by a click on the thesis of the mount's block `host` and type `text` as its statement."""
    page.eval(f"{host}.querySelector('.block-body .block-text').click()")
    page.eval(f"(() => {{ const field = {host}.querySelector('.block-body textarea'); field.value = {text!r}; field.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")


def tree_item(server, uid):
    base, app = server
    return call(base, app, "/api/tree")[1]["items"][uid]


KEY = "%s.dispatchEvent(new KeyboardEvent('keydown', { key: '%s', bubbles: true }))"
FOCUS = "(() => { const el = document.activeElement; return (el.dataset.uid ? el.dataset.uid + ' ' : '') + (el === document.body ? 'body' : el.dataset.act || el.id || el.className.split(' ')[0] || el.tagName.toLowerCase()); })()"


def press(page, key, code=None, vk=0, modifiers=0):
    """Send a real key chord for native focus traversal, editing and button activation."""
    chord = [name for bit, name in ((1, 'Alt'), (2, 'Control'), (4, 'Meta'), (8, 'Shift')) if modifiers & bit]
    page.tab.keyboard.press('+'.join([*chord, code or key]))


def tab(page, back=False):
    press(page, "Tab", "Tab", 9, 8 if back else 0)
    return page.eval(FOCUS)
CTRL_ENTER = "%s.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', ctrlKey: true, bubbles: true }))"
TOASTS = "[...document.querySelectorAll('#toasts .toast')].map((el) => el.className + ':' + el.textContent)"


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-BLOCK-CLICK", "click")
def test_a_single_click_on_a_block_opens_its_editor_but_a_click_ending_a_text_selection_does_not(server, chrome):
    page = item_page(server, chrome)
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-body .md').click()")
    editing = f"[state.editing, {LEAF_BLOCK}.classList.contains('editing'), document.activeElement === {LEAF_BLOCK}.querySelector('.block-body textarea')]"
    assert page.eval(editing) == ["ROOT/LEAF-001", True, True]
    page.eval(KEY % (f"{LEAF_BLOCK}.querySelector('.block-body textarea')", "Escape"))
    assert page.eval(editing) == [None, False, False]
    page.eval(f"(() => {{ const text = {LEAF_BLOCK}.querySelector('.block-body .md'), range = document.createRange(); range.selectNodeContents(text);"
              " getSelection().removeAllRanges(); getSelection().addRange(range); text.click(); })()")
    assert page.eval(editing) == [None, False, False]


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-BLOCK-CLICK", "enter")
def test_enter_on_a_row_only_selection_activates_the_block_and_opens_the_editor(violated_page):
    page = violated_page
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .cell-title').click()")
    page.eval("document.querySelector('#tree .row.selected').focus()")
    assert page.eval("[state.panel, document.querySelectorAll('#doc .block.selected').length, document.activeElement.dataset.uid]") == [False, 0, "LEAF-001"]
    page.eval(KEY % ("document.activeElement", "Enter"))
    opened = "[state.panel, state.editing, document.querySelector('#doc .block.selected')?.dataset.uid, document.activeElement === document.querySelector('#doc .block.editing textarea')]"
    assert page.eval(opened) == [True, "ROOT/LEAF-001", "LEAF-001", True]
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-002\"] .cell-title').click()")  # a row's own click leaves the editor standing
    assert page.eval("[state.selected, state.editing, Boolean(document.querySelector('#doc .block.editing textarea'))]") == ["LEAF-002", "ROOT/LEAF-001", True]
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-002\"] .cell-title').dispatchEvent(new MouseEvent('dblclick', { bubbles: true }))")  # activating another block ends it
    assert page.eval("[state.selected, state.editing, Boolean(document.querySelector('#doc .block.editing'))]") == ["LEAF-002", None, False]


REST_HINT = "Type a message to start new chat"
OPEN_HINT = "Type message · Ctrl/⌘+Enter sends"


@pytest.mark.syngate("AI_CHAT-070")
def test_the_reply_line_stands_under_the_statement_of_an_active_block_only_and_sends_to_the_exchange_without_touching_the_item(server, chrome):
    page = item_page(server, chrome)
    line = "[...document.querySelectorAll('#doc .block')].map((el) => [Boolean(el.querySelector('.block-body ~ .block-chat > textarea.chat-input')), el.querySelector('.chat-input').checkVisibility(), el.querySelector('.chat-input').tabIndex, el.querySelector('.block-ai').children.length])"
    assert page.eval(line) == [[True, False, -1, 0], [True, False, -1, 0]]  # no block at rest shows it
    before = tree_item(server, "LEAF-001")["description_raw"]
    enter_reply(page, "LEAF-001")
    assert page.eval(line) == [[True, False, -1, 0], [True, True, 0, 10]]  # under the statement of the active block, with the strip: send and hide, one of them shown, setup, four permissions, the advanced list, the behaviour, the attach mark
    send(page, "LEAF-001", "Hello")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["Hello"] and tree_item(server, "LEAF-001")["description_raw"] == before
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').click()")
    assert [state[:3] for state in page.eval(line)] == [[True, False, -1], [True, False, -1]]  # back at rest: gone with the chat
    edit_leaf(page, "It shall leaf, edited.")
    assert page.eval(line)[1] == [True, True, 0, 11]  # the save mark joins the strip while editing, the send pill leaving, the ▾ of the earlier conversation beside them


@pytest.mark.syngate("AI_CHAT-REPLY-HINT")
@pytest.mark.syngate("AI_CHAT-REPLY-DRAFT")
def test_while_a_turn_runs_the_reply_line_keeps_its_hint_and_shows_no_spinner_and_its_draft_is_queued_not_refused(server, chrome):
    base, app = server
    gated = GatedConnector()
    page = open_chat(server, chrome, echo=gated)
    hint = f"[{LEAF}.querySelector('.chat-input').placeholder, getComputedStyle({LEAF}.querySelector('.chat-input'), '::placeholder').color]"
    assert page.eval(hint) == [OPEN_HINT, css_color(page, "--dim")]  # the empty line names its state
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    waiting = f"[{LEAF}.querySelector('.chat-input').placeholder, {LEAF}.querySelectorAll('.reply-wait').length, {LEAF}.querySelectorAll('.block-chat > .chat-input ~ .spinner, .block-chat > .spinner').length]"
    assert page.eval(waiting) == [OPEN_HINT, 0, 0]  # the hint stays and no spinner stands by the field: the log's spinners show the progress
    page.eval(f"{LEAF}.querySelector('.chat-input').value = 'Next one'")  # the line stays editable while the AI answers
    assert page.eval(f"{LEAF}.querySelector('.chat-input').value") == "Next one"
    queue(page, "Next one")  # its send queues the draft instead of refusing it
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.queued')")
    assert page.eval(TOASTS) == [] and page.eval(f"{LEAF}.querySelector('.chat-input').value") == ""
    assert [m["role"] for m in live_chat(base, app, "LEAF-001")["log"]] == ["user"]  # held by the server, not yet in the log
    assert [m["text"] for m in app.chats["LEAF-001"].queue] == ["Next one"]
    gated.release.set()
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.user').length === 2 && {LEAF}.querySelectorAll('.chat-msg.ai').length === 2 && !{LEAF}.querySelector('.block-ai .chat-stop')")
    assert page.eval(waiting) == [OPEN_HINT, 0, 0]
    assert [m["role"] for m in app.chats["LEAF-001"].log] == ["user", "ai", "user", "ai"]  # the turn ended: the draft went as the next turn


@pytest.mark.syngate("AI_CHAT-REPLY-NEW")
def test_activating_the_block_of_a_hidden_chat_joins_a_running_turn_else_shows_a_new_conversation_filing_the_old_one_on_the_first_send(server, chrome):
    gated = GatedConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    page.eval("hideChat('ROOT/LEAF-001')")
    assert page.eval(f"[{LEAF}.querySelectorAll('.chat-msg').length, {LEAF}.querySelector('.chat-input').placeholder]") == [0, REST_HINT]
    enter_reply(page, "LEAF-001")
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["Slow one"]
    gated.release.set()
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    assert page.eval("filedOf('LEAF-001').length") == 0
    page.eval(f"{LEAF}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval(f"{LEAF}.querySelector('.chat-input').placeholder") == REST_HINT
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg').length") == 0
    page.eval(f"{LEAF}.querySelector('.block-ai .chat-hide').click()")  # shown, not sent: the conversations stay as they were
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg').length") == 0 and page.eval("filedOf('LEAF-001').length") == 0
    base, app = server
    assert [m["text"] for m in live_chat(base, app, "LEAF-001")["log"] if m["role"] == "user"] == ["Slow one"]
    send(page, "LEAF-001", "Fresh one")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["Fresh one"]
    assert page.eval("filedOf('LEAF-001').map((c) => c.title)") == ["Slow one"]  # filed by the first send


@pytest.mark.syngate("AI_CHAT-022", "send")
@both_mounts
def test_editing_the_description_offers_the_ai_controls_and_sends_the_saved_statement_first_or_into_the_shown_conversation(server, chrome, mount):
    page = item_page(server, chrome)
    edit_leaf(page, "It shall leaf better.")
    controls = f"[...{LEAF_BLOCK}.querySelectorAll('.block-ai .chat-setup, .block-ai .chat-mode, .block-ai .chat-advanced')].length"
    assert page.eval(controls) == 6  # setup, the four permission switches and the advanced list, before anything is sent
    assert page.eval(f"Boolean({LEAF_BLOCK}.querySelector('.block-ai .chat-send'))") is False  # no send pill: the keyboard sends the statement
    pick(page, "model", "model-b")
    page.eval(CTRL_ENTER % "(() => { const text = document.querySelector('#doc .block.editing textarea'); text.focus(); return text; })()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf better."
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai').textContent").endswith("It shall leaf better.|It shall leaf better.|model-b|low|edit,internet|None")
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.user').length") == 0  # the first message is the content itself
    host = mounted(page, mount)  # the conversation shown, in the item's block or in the chat tab of its session
    editor = f"{host}.querySelector('.block-body textarea')"
    edit_thesis(page, host, "It shall leaf by keyboard.")
    entered = f"[state.editing, document.activeElement === {editor}, {host}.querySelectorAll('.block-ai .chat-setup, .block-ai .chat-mode, .block-ai .chat-advanced').length, Boolean({host}.querySelector('.block-ai .chat-send'))]"
    assert page.eval(entered) == [EDITED[mount], True, 6, False]  # the thesis turns into the editor, the chat's controls beside it, nothing sent
    page.eval(CTRL_ENTER % editor)
    page.wait(f"{host}.querySelectorAll('.chat-msg.ai').length === 2")
    assert tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf by keyboard."
    announced = assassin_ui.STATEMENT_NOTE.format(uid="LEAF-001", statement="It shall leaf by keyboard.")
    assert page.eval(f"[...{host}.querySelectorAll('.chat-msg.user .msg-part p')].map((el) => el.textContent)") == announced.split("\n\n")  # rendered as markdown
    base, app = server
    assert live_chat(base, app, "LEAF-001")["log"][-1]["text"].endswith(f"|{announced}|model-b|low|edit,internet|session-1")  # into the shown conversation
    assert page.eval("filedOf('LEAF-001').length") == 0
    assert page.eval(f"[state.editing, Boolean({editor}), {host}.querySelector('.block-body .block-text').textContent.trim()]") == [None, False, "It shall leaf by keyboard."]  # sent, the statement rendered again
    if mount == "tab":
        assert page.eval(f"[state.tab, {host}.classList.contains('chatting')]") == ["LEAF-001/1", True]  # bound to its session, the tab goes on showing it: it hides none and begins no other
        return
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    edit_leaf(page, "It shall leaf by keyboard.")  # unchanged, and the chat hidden: Ctrl+Enter begins a new conversation all the same
    page.eval(CTRL_ENTER % "document.querySelector('#doc .block.editing textarea')")
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === 1 && filedOf('LEAF-001').length === 1")
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai').textContent").endswith("|It shall leaf by keyboard.|model-b|low|edit,internet|None")


@pytest.mark.syngate("AI_CHAT-022", "done")
@both_mounts
def test_done_ends_the_edit_with_the_text_saved_beginning_no_conversation_and_closing_the_chat_a_mount_hides(server, chrome, mount):
    base, app = server
    page = item_page(server, chrome)
    strip = f"[...{LEAF_BLOCK}.querySelectorAll('.block-ai .pill')].map((el) => el.className.split(' ').pop() + ':' + el.textContent.trim())"
    after = f"[state.editing, {LEAF_BLOCK}.classList.contains('editing'), {LEAF_BLOCK}.classList.contains('chatting'), document.activeElement === {LEAF_BLOCK}]"
    edit_leaf(page, "It shall leaf, done.")
    assert page.eval(strip)[0] == "chat-hide:▴ done" and page.eval(f"{LEAF_BLOCK}.classList.contains('chatting')")
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.block-ai .chat-hide, .block-ai .chat-stop').length") == 1  # one done, whatever is open
    corner = f"(() => {{ const done = {LEAF_BLOCK}.querySelector('.block-ai .chat-hide').getBoundingClientRect(), strip = {LEAF_BLOCK}.querySelector('.block-ai').getBoundingClientRect(), block = {LEAF_BLOCK}.getBoundingClientRect();" \
             " return [done.left - strip.left < 2, Math.abs(done.top + done.height / 2 - block.bottom) < done.height]; })()"
    assert page.eval(corner) == [True, True]  # the state pill leads the strip, straddling the bottom-left border
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    page.wait("drafts.size === 0")
    assert page.eval(after) == [None, False, False, True] and tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf, done."
    assert call(base, app, "/api/chats")[1]["chats"].get("LEAF-001", {"log": []})["log"] == []  # nothing sent
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Kept")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    host, shown = mounted(page, mount), mount == "tab"  # bound to its session a tab shows it always: done leaves the editor with the tab as it was
    after = f"[state.editing, {host}.classList.contains('editing'), {host}.classList.contains('chatting'), document.activeElement === {host}]"
    assert page.eval(f"Boolean({host}.querySelector('.block-ai .chat-hide'))") is not shown  # at rest the done pill is of a mount that hides its chat
    edit_thesis(page, host, "It shall leaf, done twice.")
    assert page.eval(f"{host}.querySelector('.block-ai .pill').className.split(' ').pop() + ':' + {host}.querySelector('.block-ai .pill').textContent.trim()") == "chat-hide:▴ done"
    assert page.eval(f"[...{host}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["Kept"]  # the shown conversation goes on
    page.eval(f"{host}.querySelector('.block-ai .chat-hide').click()")
    page.wait("drafts.size === 0")
    assert page.eval(after) == [None, False, shown, True] and tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf, done twice."  # the editor closes, and with it the chat a mount hides
    edit_thesis(page, host, "It shall leaf, done thrice.")
    assert page.eval(f"{host}.querySelectorAll('.chat-msg').length") == (2 if shown else 0)  # a hidden chat is no chat: the editor shows a new conversation
    page.eval(KEY % (f"{host}.querySelector('.block-body textarea')", "Escape"))
    page.wait("drafts.size === 0")
    chat = live_chat(base, app, "LEAF-001")
    assert page.eval(after) == [None, False, shown, True] and tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf, done thrice."
    assert filed_chats(base, app, "LEAF-001") == [] and [m["role"] for m in chat["log"]] == ["user", "ai"] and chat["log"][0]["text"] == "Kept"  # none begun, none sent


@pytest.mark.syngate("AI_CHAT-022", "outside")
@both_mounts
def test_a_press_outside_the_edited_mount_saves_the_statement_and_renders_it_the_chat_staying_as_it_is(server, chrome, mount):
    base, app = server
    page = item_page(server, chrome)
    after = f"[state.editing, {LEAF_BLOCK}.classList.contains('editing'), {LEAF_BLOCK}.classList.contains('chatting'), Boolean({LEAF_BLOCK}.querySelector('.block-body textarea'))]"
    rendered = f"{LEAF_BLOCK}.querySelector('.block-body').textContent.trim()"
    edit_leaf(page, "It shall leaf, outside.")
    pointer_click(page, "#doc .block.editing textarea")
    pointer_click(page, '#doc .block[data-uid="LEAF-001"] > .block-handle')
    assert page.eval(after) == ["ROOT/LEAF-001", True, True, True]  # the statement and the handle are the block's own
    pointer_click(page, '#tree [data-uid="ROOT"]')
    page.wait("drafts.size === 0")
    assert page.eval(after) == [None, False, True, False] and page.eval(rendered) == "It shall leaf, outside."  # rendered, the new conversation still shown
    assert tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf, outside."
    assert call(base, app, "/api/chats")[1]["chats"].get("LEAF-001", {"log": []})["log"] == []  # nothing sent
    send(page, "LEAF-001", "Kept")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    host = mounted(page, mount)
    after = f"[state.editing, {host}.classList.contains('editing'), {host}.classList.contains('chatting'), Boolean({host}.querySelector('.block-body textarea'))]"
    rendered = f"{host}.querySelector('.block-body').textContent.trim()"
    edit_thesis(page, host, "It shall leaf, outside twice.")
    page.eval(f"{host}.querySelector('.chat-msg.ai .msg-body').scrollIntoView({{ block: 'center' }})")
    pointer_click(page, MOUNT_CSS[mount] + " .chat-msg.ai .msg-body")
    assert page.eval("state.editing") == EDITED[mount]  # the chat is the mount's own, as its thesis is
    pointer_click(page, '#tree [data-uid="ROOT"]')
    page.wait("drafts.size === 0 && !state.editing")
    assert page.eval(after) == [None, False, True, False] and page.eval(rendered) == "It shall leaf, outside twice."
    assert page.eval(f"[...{host}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["Kept"]  # the shown conversation stays
    assert page.eval("state.tab") == ("LEAF-001/1" if mount == "tab" else None)  # in the mount that showed it
    assert tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf, outside twice." and filed_chats(base, app, "LEAF-001") == []


@pytest.mark.syngate("AI_CHAT-030", "esc")
def test_escape_is_the_done_mark_from_the_keyboard_and_keeps_a_typed_message_for_the_chat_shown_again(server, chrome):
    page = item_page(server, chrome)
    state = f"[state.editing, {LEAF_BLOCK}.classList.contains('chatting'), document.activeElement === {LEAF_BLOCK}, {LEAF_BLOCK}.querySelector('.chat-input').value]"
    edit_leaf(page, "It shall leaf by key.")
    page.eval(KEY % (f"{LEAF_BLOCK}.querySelector('.block-body textarea')", "Escape"))
    assert page.eval(state) == [None, False, True, ""]
    enter_reply(page, "LEAF-001")
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-input').value = 'a draft'")
    page.eval(KEY % (f"{LEAF_BLOCK}.querySelector('.chat-input')", "Escape"))
    assert page.eval(state) == [None, False, True, ""]  # hidden, the line at rest empty
    enter_reply(page, "LEAF-001")
    assert page.eval(state) == [None, True, False, "a draft"]  # the kept text is back
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval(state) == [None, False, True, ""] and page.eval(TOASTS) == []
    enter_reply(page, "LEAF-001")
    assert page.eval(state)[1:] == [True, False, "a draft"]
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-input').value = ''")
    page.eval(f"{LEAF_BLOCK}.focus()")
    page.eval(KEY % ("document.activeElement", "Escape"))
    assert page.eval(state) == [None, False, True, ""]  # on the focused block Esc hides its chat


@pytest.mark.syngate("AI_CHAT-REPLY-CLEAR")
def test_the_clear_mark_stands_on_the_right_border_level_with_a_reply_line_holding_text_and_empties_it_and_its_kept_text(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    send(page, "LEAF-001", "Kept")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    before = live_chat(base, app, "LEAF-001")
    line, mark = f"{LEAF_BLOCK}.querySelector('.chat-input')", f"{LEAF_BLOCK}.querySelector('.reply-clear')"
    shown = f"{mark}.getBoundingClientRect().width > 0"
    page.eval(f"{line}.focus()")
    assert page.eval(shown) is False and tab(page, back=True) != "reply-clear"  # an empty line has nothing to clear, and no mark in the Tab order
    page.eval(f"{line}.focus()")
    set_text(page, line, "a draft @lea")
    assert page.eval(shown) is True and page.eval(MENTION)[0] is True
    assert page.eval(f"[{mark}.tagName, {mark}.title, {mark}.tabIndex, Boolean({mark}.querySelector('svg path'))]") == ["BUTTON", "clear the message", 0, True]
    place = f"(() => {{ const m = {mark}.getBoundingClientRect(), l = {line}.getBoundingClientRect(), b = {LEAF_BLOCK}.getBoundingClientRect(), s = getComputedStyle({line});" \
            " const first = l.top + parseFloat(s.borderTopWidth) + parseFloat(s.paddingTop) + parseFloat(s.lineHeight) / 2;" \
            " return [Math.abs(m.left + m.width / 2 - (b.right - 0.5)) < 1.5, Math.abs(m.top + m.height / 2 - first) < 3, m.left >= l.right]; })()"
    assert page.eval(place) == [True, True, True]  # on the right border line, level with the line's first line, off the typed text
    looks = "(() => { const seen = new Set(); for (const el of document.querySelectorAll('%s')) { const s = getComputedStyle(el);" \
            " seen.add([s.borderTopStyle, s.borderTopWidth, s.borderTopLeftRadius, s.backgroundColor].join()); } return [...seen]; })()"
    assert len(page.eval(looks % "#doc .msg-tools button, #doc .reply-clear")) == 1
    size = "el => { const r = el.getBoundingClientRect(); return [r.width, r.height]; }"
    clear_size = page.eval(f"({size})({mark})")
    tool_sizes = page.eval(f"Array.from({LEAF_BLOCK}.querySelectorAll('.msg-tools button'), {size}).filter(([w, h]) => w > 0 && h > 0)")
    assert tool_sizes and all(box == pytest.approx(clear_size, abs=0.5) for box in tool_sizes)
    page.eval(f"{mark}.click()")
    cleared = f"[{line}.value, document.activeElement === {line}, {shown}, state.replies.has('LEAF-001'), {LEAF_BLOCK}.classList.contains('chatting')]"
    assert page.eval(cleared) == ["", True, False, False, True] and page.eval(MENTION)[0] is False
    set_text(page, line, "a second draft")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval("state.replies.get('LEAF-001')") == "a second draft" and page.eval(shown) is False  # kept by the tab, no mark on a hidden chat
    enter_reply(page, "LEAF-001")
    assert page.eval(f"[{line}.value, {shown}]") == ["a second draft", True]  # the kept text is back, and its mark with it
    page.eval(f"{line}.focus()")
    assert tab(page, back=True) == "reply-clear"  # reached by keyboard
    press(page, " ", "Space", 32)
    assert page.eval(cleared) == ["", True, False, False, True]
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{line}.value") == ""  # nothing kept to come back
    after = live_chat(base, app, "LEAF-001")
    assert [after["log"], after["session"]] == [before["log"], before["session"]] and tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf."


@pytest.mark.syngate("AI_CHAT-SESSION-COST")
def test_session_cost_above_the_reply_editor_totals_only_the_displayed_sessions_reported_costs(server, chrome):
    class UsageConnector(EchoConnector):
        def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
            costs = {"first": (0.0625, 0.0625), "second": (None, 0), "third": (0.375,)}[heard(text)]
            for at, cost in enumerate(costs, 1):
                on_step({"kind": "usage", "seconds": 1, "cost_usd": cost, "at": at})
            return {"kind": "text", "text": "Replied."}, "session-1"

    page = item_page(server, chrome, echo=UsageConnector())
    summary = f"{LEAF_BLOCK}.querySelector('.session-summary')"
    cost = f"{summary}.querySelector('.session-cost')"
    assert page.eval(f"{summary}.hidden") is True
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{summary}.hidden") is True  # the chat has not begun: no line at all
    for count, (message, expected, partial) in enumerate([
        ("first", "$0.13", False),
        ("second", "$0.13", True),
        ("third", "$0.50", True),
    ], 1):
        send(page, "LEAF-001", message)
        page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === {count}")
        assert page.eval(f"{cost}.textContent") == expected  # the bare value, no words
        assert page.eval(f"{cost}.title.includes('unavailable')") is partial
        assert page.eval(f"{summary}.querySelectorAll('.context-usage').length") == 0  # no measurement: no gauge
        assert page.eval(f"{summary}.getBoundingClientRect().bottom <= {LEAF_BLOCK}.querySelector('.chat-input').getBoundingClientRect().top")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval(f"{summary}.hidden") is True
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{summary}.hidden") is True


@pytest.mark.syngate("AI_CHAT-CONTEXT-USAGE")
def test_context_usage_gauge_shows_the_latest_measurement_in_the_displayed_session(server, chrome):
    class UsageConnector(EchoConnector):
        def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
            tokens, window = {"first": (2000, 8000), "second": (5000, 8000), "third": (None, None)}[heard(text)]
            cost = None if heard(text) == "first" else 0.0625  # the first turn reports no cost: the gauge stands alone
            on_step({"kind": "usage", "seconds": 1, "input_tokens": 7000, "cached_tokens": 1000, "output_tokens": 20,
                     "context_tokens": tokens, "context_window": window, "cost_usd": cost, "at": 1})
            return {"kind": "text", "text": "Replied."}, "session-1"

    page = item_page(server, chrome, echo=UsageConnector())
    summary = f"{LEAF_BLOCK}.querySelector('.session-summary')"
    gauge = f"{summary}.querySelector(':scope > .context-usage')"

    def assert_summary_geometry(paired):
        for width in ("", "14rem"):
            gap, right, above, centers, fits = page.eval(f"""(() => {{
                const summary = {summary}, panel = summary.parentElement;
                panel.style.maxWidth = {json.dumps(width)};
                const rect = (el) => el.getBoundingClientRect();
                const costEl = summary.querySelector('.session-cost'), gauge = rect({gauge});
                const cost = costEl ? rect(costEl) : null, editor = rect(panel.querySelector('.chat-input'));
                const result = [cost ? gauge.left - cost.right : 1, editor.right - gauge.right,
                    editor.top - rect(summary).bottom, cost ? (cost.top + cost.bottom - gauge.top - gauge.bottom) / 2 : 0,
                    (!cost || cost.left >= editor.left - 1) && summary.scrollWidth <= summary.clientWidth + 1];
                panel.style.maxWidth = '';
                return result;
            }})()""")
            assert 0 < gap <= 12 and abs(right) <= 1 and above >= 0 and abs(centers) <= 1 and fits, width

    enter_reply(page, "LEAF-001")
    assert page.eval(f"{summary}.hidden") is True  # nothing before the chat began
    for count, (message, percent) in enumerate([("first", 25), ("second", 62.5), ("third", 62.5)], 1):
        send(page, "LEAF-001", message)
        page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === {count}")
        assert page.eval(f"{gauge}.textContent") == f"{round(percent + 0.01)}%"  # the bare value, no words
        assert page.eval(f"Number({gauge}.querySelector('[role=meter]').getAttribute('aria-valuenow'))") == percent
        assert page.eval(f"parseFloat({gauge}.querySelector('.context-usage-fill').getAttribute('stroke-dasharray'))") == percent
        assert page.eval(f"{summary}.querySelectorAll('.session-cost').length") == (0 if count == 1 else 1)  # no cost reported: none shown
        assert_summary_geometry(count > 1)
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{summary}.hidden") is True


MENTION = "(() => { const pop = document.getElementById('mention-hint'); return [pop.matches(':popover-open'), [...pop.querySelectorAll('.mention-entry')].map((e) => e.dataset.kind + ':' + e.dataset.value + (e.getAttribute('aria-selected') === 'true' ? '*' : ''))]; })()"


def type_keys(page, text):
    for char in text:
        press(page, char)


def set_text(page, target, text):
    page.eval(f"(() => {{ const el = {target}; el.value = {json.dumps(text)}; el.setSelectionRange(el.value.length, el.value.length); el.dispatchEvent(new Event('input', {{ bubbles: true }})); }})()")


@pytest.mark.syngate("AI_CHAT-MENTION-HINT", "page")
def test_typing_at_in_a_reply_line_or_an_editor_hints_items_never_files_and_a_pick_writes_the_mention(server, chrome):
    base, app = server
    for name in ("guide.md", "docs/leaf-notes.md"):
        (app.root / name).parent.mkdir(parents=True, exist_ok=True)
        (app.root / name).write_text("# Guide\n")
    page = item_page(server, chrome)
    page.activate()
    reply = f"{LEAF_BLOCK}.querySelector('.chat-input')"
    enter_reply(page, "LEAF-001")
    page.wait(f"document.activeElement === {reply}")
    assert page.eval(MENTION) == [False, []]
    type_keys(page, "@lea")
    page.wait("document.querySelectorAll('#mention-hint .mention-entry').length === 1")
    assert page.eval(MENTION) == [True, ["item:@LEAF-001*"]]  # the project files matching are never offered
    press(page, "ArrowDown", "ArrowDown", 40)
    assert page.eval(MENTION)[1] == ["item:@LEAF-001*"]
    press(page, "ArrowUp", "ArrowUp", 38)
    assert page.eval(MENTION)[1][0] == "item:@LEAF-001*"
    assert page.eval("document.getElementById('mention-hint').style.length") == 2  # only the computed position is inline
    press(page, "Escape", "Escape", 27)
    assert page.eval(MENTION)[0] is False and page.eval(f"[{reply}.value, {LEAF_BLOCK}.classList.contains('chatting'), document.activeElement === {reply}]") == ["@lea", True, True]
    type_keys(page, "f")
    assert page.eval(MENTION)[0] is False  # dismissed for this word
    set_text(page, reply, "")
    type_keys(page, "@oo")
    page.wait("document.querySelectorAll('#mention-hint .mention-entry').length === 1")
    assert page.eval(MENTION) == [True, ["item:@ROOT*"]]
    press(page, "Enter", "Enter", 13)
    assert page.eval(MENTION)[0] is False and page.eval(f"[{reply}.value, {LEAF_BLOCK}.querySelectorAll('.chat-msg').length]") == ["@ROOT", 0]  # picked, not sent, no newline
    type_keys(page, " @zzz")
    assert page.eval(MENTION) == [False, []]  # nothing matches
    set_text(page, reply, "")
    type_keys(page, "@lea")
    page.wait("document.querySelectorAll('#mention-hint .mention-entry').length === 1")
    page.eval(f"{reply}.setSelectionRange(0, 0)")
    page.wait("!document.getElementById('mention-hint').matches(':popover-open')")  # the caret left the word
    set_text(page, reply, "")
    type_keys(page, "@lea")
    page.wait("document.getElementById('mention-hint').matches(':popover-open')")
    page.eval(f"{reply}.blur()")
    assert page.eval(MENTION)[0] is False

    page.eval(f"{reply}.value = ''")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    page.wait(f"!{LEAF_BLOCK}.classList.contains('chatting')")
    page.eval("(() => { select('LEAF-001', 'ROOT/LEAF-001'); startEditing('ROOT/LEAF-001'); })()")
    editor = "document.querySelector('#doc .block.editing textarea.block-text')"
    page.wait(f"document.activeElement === {editor}")
    type_keys(page, " see @oo")
    page.wait("document.querySelectorAll('#mention-hint .mention-entry').length === 1")
    press(page, "Tab", "Tab", 9)
    assert page.eval(MENTION)[0] is False and page.eval(f"{editor}.value") == "It shall leaf. see @ROOT"
    type_keys(page, " @guide")
    assert page.eval(MENTION) == [False, []]  # a project file is never offered
    type_keys(page, " @oo")
    page.wait("document.getElementById('mention-hint').matches(':popover-open')")
    press(page, "Escape", "Escape", 27)
    assert page.eval(MENTION)[0] is False and page.eval(f"[state.editing, {editor}.value]") == ["ROOT/LEAF-001", "It shall leaf. see @ROOT @guide @oo"]  # Esc closed the hint only
    press(page, "Escape", "Escape", 27)
    assert page.eval("state.editing") is None
    page.wait("drafts.size === 0")
    assert tree_item(server, "LEAF-001")["description_raw"].strip() == "It shall leaf. see @ROOT @guide @oo"  # every pick reached the autosave


@pytest.mark.syngate("AI_CHAT-025")
def test_user_messages_look_like_the_description_and_ai_replies_sit_right_highlighted(server, chrome):
    page = open_chat(server, chrome)
    send(page, "LEAF-001", "Styled?")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    look = f"(() => {{ const body = {LEAF_BLOCK}.querySelector('.block-body .block-text'), user = {LEAF_BLOCK}.querySelector('.chat-msg.user .msg-body'), ai = {LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-body');" \
           " const css = (el) => getComputedStyle(el), at = (el) => el.getBoundingClientRect();" \
           " const row = ai.parentElement, prune = row.querySelector(':scope > .prune-mark'), edge = prune ? at(prune).left : at(row).right;" \
           " return [css(user).backgroundColor === css(body).backgroundColor, Math.abs(at(user).left - at(body).left) < 2," \
           " at(ai).left > at(user).left + 20 && Math.abs(at(ai).right - edge) < 2, css(ai).backgroundColor !== css(body).backgroundColor]; })()"
    assert page.eval(look) == [True, True, True, True]  # the user's text flush with the description, the reply shifted right (to the row's prune column) and highlighted


@pytest.mark.syngate("AI_CHAT-CONTROLS-FOLD-KEEP", "marks")
def test_the_fold_mark_folds_a_message_to_its_first_line_grey_and_out_of_the_exchange_and_back(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    tools = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg')].map((el) => [[...el.querySelectorAll('.msg-fold')].map((b) => b.getAttribute('aria-expanded')), el.querySelectorAll('.msg-keep').length])"
    assert page.eval(tools) == [[["true"], 0], [["true"], 0]]  # one fold mark per message and no keep mark: folded text is out of the exchange
    place = f"(() => {{ const msg = {LEAF_BLOCK}.querySelector('.chat-msg.ai'), mark = msg.querySelector('.msg-fold').getBoundingClientRect(), block = {LEAF_BLOCK}.getBoundingClientRect(), part = msg.querySelector('.msg-part').getBoundingClientRect();" \
            " return [Math.abs(mark.left + mark.width / 2 - block.left) < 2, Math.abs(mark.top + mark.height / 2 - (part.top + parseFloat(getComputedStyle(msg).lineHeight) / 2)) < 3]; })()"
    assert page.eval(place) == [True, True]  # on the block's left border line, level with the first line
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-fold').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai.dropped')")
    gray = css_color(page, "--dim")
    look = f"(() => {{ const msg = {LEAF_BLOCK}.querySelector('.chat-msg.ai'); return [msg.querySelector('.msg-fold').getAttribute('aria-expanded'), getComputedStyle(msg).color, msg.querySelectorAll('.msg-cut').length," \
           " msg.querySelectorAll('.msg-child, .msg-sibling').length, msg.getBoundingClientRect().height <= 2 * parseFloat(getComputedStyle(msg).lineHeight)]; })()"
    assert page.eval(look) == ["false", gray, 1, 0, True]  # folded to its first line, grey, the extraction marks gone with the text
    reply = live_chat(base, app, "LEAF-001")["log"][1]
    assert reply["cuts"] == [[0, len(reply["text"])]] and app.chats["LEAF-001"].kept() == [{"role": "user", "text": "First"}]
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-fold').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai:not(.dropped) .msg-child')")
    assert "cuts" not in live_chat(base, app, "LEAF-001")["log"][1] and len(app.chats["LEAF-001"].kept()) == 2


CHILD_ASK = "Make the text below a new child item of @LEAF-001, then carry its task on in the new item's own chat.\n\n"
SIBLING_ASK = "Make the text below the next sibling item of @LEAF-001 under @ROOT, then carry its task on in the new item's own chat.\n\n"


def settled(page, uid, messages):
    page.wait(f"liveOf('{uid}')?.log.length === {messages} && !liveOf('{uid}').turn")


def logged(app, uid):
    return [(m["role"], m["text"]) for m in app.chats[uid].log]


@pytest.mark.syngate("AI_CHAT-CONTROLS-ITEM", "marks")
def test_a_message_mark_sends_its_kept_text_as_a_turn_asking_the_ai_for_a_child_or_next_sibling_item_and_its_hand_over(server, chrome):
    base, app = server
    statement = "Leaf sentence\n\nIt shall be extracted."
    handed = [{"tool": "add", "uid": "LEAF-EXTRACTED", "parent": "ROOT", "description": statement}, {"tool": "agent", "uid": "LEAF-EXTRACTED", "prompt": "Deliver it."}]
    page = open_chat(server, chrome, echo=CallsConnector(statement, "Child asked.", "```syngate\n" + json.dumps(handed) + "\n```", "Delivered."))
    send(page, "LEAF-001", "Say something")
    settled(page, "LEAF-001", 2)
    page.eval("liveOf('LEAF-001').turn = 'LEAF-001/1:99'")
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-child').click()")
    assert page.eval(TOASTS)[-1] == "toast info:a turn of LEAF-001 is running — wait for it or stop it" and len(app.chats["LEAF-001"].log) == 2  # refused while a turn runs
    page.eval("liveOf('LEAF-001').turn = null")
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-child').click()")
    settled(page, "LEAF-001", 4)
    assert logged(app, "LEAF-001")[2:] == [("user", CHILD_ASK + statement), ("ai", "Child asked.")]
    assert page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001"]  # the page writes no item of its own: the AI words and names it
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-sibling').click()")
    settled(page, "LEAF-001", 6)
    assert logged(app, "LEAF-001")[4:] == [("user", SIBLING_ASK + statement), ("ai", "Delivered.")]
    assert logged(app, "LEAF-EXTRACTED/1") == [("user", "Deliver it."), ("ai", "Delivered.")]  # the task went on in a session of the new item
    page.wait("document.querySelector('#tree [data-path=\"ROOT/LEAF-EXTRACTED\"]')")
    assert tree_item(server, "LEAF-EXTRACTED")["description_raw"] == statement + "\n"


SEL_TOOLS = "document.getElementById('sel-tools')"


def select_text(page, node, start, end):
    page.eval(f"(() => {{ const node = {node}; getSelection().setBaseAndExtent(node, {start}, node, {end}); }})()")


@pytest.mark.syngate("AI_CHAT-CONTROLS-ITEM", "selection")
@pytest.mark.syngate("AI_CHAT-CONTROLS-SELECTION")
def test_a_selection_inside_a_message_gets_the_three_marks_on_the_border_lines_cutting_or_extracting_the_selected_text_alone(server, chrome):
    base, app = server
    page = open_chat(server, chrome, echo=CallsConnector("Leaf sentence\n\nIt shall be extracted from the middle."))
    send(page, "LEAF-001", "Say something")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    reply = f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')"
    x, y = page.eval(f"(() => {{ const r = {reply}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    page.mouse("mouseMoved", x, y, buttons=0)
    page.wait(f"getComputedStyle({reply}.querySelector('.msg-tools')).opacity === '1'")  # hovered: the message's own marks
    select_text(page, f"{reply}.querySelector('.msg-part p:last-child').firstChild", 9, 21)
    page.wait(f"{SEL_TOOLS}.matches(':popover-open')")
    look = f"(() => {{ const at = getSelection().getRangeAt(0).getBoundingClientRect(), block = {LEAF_BLOCK}.getBoundingClientRect(), mid = (b) => {{ const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }};" \
           f" const [fold, child, sibling] = [...{SEL_TOOLS}.querySelectorAll('button')].map(mid);" \
           f" return [{SEL_TOOLS}.text, [...document.querySelectorAll('.chat-msg.has-selection')].map((el) => el.className), [...{reply}.querySelectorAll('.msg-tools')].map((el) => getComputedStyle(el).opacity)," \
           f" [...{SEL_TOOLS}.querySelectorAll('button')].map((b) => b.className + (b.hidden ? ' hidden' : '')), Math.abs(fold[0] - block.left) < 2, Math.abs(child[0] - block.right) < 2, Math.abs(sibling[0] - block.right) < 2," \
           f" Math.abs(fold[1] - (at.top + at.height / 2)) < 2, Math.abs(child[1] - fold[1]) < 1, sibling[1] > child[1] + 20]; }})()"
    assert page.eval(look) == ["be extracted", ["chat-msg ai has-selection"], ["0", "0"], ["msg-fold", "msg-child", "msg-sibling"], True, True, True, True, True, True]  # the selection's marks stand in for the message's, on the border lines level with the selection
    page.eval(f"{SEL_TOOLS}.querySelector('.msg-fold').click()")
    page.wait(f"{reply}.querySelector('.msg-cut')")
    parts = f"[...{reply}.querySelectorAll('.msg-part, .msg-cut')].map((p) => p.className.split(' ')[0] + ':' + p.textContent)"
    assert page.eval(f"[{parts}, getSelection().isCollapsed, {SEL_TOOLS}.matches(':popover-open')]") == [["msg-part:Leaf sentenceIt shall", "msg-cut:be extracted", "msg-part:from the middle."], True, False]  # the selected text alone is cut, shown folded in its place
    page.wait("liveOf('LEAF-001').session === null")
    assert live_chat(base, app, "LEAF-001")["log"][1]["cuts"] == [[24, 36]] and app.chats["LEAF-001"].kept()[1]["text"] == "Leaf sentence\n\nIt shall  from the middle."
    assert page.eval(f"[...{reply}.querySelectorAll('.msg-fold')].map((b) => b.getAttribute('aria-expanded'))") == ["true", "false", "true"]  # every part carries its own fold mark
    page.eval(f"{reply}.querySelector('.msg-cut .msg-fold').click()")
    page.wait(f"!{reply}.querySelector('.msg-cut')")
    assert page.eval(parts) == ["msg-part:Leaf sentenceIt shall be extracted from the middle."] and "cuts" not in live_chat(base, app, "LEAF-001")["log"][1]  # expanded: one text again
    select_text(page, f"{reply}.querySelector('.msg-part p:last-child').firstChild", 9, 21)
    page.wait(f"{SEL_TOOLS}.matches(':popover-open')")
    page.eval(f"{SEL_TOOLS}.querySelector('.msg-child').click()")
    settled(page, "LEAF-001", 4)
    assert app.chats["LEAF-001"].log[2] == {"role": "user", "text": CHILD_ASK + "be extracted"}  # the selected text alone goes to the AI
    assert page.eval(f"[{SEL_TOOLS}.matches(':popover-open'), document.querySelectorAll('.has-selection').length, getSelection().isCollapsed]") == [False, 0, True]
    select_text(page, f"{LEAF_BLOCK}.querySelector('.chat-msg.user .msg-part p').firstChild", 0, 3)
    page.wait(f"{SEL_TOOLS}.matches(':popover-open')")
    page.eval(f"{SEL_TOOLS}.querySelector('.msg-sibling').click()")
    settled(page, "LEAF-001", 6)
    assert app.chats["LEAF-001"].log[4] == {"role": "user", "text": SIBLING_ASK + "Say"} and page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001"]


@pytest.mark.syngate("AI_CHAT-050")
def test_an_at_reference_brings_the_named_item_into_the_turn(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "SIDE-001", "Beside it.\n", parents=("ROOT",), order=30, tests=None)
    page = open_chat(server, chrome)
    send(page, "LEAF-001", "Compare with @SIDE-001 and @ROOT please")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    reply = page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai').textContent")
    assert reply.endswith("|Compare with @SIDE-001 and @ROOT please|model-a|low|edit,internet|None")  # the text stays as typed
    assert reply.split("|Compare with")[0].endswith("@LEAF-001 (active item) It shall leaf.@SIDE-001 Beside it.")  # the missing statement follows the seed context
    assert reply.split("|Compare with")[0].count("@ROOT") == 1  # the contained one brings no second copy


MENU_OPEN = "document.getElementById('status-menu').matches(':popover-open')"


def pick(page, attribute, value):
    """Chooses `value` as a whole selection: a connector or a model only steps the selector on, so the steps after it keep their marked entries."""
    page.eval("document.querySelector('.chat-setup').click()")
    assert page.eval(MENU_OPEN)
    page.eval(f"document.querySelector('#status-menu [data-chat-{attribute}=\"{value}\"]').click()")
    for step in {"connector": ("model", "effort"), "model": ("effort",)}.get(attribute, ()):
        if page.eval(MENU_OPEN):
            page.eval(f"[...document.querySelectorAll('#status-menu [data-chat-{step}]')].find((b) => b.textContent.startsWith('●')).click()")
    assert not page.eval(MENU_OPEN)


class MixedConnector(EchoConnector):
    models = ("model-a", "model-b", "model-c")

    def settings(self):
        setup = super().settings()
        setup["models"][2]["efforts"] = []
        return setup


SETUP_MENU = "(() => { const menu = document.getElementById('status-menu'), marked = (key) => [...menu.querySelectorAll(`[data-chat-${key}]`)].find((b) => b.textContent.startsWith('●'));" \
             " return [menu.matches(':popover-open'), ...['connector', 'model', 'effort'].map((key) => marked(key)?.dataset[`chat${key[0].toUpperCase()}${key.slice(1)}`] ?? null)," \
             " [...menu.querySelectorAll('[data-chat-model]')].map((b) => b.dataset.chatModel), [...menu.querySelectorAll('[data-chat-effort]')].map((b) => b.dataset.chatEffort)]; })()"


@pytest.mark.syngate("AI_CHAT-SETUP-STEPS")
def test_the_setup_selector_steps_from_connector_to_model_to_effort_and_selects_only_on_the_last_step(server, chrome):
    page = open_chat(server, chrome, echo=EchoConnector(), mixed=MixedConnector("Mixed"))
    click = lambda key, value: page.eval(f"document.querySelector('#status-menu [data-chat-{key}=\"{value}\"]').click()")
    page.eval("document.querySelector('.chat-setup').click()")
    assert page.eval(SETUP_MENU) == [True, "echo", "model-a", "low", ["model-a", "model-b"], ["low", "high"]]
    click("connector", "mixed")
    assert page.eval(SETUP_MENU) == [True, "mixed", "model-a", "low", ["model-a", "model-b", "model-c"], ["low", "high"]]  # rebuilt for the connector, still open
    assert page.eval(SETUP) == "Echo · a · low ▾"  # nothing chosen yet
    click("model", "model-b")
    assert page.eval(SETUP_MENU) == [True, "mixed", "model-b", "low", ["model-a", "model-b", "model-c"], ["low", "high"]]
    assert page.eval("document.activeElement.dataset.chatEffort") == "low"  # the focus waits on the effort
    assert page.eval(SETUP) == "Echo · a · low ▾"
    click("effort", "high")
    assert not page.eval(MENU_OPEN) and page.eval(SETUP) == "Mixed · b · high ▾"  # the effort selects the whole setup and closes the selector
    page.eval("document.querySelector('.chat-setup').click()")
    click("model", "model-c")
    assert not page.eval(MENU_OPEN) and page.eval(SETUP) == "Mixed · c ▾"  # a model without efforts selects at once
    page.wait("liveOf('LEAF-001').effort === null")


class DefaultingConnector(EchoConnector):
    def settings(self):
        return {**super().settings(), "default": {"model": "model-b", "effort": "high"}}


@pytest.mark.syngate("AI_CONNECTION-DEFAULT", "page")
def test_a_chat_without_a_setup_starts_with_the_reported_default_model_and_effort(server, chrome):
    page = open_chat(server, chrome, echo=DefaultingConnector())
    assert page.eval(SETUP) == "b · high ▾"


@pytest.mark.syngate("AI_CHAT-010", "selection")
def test_the_connector_menu_selects_the_setup(server, chrome):
    page = open_chat(server, chrome, echo=EchoConnector(), other=EchoConnector("Other"), claude=synthetic.claude_code_connector())
    pick(page, "model", "model-b")
    assert page.eval(SETUP) == "Echo · b · low ▾"
    pick(page, "connector", "other")
    assert page.eval(SETUP) == "Other · a · low ▾"  # a new connector starts from its own defaults
    menu = "(() => { document.querySelector('.chat-setup').click(); const menu = document.getElementById('status-menu'), entries = (key) => [...menu.querySelectorAll(`[data-chat-${key}]`)];" \
           " const offered = [entries('model').map((b) => b.textContent.slice(2)), entries('effort').map((b) => b.textContent.slice(2))]; menu.hidePopover(); return offered; })()"
    rich, bare = (next((model for model, efforts in synthetic.CLAUDE_MODEL_EFFORTS.items() if bool(efforts) == has), None) for has in (True, False))
    names = [model.removeprefix("claude-") for model in synthetic.CLAUDE_MODELS]
    pick(page, "connector", "claude")
    if bare:
        pick(page, "model", bare)
        offered, setup = page.eval(menu), page.eval(SETUP)
        assert offered == [names, []] and setup == f"Claude Code · {bare.removeprefix('claude-')} ▾", f"bare model {bare!r}: menu {offered}, setup {setup!r}"  # no effort levels, no effort
        page.wait("liveOf('LEAF-001').effort === null")
    pick(page, "model", rich)
    offered, setup = page.eval(menu), page.eval(SETUP)
    expected = [names, list(synthetic.CLAUDE_MODEL_EFFORTS[rich])]
    assert offered == expected and setup == f"Claude Code · {rich.removeprefix('claude-')} · {synthetic.claude_code_connector.default_effort} ▾", f"rich model {rich!r}: menu {offered} expected {expected}, setup {setup!r}"


class ManyModelsConnector(EchoConnector):
    models = tuple(f"model-{n:02d}" for n in range(60))


@pytest.mark.syngate("AI_CHAT-010", "bounds")
def test_the_setup_menu_stays_within_the_visible_bounds_and_scrolls_its_entries(server, chrome):
    page = open_chat(server, chrome, echo=ManyModelsConnector())
    page.tab.set_viewport_size({"width": 1280, "height": 500})
    page.wait("innerHeight === 500")
    page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")  # the resize of the viewport change lands in a frame: let it, so it does not close the menu
    page.eval("document.querySelector('.chat-setup').click()")
    fit = "(() => { const menu = document.getElementById('status-menu'), at = menu.getBoundingClientRect(), pane = document.getElementById('doc-pane').getBoundingClientRect();" \
          " return [at.top >= pane.top, at.bottom <= Math.min(pane.bottom, innerHeight), at.left >= 0, at.right <= innerWidth, menu.scrollHeight > menu.clientHeight, getComputedStyle(menu).overflowY]; })()"
    assert page.eval(fit) == [True, True, True, True, True, "auto"]  # the 60 models and the actions do not fit: the menu is cut to the bounds and scrolls
    page.eval("document.querySelector('#status-menu [data-chat-reset=\"session\"]').scrollIntoView({ block: 'nearest' })")
    assert page.eval("(() => { const menu = document.getElementById('status-menu'), at = menu.getBoundingClientRect(), entry = menu.querySelector('[data-chat-wire]').getBoundingClientRect();"
                     " menu.querySelector('[data-chat-wire]').scrollIntoView({ block: 'nearest' }); const seen = menu.querySelector('[data-chat-wire]').getBoundingClientRect(); return seen.bottom <= at.bottom && seen.top >= at.top; })()")  # the actions below the models stay reachable
    page.eval("document.querySelector('#status-menu [data-chat-model=\"model-59\"]').click()")
    assert page.eval(MENU_OPEN) and page.eval(fit)[:4] == [True, True, True, True]  # a step rebuilds the menu in place, still within the bounds


SETUPS = "Object.fromEntries([...document.querySelectorAll('#doc .block')].map((b) => [b.dataset.uid, b.querySelector('.chat-setup')?.textContent ?? null]))"


@pytest.mark.syngate("AI_CHAT-DEFAULTS", "page")
def test_a_setup_chosen_in_a_new_chat_shows_at_once_in_every_other_new_chat_while_a_chat_holding_messages_keeps_its_own(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    for uid, order in (("LEAF-002", 30), ("LEAF-003", 40), ("LEAF-004", 50)):
        make_item(syngate_dir, uid, f"It shall {uid}.\n", parents=("ROOT",), order=order, tests=None)
    page = open_chat(server, chrome, echo=EchoConnector(), other=EchoConnector("Other"))
    block = lambda uid: f"document.querySelector('#doc .block[data-uid=\"{uid}\"]')"
    for uid in ("LEAF-003", "LEAF-004"):  # each with a conversation, LEAF-003's hidden, LEAF-004's left open
        enter_reply(page, uid)
        send(page, uid, "earlier talk")
        page.wait(f"{block(uid)}.querySelector('.chat-msg.ai')")
    page.eval(f"{block('LEAF-003')}.querySelector('.chat-hide').click()")
    enter_reply(page, "LEAF-002")  # an empty chat open before the choice
    page.eval(f"{block('LEAF-001')}.querySelector('.chat-setup').click()")
    for key, value in (("connector", "other"), ("model", "model-b"), ("effort", "high")):
        page.eval(f"document.querySelector('#status-menu [data-chat-{key}=\"{value}\"]').click()")
    assert page.eval(SETUPS) == {"ROOT": None, "LEAF-001": "Other · b · high ▾", "LEAF-002": "Other · b · high ▾", "LEAF-003": None, "LEAF-004": "Echo · a · low ▾"}
    enter_reply(page, "LEAF-003")  # the new conversation of an item with history starts with it too
    assert page.eval(SETUPS)["LEAF-003"] == "Other · b · high ▾"
    page.eval(f"{block('LEAF-003')}.querySelector('.chat-setup').click()")
    page.eval("document.querySelector('#status-menu [data-chat-effort=\"low\"]').click()")  # a choice in any new chat is every other one's
    assert page.eval(SETUPS) == {"ROOT": None, "LEAF-001": "Other · b · low ▾", "LEAF-002": "Other · b · low ▾", "LEAF-003": "Other · b · low ▾", "LEAF-004": "Echo · a · low ▾"}
    send(page, "LEAF-003", "new talk")
    page.wait(f"{block('LEAF-003')}.querySelector('.chat-msg.ai')?.textContent.includes('|new talk|')")  # not the earlier talk's answer, shown until the new one replaces it
    assert page.eval(f"{block('LEAF-003')}.querySelector('.chat-msg.ai').textContent").endswith("|new talk|model-b|low|edit,internet|None")  # sent as shown


def css_color(page, var):
    return page.eval(f"(() => {{ const probe = document.createElement('span'); probe.style.color = 'var({var})'; document.body.append(probe);"
                     " const color = getComputedStyle(probe).color; probe.remove(); return color; })()")


MODES = "[...document.querySelectorAll('.block-ai .chat-mode')].map((el) => [el.textContent, el.getAttribute('aria-checked')])"


class PlainConnector(EchoConnector):
    modes = {"edit": True, "internet": True}


@pytest.mark.syngate("AI_CHAT-011")
@pytest.mark.syngate("AI_CHAT-PERMISSION-EDIT")
@pytest.mark.syngate("AI_CHAT-PERMISSION-INTERNET")
def test_the_permission_switches_show_their_labels_defaults_and_state_colors(server, chrome):
    page = open_chat(server, chrome, echo=EchoConnector(), claude=synthetic.claude_code_connector())
    assert page.eval(MODES) == [["Tree edit", "true"], ["Edit files", "true"], ["Edit", "true"], ["Internet", "true"]]  # the harness's own Tree edit and Edit files permissions head the connector's modes, on; the advanced one is not a pill
    look = "[...document.querySelectorAll('.block-ai .chat-mode')].map((el) => [el.className, getComputedStyle(el).color, getComputedStyle(el.querySelector('.ball')).backgroundColor])"
    accent, dim = css_color(page, "--accent"), css_color(page, "--dim")
    assert [entry[1:] for entry in page.eval(look)] == [[accent, accent]] * 4
    assert [entry[0] for entry in page.eval(look)] == ["pill chat-mode on"] * 4  # one pill class, the state a modifier
    assert page.eval("document.querySelector('.chat-mode[data-chat-mode=\"edit\"]').title") == "Edit: edit hint — allowed in this chat, click to switch"
    page.eval("document.querySelector('.chat-mode[data-chat-mode=\"edit\"]').click()")
    assert page.eval(MODES) == [["Tree edit", "true"], ["Edit files", "true"], ["Edit", "false"], ["Internet", "true"]]
    assert page.eval("[getComputedStyle(document.querySelector('.chat-mode[data-chat-mode=\"edit\"]')).color, getComputedStyle(document.querySelector('.chat-mode[data-chat-mode=\"edit\"] .ball')).backgroundColor]") == [dim, dim]
    send(page, "LEAF-001", "Go.")
    page.wait("document.querySelector('.chat-msg.ai')")
    assert page.eval("document.querySelector('.chat-msg.ai').textContent").endswith("|Go.|model-a|low|internet|None")
    pick(page, "connector", "claude")
    assert page.eval(MODES) == [["Tree edit", "true"], ["Edit files", "true"], ["Internet", "true"]]  # the harness's switches, then the Claude Code connector's own, which has no edit mode
    assert page.eval("[...document.querySelectorAll('.block-ai .chat-mode')].map((el) => el.title.split(' — ')[0])") == [
        "Tree edit: add, edit, move and remove items; reading the tree stays on", f"Edit files: {assassin_ui.PATCH_MODE['hint']}", "Internet: search and fetch the web"]


def advanced_entries(page):
    page.eval("document.querySelector('.chat-advanced').click()")
    assert page.eval("document.getElementById('status-menu').matches(':popover-open')")
    return page.eval("[...document.querySelectorAll('#status-menu [data-chat-mode]')].map((b) => [b.textContent, b.getAttribute('role'), b.getAttribute('aria-checked'), b.title.split(' — ')[0]])")


def pointer_click(page, selector):
    x, y = page.eval(f"(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }})()")
    page.mouse("mouseMoved", x, y, clicks=0, buttons=0)
    page.mouse("mousePressed", x, y)
    page.mouse("mouseReleased", x, y, buttons=0)


class RawCommandEcho(EchoConnector):
    modes = {"bash": False}

    def settings(self):
        return {**super().settings(), "modes": [dict(synthetic.BASH_MODE)]}


@pytest.mark.syngate("AI_CHAT-PERMISSION-WORKFLOWS")
@pytest.mark.syngate("AI_CHAT-PERMISSION-BASH")
def test_the_advanced_list_gathers_the_connectors_own_switches_off_by_default(server, chrome):
    base, app = server
    (app.root / "assassin_settings.json").write_text('{"connections": {"mix": {"label": "MixRoute", "base_url": "http://127.0.0.1:9/v1", "models": ["m"]}}}')
    page = open_chat(server, chrome, echo=EchoConnector(), claude=synthetic.claude_code_connector(), raw=RawCommandEcho("Raw"))
    pill = "(() => { const pill = document.querySelector('#doc .block[data-uid=LEAF-001] .chat-advanced'); return pill && [pill.textContent, pill.className, pill.title]; })()"
    assert page.eval(pill) == ["advanced ▾", "pill chat-advanced", "advanced permissions — Workflows: not allowed; click to switch"]  # off at rest, dim like an off switch
    assert page.eval("getComputedStyle(document.querySelector('.chat-advanced')).color") == css_color(page, "--dim")
    assert advanced_entries(page) == [["○ Workflows", "menuitemcheckbox", "false", "workflows hint"]]
    page.eval("document.querySelector('#status-menu [data-chat-mode=\"workflows\"]').click()")
    page.wait("!document.getElementById('status-menu').matches(':popover-open')")
    page.wait("document.querySelector('.block-ai .chat-advanced.on')")
    assert page.eval(pill)[1:] == ["pill chat-advanced on", "advanced permissions — Workflows: allowed; click to switch"]
    assert page.eval("getComputedStyle(document.querySelector('.chat-advanced')).color") == css_color(page, "--accent")
    assert advanced_entries(page) == [["● Workflows", "menuitemcheckbox", "true", "workflows hint"]]
    page.eval("document.getElementById('status-menu').hidePopover()")
    assert page.eval(MODES) == [["Tree edit", "true"], ["Edit files", "true"], ["Edit", "true"], ["Internet", "true"]]  # the switch row is untouched
    send(page, "LEAF-001", "Go.")
    page.wait("document.querySelector('.chat-msg.ai')")
    assert page.eval("document.querySelector('.chat-msg.ai').textContent").endswith("|Go.|model-a|low|edit,internet,workflows|None")  # the advanced mode travels like any other
    pick(page, "connector", "claude")
    assert advanced_entries(page) == [["○ Raw command", "menuitemcheckbox", "false", "run shell commands"], ["○ Workflows", "menuitemcheckbox", "false", "run workflow scripts"]]  # the Claude Code connector's own, both off
    page.eval("document.querySelector('#status-menu [data-chat-mode=\"bash\"]').click()")
    page.wait("liveOf('LEAF-001').modes.includes('bash')")
    assert page.eval(pill)[2] == "advanced permissions — Raw command: allowed, Workflows: not allowed; click to switch"
    pick(page, "connector", "mix")
    assert advanced_entries(page) == [["○ Raw command", "menuitemcheckbox", "false", "run shell commands"]]  # an API connection lists it too, off

    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').click()")
    enter_reply(page, "ROOT")
    pick(page, "connector", "raw")  # set the default for new chats, not the existing LEAF-001 conversation
    page.eval("document.querySelector('#doc .block[data-uid=ROOT] .chat-hide').click()")
    enter_reply(page, "LEAF-001")
    assert page.eval("liveOf('LEAF-001').connector") == "mix"
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length") == 0
    page.activate()
    advanced = '#doc .block[data-uid="LEAF-001"] .chat-advanced'
    raw = '#status-menu [data-chat-mode="bash"]'
    menu_open = "document.getElementById('status-menu').matches(':popover-open')"

    def toggle(before):
        page.eval(f"document.querySelector({json.dumps(advanced)}).scrollIntoView({{block: 'center'}}); new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))")
        pointer_click(page, advanced)
        page.wait(menu_open)
        assert page.eval(f"document.querySelector({json.dumps(raw)}).getAttribute('aria-checked')") == str(before).lower()
        pointer_click(page, raw)
        page.wait(f"!{menu_open}")
        enabled = not before
        assert page.eval(pill)[1:] == ["pill chat-advanced" + (" on" if enabled else ""),
                                       f"advanced permissions — Raw command: {'allowed' if enabled else 'not allowed'}; click to switch"]
        assert page.eval(f"getComputedStyle(document.querySelector({json.dumps(advanced)})).color") == css_color(page, "--accent" if enabled else "--dim")

    for before in (False, True, False):
        toggle(before)
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-mode[data-chat-mode=patch]').click()")
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-mode[data-chat-mode=patch]').getAttribute('aria-checked')") == "false"
    send(page, "LEAF-001", "Enabled in the fresh chat")
    replies = f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai')"
    page.wait(f"{replies}.length === 1 && {replies}[0].textContent.includes('|Enabled in the fresh chat|')")
    assert page.eval(f"{replies}[0].textContent").split("|")[-2] == "bash"
    assert app.chats["LEAF-001/1"].setup["connector"] == "mix" and "bash" not in app.chats["LEAF-001/1"].setup["modes"]
    toggle(True)
    send(page, "LEAF-001", "Disabled in the live chat")
    page.wait(f"{replies}.length === 2")
    assert page.eval(f"{replies}[1].textContent").split("|")[-2] == ""


MENU_RESUME = "[...document.querySelectorAll('#status-menu [data-chat-resume]')].map((b) => b.dataset.chatResume)"


@pytest.mark.syngate("AI_CHAT-030", "hide")
def test_the_hide_pill_hides_the_chat_whose_conversations_the_active_blocks_drop_down_shows_again(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    role = f"[...{LEAF_BLOCK}.querySelectorAll('.block-ai > button')].filter((el) => el.checkVisibility()).map((el) => [el.className, el.textContent.trim(), getComputedStyle(el).color])[0]"
    assert page.eval(role)[:2] == ["pill chat-hide", "cancel"]  # an open chat without turns: the pill cancels
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-input').value = 'Kept'")
    assert page.eval(role) == ["pill chat-send", "➤ send", css_color(page, "--green")]  # text in the reply line: the pill sends
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.block-ai .chat-send').length") == 1  # the one send of the strip
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-send').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(role)[:2] == ["pill chat-hide", "▴ done"]  # the line emptied by the send, the chat holding a turn
    closer = f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide')"
    assert page.eval(f"[{closer}.textContent, {closer}.tagName, getComputedStyle({closer}).color]") == ["▴ done", "BUTTON", css_color(page, "--dim")]
    page.eval(f"{closer}.click()")
    hidden = f"[{LEAF_BLOCK}.querySelectorAll('.chat-msg').length, {LEAF_BLOCK}.querySelector('.chat-input').placeholder, Boolean({LEAF_BLOCK}.querySelector('.block-ai .chat-hide')), Boolean({LEAF_BLOCK}.querySelector('.block-ai .chat-show'))]"
    assert page.eval(hidden) == [0, REST_HINT, False, False]  # at rest: no pill, no ▾
    show = f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show').click()"
    enter_reply(page, "LEAF-001")
    page.eval(show)
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg').length") == 0 and page.eval(MENU_RESUME) == ["live"]  # over the fresh view the earlier conversation is listed
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"live\"]').click()")
    assert page.eval(f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg')].map((el) => el.className)") == ["chat-msg user", "chat-msg ai"]  # shown once picked
    page.eval(f"{closer}.click()")
    enter_reply(page, "LEAF-001")
    users = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)"
    assert page.eval(users) == []  # activating a hidden chat is the choice of a new conversation
    page.eval(f"{closer}.click()")
    assert page.eval("filedOf('LEAF-001').length") == 0  # shown, never sent: nothing filed
    enter_reply(page, "LEAF-001")
    page.eval(show)
    assert page.eval(MENU_RESUME) == ["live"]
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"live\"]').click()")
    page.eval("(() => { document.querySelector('.chat-setup').click(); document.querySelector('#status-menu [data-chat-reset=\"begin\"]').click(); })()")
    page.wait("filedOf('LEAF-001').length === 1")
    page.eval(f"{closer}.click()")
    assert page.eval(hidden) == [0, REST_HINT, False, False]
    enter_reply(page, "LEAF-001")
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg').length") == 0  # the live conversation is empty, yet ▾ leads to the filed one
    page.eval(show)
    assert page.eval(MENU_RESUME) == ["LEAF-001/1"]  # the empty live conversation, the one shown, is not listed
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"LEAF-001/1\"]').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(users) == ["Kept"] and page.eval("filedOf('LEAF-001').length") == 0  # the one filed conversation resumes once picked
    page.eval(f"{closer}.click()")
    edit_leaf(page, "It shall leaf anew.")
    page.eval("window.confirm = () => { throw new Error('nothing is erased, nothing to confirm'); }")
    page.eval(CTRL_ENTER % "document.querySelector('#doc .block.editing textarea')")
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg:not(.note)').length === 1 && {LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(users) == []  # the old conversation is filed, the statement being the new one's first message
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai').textContent").endswith("|It shall leaf anew.|model-a|low|edit,internet|None")  # a new session, not the old one
    chat = live_chat(base, app, "LEAF-001")
    assert [m["role"] for m in chat["log"]] == ["ai"] and [(c["title"], c["messages"]) for c in filed_chats(base, app, "LEAF-001")] == [("Kept", 2)]


@pytest.mark.syngate("AI_CHAT-CONVERSATIONS", "list")
def test_the_drop_down_of_an_active_block_lists_the_items_other_conversations_over_a_fresh_view_too_to_resume_one(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    hide = f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()"
    show = f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show').click()"
    pill = f"{LEAF_BLOCK}.querySelector('.block-ai .chat-show')"
    send(page, "LEAF-001", "First topic")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(pill) is None  # the one conversation is the one shown: nothing to list
    page.eval(hide)
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Second topic")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval(hide)
    assert page.eval(pill) is None  # never on a block at rest
    enter_reply(page, "LEAF-001")  # a fresh view: the live conversation and the filed one stay reachable
    assert page.eval(f"[{pill}.title, {pill}.textContent, {LEAF_BLOCK}.querySelectorAll('.chat-msg').length]") == ["pick a session of the item — every one is kept", "○▾ 2", 0]  # the mark of the waiting live chat
    page.eval(show)
    entries = "[...document.querySelectorAll('#status-menu [data-chat-resume]')].map((b) => [b.dataset.chatResume, b.getAttribute('role'), b.textContent.split(' · ').slice(0, 2).join(' · ')])"
    assert page.eval("document.getElementById('status-menu').matches(':popover-open')")
    assert page.eval(entries) == [["live", "menuitem", "● Second topic · 2 messages"], ["LEAF-001/1", "menuitem", "○ First topic · 2 messages"]]  # the live one first, then the filed by their addresses
    assert page.eval("[...document.querySelectorAll('#status-menu [data-chat-resume]')].every((b) => /\\d\\d:\\d\\d$/.test(b.textContent))")  # begun today: the time of day closes the entry
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"LEAF-001/1\"]').click()")
    users = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent).join()"
    page.wait(f"{users} === 'First topic'")
    chat = live_chat(base, app, "LEAF-001")
    assert [m["text"] for m in chat["log"] if m["role"] == "user"] == ["First topic"] and [c["title"] for c in filed_chats(base, app, "LEAF-001")] == ["Second topic"]  # swapped
    send(page, "LEAF-001", "Still first")
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === 2")
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai')[1].textContent").endswith("|Still first|model-a|low|edit,internet|session-1")  # the resumed conversation goes on in its session
    page.eval(show)
    assert page.eval(entries) == [["LEAF-001/2", "menuitem", "○ Second topic · 2 messages"]]  # the conversation shown is not listed
    page.eval("document.getElementById('status-menu').hidePopover()")
    page.eval(hide)
    enter_reply(page, "LEAF-001")
    page.eval(show)
    assert page.eval(entries) == [["live", "menuitem", "● First topic · 4 messages"], ["LEAF-001/2", "menuitem", "○ Second topic · 2 messages"]]
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"live\"]').click()")
    assert page.eval(f"[{LEAF_BLOCK}.querySelectorAll('.chat-msg').length, document.getElementById('status-menu').matches(':popover-open')]") == [4, False]  # the live one shows as it is


@pytest.mark.syngate("AI-CHAT")
def test_the_chat_window_opens_under_the_item_and_sends_through_the_chosen_setup(server, chrome):
    page = open_chat(server, chrome)
    assert page.eval(PATHS % "#doc") == ["ROOT", "ROOT/LEAF-001"]  # no separate element: the item's own block expands
    assert page.eval("Boolean(document.querySelector('.block[data-uid=\"LEAF-001\"] .block-chat .chat-input'))")
    assert page.eval(SETUP) == "a · low ▾" and page.eval("document.querySelector('.chat-setup').title").startswith("Echo · model · effort")  # one connector: named in the title only
    pick(page, "model", "model-b")
    pick(page, "effort", "high")
    assert page.eval(SETUP) == "b · high ▾"
    send(page, "LEAF-001", "What is missing?")
    page.wait("document.querySelector('.chat-msg.ai')")
    user, ai = page.eval("[...document.querySelectorAll('.chat-msg')].map((el) => el.textContent.trim())")
    assert user == "What is missing?"
    assert ai.startswith(synthetic.PROMPTS[synthetic.DEFAULT_PROMPT].split("\n", 1)[0].lstrip("# ")) and ai.endswith("@ROOT Root branch@LEAF-001 (active item) It shall leaf.|What is missing?|model-b|high|edit,internet|None")  # the default prompt heads the seed
    send(page, "LEAF-001", "And next?")
    page.wait("document.querySelectorAll('.chat-msg.ai').length === 2")
    assert page.eval("document.querySelectorAll('.chat-msg.ai')[1].textContent").endswith("|And next?|model-b|high|edit,internet|session-1")


def send(page, uid, text):
    page.eval(f"(() => {{ const box = document.querySelector('.block[data-uid=\"{uid}\"]'); box.querySelector('.chat-input').value = '{text}'; box.querySelector('.chat-send').click(); }})()")


CHATTING = "[...document.querySelectorAll('#doc .block.chatting')].map((el) => [el.dataset.uid, el.querySelector('.block-chat .chat-input').tabIndex, Boolean(el.querySelector('.block-ai .chat-hide'))])"


@pytest.mark.syngate("AI_CHAT-MULTI-010", "several")
def test_several_chat_windows_are_open_at_once_each_under_its_own_item(server, chrome):
    page = open_chat(server, chrome)
    enter_reply(page, "ROOT")
    assert page.eval(CHATTING) == [["ROOT", 0, True], ["LEAF-001", 0, True]]
    send(page, "ROOT", "Root?")
    page.wait("document.querySelector('.block[data-uid=\"ROOT\"] .chat-msg.ai')")
    assert page.eval("document.querySelector('.block[data-uid=\"ROOT\"] .chat-msg.ai').textContent").endswith("|Root?|model-a|low|edit,internet|None")
    assert page.eval("document.querySelectorAll('.block[data-uid=\"LEAF-001\"] .chat-msg').length") == 0
    page.eval("document.querySelector('.block[data-uid=\"ROOT\"] .chat-hide').click()")
    assert page.eval(CHATTING) == [["LEAF-001", 0, True]]


def reload(page):
    page.tab.reload()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            if page.eval("Boolean(document.querySelector('#tree [data-uid=\"LEAF-001\"]'))"):
                return
        except (RuntimeError, AssertionError):
            pass
        time.sleep(0.05)
    raise AssertionError("the page never came back after reload")


@pytest.mark.syngate("AI_CHAT-030", "history")
def test_a_chat_keeps_its_history_while_hidden_and_shows_it_again_on_its_item(server, chrome):
    page = open_chat(server, chrome)
    send(page, "LEAF-001", "First")
    page.wait("document.querySelector('.chat-msg.ai')")
    page.eval("document.querySelector('.block-ai .chat-hide').click()")
    assert page.eval("document.querySelectorAll('.chat-msg').length") == 0
    enter_reply(page, "LEAF-001")
    page.eval("document.querySelector('#doc .block[data-uid=\"LEAF-001\"] .chat-show').click()")
    page.eval("document.querySelector('#status-menu [data-chat-resume=\"live\"]').click()")
    kinds = "[...document.querySelectorAll('.block[data-uid=\"LEAF-001\"] .chat-msg')].map((el) => el.className)"
    assert page.eval(kinds) == ["chat-msg user", "chat-msg ai"]
    send(page, "LEAF-001", "Second")
    page.wait("document.querySelectorAll('.chat-msg.ai').length === 2")
    assert page.eval("document.querySelectorAll('.chat-msg.ai')[1].textContent").endswith("|Second|model-a|low|edit,internet|session-1")  # the session goes on
    reload(page)
    page.wait("document.querySelector('.block[data-uid=\"LEAF-001\"] .chat-msg.ai')")
    assert page.eval(kinds) == ["chat-msg user", "chat-msg ai", "chat-msg user", "chat-msg ai"]
    assert page.eval(CHATTING) == [["LEAF-001", 0, True]]


class ReleasedConnector(EchoConnector):
    """Answers each message only once the test releases it, so exchanges overlap in the order the test dictates."""

    def __init__(self):
        super().__init__()
        self.gates = {}

    def release(self, text):
        self.gates.setdefault(text, threading.Event()).set()

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        text = heard(text)
        assert self.gates.setdefault(text, threading.Event()).wait(10), f"{text} was never released"
        return f"reply to {text} in {session}", f"session-{text}"


@pytest.mark.syngate("AI_CHAT-MULTI-010", "parallel")
def test_chats_of_different_items_run_their_exchanges_in_parallel(server, chrome):
    echo = ReleasedConnector()
    page = open_chat(server, chrome, echo=echo)
    enter_reply(page, "ROOT")
    log = "[...document.querySelectorAll('.block[data-uid=\"%s\"] .chat-msg:not(.note)')].map((el) => el.className.replace('chat-msg ', '') + ':' + el.textContent.trim())"
    replies = "document.querySelectorAll('.block[data-uid=\"%s\"] .chat-msg.ai').length === %d"
    waiting = "Boolean(document.querySelector('.block[data-uid=\"%s\"] .chat-msg.note'))"
    send(page, "ROOT", "root-one")
    send(page, "LEAF-001", "leaf-one")
    echo.release("root-one")
    page.wait(replies % ("ROOT", 1))
    send(page, "ROOT", "root-two")
    echo.release("root-two")
    page.wait(replies % ("ROOT", 2))
    assert page.eval(log % "LEAF-001") == ["user:leaf-one"] and page.eval(waiting % "LEAF-001")
    echo.release("leaf-one")
    page.wait(replies % ("LEAF-001", 1))
    send(page, "LEAF-001", "leaf-two")
    echo.release("leaf-two")
    page.wait(replies % ("LEAF-001", 2))
    assert page.eval(log % "ROOT") == ["user:root-one", "ai:reply to root-one in None", "user:root-two", "ai:reply to root-two in session-root-one"]
    assert page.eval(log % "LEAF-001") == ["user:leaf-one", "ai:reply to leaf-one in None", "user:leaf-two", "ai:reply to leaf-two in session-leaf-one"]
    assert not page.eval(waiting % "ROOT") and not page.eval(waiting % "LEAF-001")


BLOCK_LOG = "[...document.querySelectorAll('.block[data-path=\"%s\"] .chat-msg:not(.note)')].map((el) => el.className.replace('chat-msg ', '') + ':' + el.textContent.trim())"


@pytest.mark.syngate("AI_CHAT-MULTI-010", "singleton")
def test_an_item_has_one_chat_shown_the_same_at_every_occurrence_and_in_every_tab(server, chrome, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "BR-001", "Branch\n", parents=("ROOT",), header="Branch")
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT", "BR-001"), header="First leaf", tests=None)
    page = item_page(server, chrome)
    first, second = "ROOT/LEAF-001", "ROOT/BR-001/LEAF-001"
    block = "document.querySelector('.block[data-path=\"%s\"]')"
    page.wait(block % second)
    page.eval(f"{block % first}.querySelector('.block-handle').click()")
    page.eval(f"(() => {{ const box = {block % first}; box.querySelector('.chat-input').value = 'Hello'; box.querySelector('.chat-send').click(); }})()")
    page.wait(f"{block % first}.querySelector('.chat-msg.ai')")
    assert page.eval(f"[{block % second}.classList.contains('chatting'), Boolean({block % second}.querySelector('.block-ai .chat-show'))]") == [False, False]
    page.eval(f"{block % second}.querySelector('.block-handle').click()")
    assert page.eval(BLOCK_LOG % second) == page.eval(BLOCK_LOG % first) and page.eval(BLOCK_LOG % first)[0] == "user:Hello"
    page.eval(f"(() => {{ const box = {block % second}; box.querySelector('.chat-input').value = 'Again'; box.querySelector('.chat-send').click(); }})()")
    page.wait(f"{block % second}.querySelectorAll('.chat-msg.ai').length === 2")
    assert page.eval(BLOCK_LOG % first) == page.eval(BLOCK_LOG % second) and page.eval(BLOCK_LOG % first)[3].endswith("|Again|model-a|low|edit,internet|session-1")
    other = Page(chrome, f"{base}/?token={app.token}")
    other.wait(f"{block % first} && liveOf('LEAF-001')?.log.length === 4")
    other.eval(f"{block % first}.querySelector('.block-handle').click()")  # shown nowhere in this tab: a fresh view, the live chat behind its ▾
    other.eval(f"{block % first}.querySelector('.block-ai .chat-show').click()")
    other.eval("document.querySelector('#status-menu [data-chat-resume=\"live\"]').click()")
    assert other.eval(BLOCK_LOG % first) == page.eval(BLOCK_LOG % first)
    other.eval(f"(() => {{ const box = {block % first}; box.querySelector('.chat-input').value = 'From the other tab'; box.querySelector('.chat-send').click(); }})()")
    other.wait(f"{block % first}.querySelectorAll('.chat-msg.ai').length === 3")
    page.activate()  # a tab brought back to the front catches up with the chat
    page.wait(f"{block % first}.querySelectorAll('.chat-msg.ai').length === 3")
    assert page.eval(BLOCK_LOG % first)[4] == "user:From the other tab" and page.eval(BLOCK_LOG % first) == other.eval(BLOCK_LOG % first)


@pytest.mark.syngate("AI_CHAT-MULTI-010", "turn_keys")
def test_turns_are_addressed_by_session_and_number_and_a_session_runs_one_turn_at_a_time(server):
    base, app = server
    gated = SteppingConnector()
    app.connectors = {"echo": gated}
    setup = {"connector": "echo", "model": "model-a", "effort": "low", "modes": []}
    status, started = call(base, app, "/api/turn", {"uid": "LEAF-001", "text": "Slow one", **setup})
    assert (status, started["turn"], started["chat"]["turn"], started["chat"]["log"]) == (200, "LEAF-001/1:1", "LEAF-001/1:1", [{"role": "user", "text": "Slow one"}])
    with pytest.raises(urllib.error.HTTPError) as refused:
        call(base, app, "/api/turn", {"uid": "LEAF-001", "text": "Meanwhile", **setup})
    assert refused.value.code == 409
    assert call(base, app, "/api/turn", {"uid": "ROOT", "text": "Other item", **setup})[1]["turn"] == "ROOT/1:1"
    with pytest.raises(urllib.error.HTTPError) as bare:
        call(base, app, "/api/turn/1")
    assert bare.value.code == 404
    deadline = time.monotonic() + 5
    while not all(call(base, app, f"/api/turn/{key}")[1].get("steps") for key in ("LEAF-001/1:1", "ROOT/1:1")) and time.monotonic() < deadline:
        time.sleep(0.02)
    running = call(base, app, "/api/turn/LEAF-001/1:1")[1]
    assert running["running"] and [(step["kind"], step["input"], step["result"]) for step in running["steps"]] == [("tool", {"file_path": "Slow one"}, "read")]
    assert running["steps"][0]["at"] >= 0.5 and live_chat(base, app, "LEAF-001")["steps"] == running["steps"]
    version = call(base, app, "/api/chats")[1]["version"]
    assert call(base, app, f"/api/chats?since={version}&wait=0.3")[1]["version"] == version  # nothing changed: the wait runs out
    gated.release.set()
    assert call(base, app, f"/api/chats?since={version}&wait=5")[1]["version"] > version  # one long poll awaits the turns' end, however many run
    assert call(base, app, "/api/turn/LEAF-001/1:1?wait=5")[1]["running"] is False
    assert call(base, app, "/api/turn/ROOT/1:1?wait=5")[1]["running"] is False
    chats = call(base, app, "/api/chats")[1]["chats"]
    assert [m["role"] for m in chats["LEAF-001/1"]["log"]] == ["user", "ai"] and chats["LEAF-001/1"]["turn"] is None
    assert chats["LEAF-001/1"]["log"][-1]["steps"] == running["steps"] and "steps" not in chats["LEAF-001/1"]
    assert call(base, app, "/api/turn", {"uid": "LEAF-001", "text": "Next", **setup})[1]["turn"] == "LEAF-001/1:2"


def linked_page(server, chrome):
    """The page with LEAF-001 linking docs/GUIDE.md, which links NOTES.md next to it -- a file LEAF-001 lists in its sources, as a file
    view serves only what its item links or lists."""
    base, app = server
    docs = app.root / "docs"
    docs.mkdir()
    (docs / "GUIDE.md").write_text("# Guide\n\nSee [the notes](NOTES.md).\n")
    (docs / "NOTES.md").write_text("# Notes\n")
    (app.syngate_dir / "LEAF-001.yml").write_text("---\nparents: [ROOT]\ntest: ~\nsources: [docs/NOTES.md]\n---\nIt shall leaf, see [the guide](docs/GUIDE.md).\n")
    page = item_page(server, chrome)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink')")
    return page


GUIDE = f"{LEAF_BLOCK}.querySelector('.file-view[data-file=\"docs/GUIDE.md\"]')"
NOTES = f"{LEAF_BLOCK}.querySelector('.file-view[data-file=\"docs/NOTES.md\"]')"


@pytest.mark.syngate("ASSASSIN-UI-STYLE-SOURCE", "styles")
def test_the_panes_carry_no_inline_styles_and_border_mounted_controls_share_one_look(server, chrome):
    page = linked_page(server, chrome)
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Hi")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink').click()")
    page.wait(f"{GUIDE} && {GUIDE}.querySelector('.md')")
    assert page.eval("document.querySelectorAll('#tree [style], #doc [style]').length") == 0
    looks = "(() => { const seen = new Set(); for (const el of document.querySelectorAll('%s')) { const s = getComputedStyle(el);" \
            " seen.add([s.borderTopStyle, s.borderTopWidth, s.borderTopLeftRadius, s.paddingLeft, s.paddingRight, s.fontSize, s.fontFamily].join()); } return [...seen]; })()"
    assert page.eval("document.querySelectorAll('#doc .block-foot .pill, #doc .sub-foot .pill').length") >= 7  # send with setup, four permissions, hide, file name
    assert len(page.eval(looks % "#doc .block-foot .pill, #doc .sub-foot .pill")) == 1  # one pill shape, whatever the pill is for
    assert page.eval("document.querySelectorAll('#doc .file-view > .tools button').length") >= 1  # the file view's close: the tree row has no tools, its menu is a right click
    assert len(page.eval(looks % "#doc .file-view > .tools button")) == 1  # one icon-button shape
    assert page.eval("document.querySelectorAll('#doc .msg-tools button').length") >= 6
    assert len(page.eval(looks % "#doc .msg-tools button, #sel-tools button")) == 1  # one border-mark shape, the selection's marks included
    page.eval("CSS.supports = () => false")  # a browser without field-sizing: the editor grows by rows, never by an inline height
    edit_leaf(page, "It shall leaf\\nover three\\nlines.")
    assert page.eval("[document.querySelectorAll('#tree [style], #doc [style]').length, document.querySelector('#doc .block.editing textarea').rows]") == [0, 3]


REST = "(() => { const block = %s, frame = block.querySelector('.block-frame'), s = getComputedStyle(frame), body = block.querySelector('.block-body').getBoundingClientRect();" \
       " return [[s.borderTopWidth, s.borderLeftWidth, s.borderBottomWidth], Math.round(block.getBoundingClientRect().bottom - body.bottom - parseFloat(s.paddingBottom)) <= 1," \
       " getComputedStyle(block.querySelector('.block-handle')).visibility," \
       " [...block.querySelectorAll('.block-foot button, .block-chat button, .chat-input')].filter((el) => el.checkVisibility({ visibilityProperty: true })).length]; })()"
# The gap from the text of the root's block to the text of the leaf's below it, in lines of the text.
GAP = "(() => { const above = document.querySelector('#doc .block[data-uid=\"ROOT\"] .block-text'), below = %s.querySelector('.block-text');" \
      " return (below.getBoundingClientRect().top - above.getBoundingClientRect().bottom) / parseFloat(getComputedStyle(below).lineHeight); })()"


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-BLOCK-REST")
def test_a_block_at_rest_holds_only_its_text_and_label_shows_no_control_on_hover_and_follows_the_last_at_a_paragraphs_spacing(server, chrome):
    page = item_page(server, chrome)
    rest, frame = REST % LEAF_BLOCK, ["0px", "0px", "0px"]
    settled = lambda handle: page.wait(f"JSON.stringify({rest}) === {json.dumps(json.dumps([frame, True, handle, 0], separators=(',', ':')))}")  # no frame, no room below the text, no control
    settled("hidden")
    assert 0 <= page.eval(GAP % LEAF_BLOCK) < 0.5  # blocks at rest follow one another as paragraphs do, no blank line between
    x, y = page.eval(f"(() => {{ const r = {LEAF_BLOCK}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    page.mouse("mouseMoved", x, y, buttons=0)
    settled("visible")  # hovered: the handle alone
    page.mouse("mouseMoved", 1, 1, buttons=0)
    settled("hidden")
    page.eval("select('LEAF-001', 'ROOT/LEAF-001', { focus: 'block' })")
    settled("visible")  # holding the focus
    page.eval(f"{LEAF_BLOCK}.blur()")
    settled("hidden")  # selected alone is not active
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Kept")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval("document.activeElement.blur()")
    assert page.eval(rest)[2] == "visible"  # active: the handle stays
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').click()")
    settled("visible")  # back at rest with a chat behind it, the block holding the focus: the handle alone, no ▾
    page.eval(f"{LEAF_BLOCK}.blur()")
    settled("hidden")
    page.mouse("mouseMoved", x, y, buttons=0)
    settled("visible")  # hovered: still no control
    assert 0 <= page.eval(GAP % LEAF_BLOCK) < 0.5


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-HANDLE")
def test_the_handle_is_the_line_at_the_blocks_left_edge_activating_a_block_at_rest_with_a_new_conversation_and_fitting_it_on_a_double_click(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n" + "\n\n".join(f"Line {i} of a long root statement." for i in range(45)) + "\n", parents=())
    page = item_page(server, chrome)
    handle = f"{LEAF_BLOCK}.querySelector('.block-handle')"
    look = f"(() => {{ const h = {handle}, at = h.getBoundingClientRect(), block = {LEAF_BLOCK}.getBoundingClientRect(), text = {LEAF_BLOCK}.querySelector('.block-body').getBoundingClientRect();" \
           f" const frame = getComputedStyle({LEAF_BLOCK}.querySelector('.block-frame')), line = getComputedStyle(h, '::before');" \
           " return [h.tagName, Boolean(h.getAttribute('aria-label')), Math.abs(at.left - block.left) < 1, at.right <= text.left + 1 && at.right > block.left + 8, Math.abs(at.top - block.top) < 1 && Math.abs(at.bottom - block.bottom) < 1," \
           " line.width, Math.abs(parseFloat(line.left)) < 1, ['Top', 'Right', 'Bottom', 'Left'].map((side) => frame['border' + side + 'Width']).join()]; })()"
    assert page.eval(look) == ["BUTTON", True, True, True, True, "1px", True, "0px,0px,0px,0px"]  # the line at the left edge and the strip up to the text, no rectangle
    active = f"[{LEAF_BLOCK}.classList.contains('chatting'), {LEAF_BLOCK}.querySelector('.chat-input').checkVisibility(), Boolean({LEAF_BLOCK}.querySelector('.block-ai .chat-setup')?.checkVisibility())]"
    log = f"{LEAF_BLOCK}.querySelectorAll('.chat-log .chat-msg').length"
    focused = f"document.activeElement === {LEAF_BLOCK}.querySelector('.chat-input')"
    page.eval(f"{handle}.click()")
    assert page.eval(active) == [True, True, True] and page.eval(focused)  # activated: the reply line holding the focus and the chat controls
    page.eval(f"{handle}.click()")
    assert page.eval(active) == [True, True, True]  # a click on an active block's handle changes nothing
    send(page, "LEAF-001", "Hello")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai') && !{LEAF_BLOCK}.querySelector('.block-ai .chat-stop')")
    shown = page.eval(log)
    page.eval(f"{handle}.click()")
    assert page.eval(active) == [True, True, True] and page.eval(log) == shown >= 2  # nor while it shows a conversation
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval(active) == [False, False, False]  # back at rest by its done pill
    page.eval(f"{handle}.click()")
    assert page.eval(active) == [True, True, True] and page.eval(log) == 0 and page.eval(focused)  # a new conversation, the focus in its reply line
    assert page.eval(f"Boolean({LEAF_BLOCK}.querySelector('.block-ai .chat-show'))")  # the earlier one behind its ▾

    # The top and the bottom of the block's margin box from the panel's top and bottom edges, in the panel's own scroll coordinates, and the panel's visible height.
    edge = f"(() => {{ const pane = document.getElementById('doc-pane'), block = {LEAF_BLOCK}, css = getComputedStyle(block);" \
           " return [block.offsetTop - parseFloat(css.marginTop) - pane.scrollTop, block.offsetTop + block.offsetHeight + parseFloat(css.marginBottom) - pane.scrollTop - pane.clientHeight, pane.clientHeight]; })()"

    def place(at):  # the panel scrolled so that the block's top stands `at` from its top edge
        page.eval(f"document.getElementById('doc-pane').scrollTop += {edge}[0] - {at}")
        page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")

    def dbl():  # a real double click of the mouse on the handle, level with the block's first line
        x, y = page.eval(f"(() => {{ const r = {handle}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + Math.min(r.height / 2, 12)]; }})()")
        page.mouse("mouseMoved", x, y, buttons=0)
        page.mouse("mousePressed", x, y)
        page.mouse("mouseReleased", x, y)
        page.mouse("mousePressed", x, y, clicks=2)
        page.mouse("mouseReleased", x, y, clicks=2)
        page.eval("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 0))))")

    view = page.eval(edge)[2]
    place(view - 60)
    assert page.eval(edge)[1] > 0  # the foot below the bottom edge
    dbl()
    assert page.eval(active) == [True, True, True] and abs(page.eval(edge)[1]) <= 1  # fitted as the chat's fit does: the margin box ending at the edge
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-hide').click()")
    assert page.eval(active) == [False, False, False]
    place(20)
    dbl()
    fit = page.eval(edge)
    assert page.eval(active) == [True, True, True] and fit[0] >= 0 and fit[1] <= 1  # on a block at rest, the first click activates it, the second fits it
    assert page.errors == []


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-FILE-PLACEMENT")
def test_a_referenced_file_opens_inside_the_block_of_the_item_that_references_it(server, chrome):
    page = linked_page(server, chrome)
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink').click()")
    page.wait(f"{GUIDE} && {GUIDE}.querySelector('.md')")
    assert page.eval("[...document.querySelectorAll('#doc .block')].map((el) => el.dataset.path)") == ["ROOT", "ROOT/LEAF-001"]  # no block of its own
    assert page.eval(f"[{GUIDE}.dataset.path, {GUIDE}.parentElement.className, Boolean({LEAF_BLOCK}.contains({GUIDE}))]") == ["ROOT/LEAF-001#docs/GUIDE.md", "block-files", True]
    page.eval(f"{GUIDE}.querySelector('a.filelink').click()")
    page.wait(f"{NOTES} && {NOTES}.querySelector('.md')")
    assert page.eval(f"[{NOTES}.dataset.path, {GUIDE}.contains({NOTES})]") == ["ROOT/LEAF-001#docs/GUIDE.md#docs/NOTES.md", True]  # nested below its link's view
    page.eval(f"{GUIDE}.querySelector(':scope > .sub-body .md').dispatchEvent(new MouseEvent('dblclick', {{ bubbles: true }}))")
    assert page.eval(f"[state.editing, Boolean({GUIDE}.querySelector(':scope > .sub-body textarea')), {LEAF_BLOCK}.classList.contains('editing')]") == ["ROOT/LEAF-001#docs/GUIDE.md", True, False]
    page.eval(f"{NOTES}.querySelector('[data-act=\"close\"]').click()")
    assert page.eval(f"[Boolean({NOTES}), Boolean({GUIDE})]") == [False, True]
    page.eval(f"{GUIDE}.querySelector('[data-act=\"close\"]').click()")
    assert page.eval(f"[Boolean({GUIDE}), state.editing]") == [False, None]


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-SUBELEMENTS")
def test_sub_elements_are_delimited_by_rules_and_shifts_with_their_tools_on_their_edge(server, chrome):
    page = linked_page(server, chrome)
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Hi")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink').click()")
    page.wait(f"{GUIDE} && {GUIDE}.querySelector('.md')")
    edges = "(() => { const s = getComputedStyle(%s); return [s.borderTopStyle, s.borderBottomStyle, s.borderLeftStyle, s.borderRightStyle, parseFloat(s.marginLeft) > 0]; })()"
    assert page.eval(edges % GUIDE) == ["solid", "solid", "none", "none", True]
    assert page.eval(edges % f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")[:4] == ["none", "none", "none", "none"]
    place = f"(() => {{ const view = {GUIDE}, tools = view.querySelector(':scope > .tools').getBoundingClientRect(), box = view.getBoundingClientRect()," \
            f" name = view.querySelector('.sub-foot .pill').getBoundingClientRect();" \
            " return [tools.left - box.left < 4, Math.abs(tools.top - box.top) < parseFloat(getComputedStyle(view).lineHeight), Math.abs(name.top + name.height / 2 - box.bottom) < name.height]; })()"
    assert page.eval(place) == [True, True, True]  # tools at the left edge level with the first line, the file name on the bottom rule


@pytest.mark.syngate("ASSASSIN-UI-TREE-SPLITTER")
def test_the_splitter_resizes_the_outline_and_double_click_resets_it(page):
    width = "Math.round(document.getElementById('tree-pane').getBoundingClientRect().width)"
    default = page.eval(width)
    x, y = page.eval("(() => { const r = document.getElementById('splitter').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    target = x - 60.5  # the splitter's centre sits on a half pixel
    page.mouse("mousePressed", x, y)
    page.mouse("mouseMoved", target, y)
    page.mouse("mouseReleased", target, y)
    assert page.eval(width) == round(target) != default
    assert page.eval("sessionStorage.getItem('assassin-tree-width')") == str(round(target))
    page.mouse("mousePressed", target + 2, y, clicks=2)
    page.mouse("mouseReleased", target + 2, y, clicks=2)
    assert page.eval(width) == default and page.eval("sessionStorage.getItem('assassin-tree-width')") is None
    assert 18 * 16 <= default <= 40 * 16 and default == round(0.3 * page.eval("innerWidth"))  # the default follows the window within its limits
    page.eval("document.getElementById('splitter').focus()")
    page.eval(KEY % ("document.getElementById('splitter')", "ArrowLeft"))
    assert page.eval(width) == default - 16 and page.eval("state.selected") is None  # the arrows move the splitter, not the selection
    page.eval(KEY % ("document.getElementById('splitter')", "ArrowRight"))
    assert page.eval(width) == default


SPAN = "(() => { const pane = document.getElementById('doc-pane'), doc = document.getElementById('doc').getBoundingClientRect(), box = pane.getBoundingClientRect(), s = getComputedStyle(pane);" \
       " const left = box.left + pane.clientLeft + parseFloat(s.paddingLeft), right = box.left + pane.clientLeft + pane.clientWidth - parseFloat(s.paddingRight);" \
       " return [Math.abs(doc.left - left) < 1, Math.abs(doc.right - right) < 1, parseFloat(s.paddingLeft) < parseFloat(s.paddingRight), Math.round(doc.width)]; })()"


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-WIDTH")
def test_the_document_fills_the_width_the_splitter_leaves_with_a_left_margin_narrower_than_the_right(page):
    page.tab.set_viewport_size({"width": 1920, "height": 900})
    page.wait("innerWidth === 1920")
    wide = page.eval(SPAN)
    assert wide[:3] == [True, True, True]
    splitter = "document.getElementById('splitter')"
    page.eval(f"{splitter}.focus()")
    for _ in range(10):
        page.eval(KEY % (splitter, "ArrowLeft"))
    narrowed = page.eval(SPAN)
    assert narrowed[:3] == [True, True, True] and narrowed[3] == wide[3] + 160  # the outline gave up 160px, the document took them all
    page.eval("setTreeWidth(0)")
    page.tab.set_viewport_size({"width": 1280, "height": 900})
    page.wait("innerWidth === 1280")


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-SOURCES")
def test_the_source_list_is_a_shrink_wrapped_box_under_the_label_the_text_wraps_around_scrolling_or_collapsing_to_an_expandable_panel_by_its_room(server, chrome):
    base, app = server
    sources = [f"src/{'x' * (3 + i)}.py" for i in range(14)]  # links of growing length

    def write(text, count=14):
        (app.syngate_dir / "LEAF-001.yml").write_text("---\nparents: [ROOT]\ntest: ~\nsources: [" + ", ".join(sources[:count]) + "]\n---\n" + text + "\n")

    write("Short\n\nIt shall leaf.")
    page = item_page(server, chrome)
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.block-sources a').length === 14")
    look = ("(() => { const block = %s, body = block.querySelector('.block-body'), box = block.querySelector('.block-sources'), more = box.querySelector('.sources-more'), s = getComputedStyle(box),"
            " at = box.getBoundingClientRect(), label = block.querySelector('legend').getBoundingClientRect(), bb = body.getBoundingClientRect(), text = block.querySelector('.block-text'), tb = text.getBoundingClientRect(),"
            " shown = [...box.querySelectorAll('a')].filter((a) => a.checkVisibility()), rects = shown.map((a) => a.getBoundingClientRect()), compact = box.classList.contains('compact'),"
            " span = (a) => { const r = document.createRange(); r.selectNodeContents(a); return r.getBoundingClientRect().width; }, content = at.left + box.clientWidth, mr = more.getBoundingClientRect(),"
            " lines = []; for (const walker = document.createTreeWalker(text, NodeFilter.SHOW_TEXT), n = walker; n.nextNode();) { const r = document.createRange(); r.selectNodeContents(n.currentNode); lines.push(...r.getClientRects()); }"
            " box.scrollTop = 1e6; const scrolled = box.scrollTop > 0; box.scrollTop = 0;"
            " return {gap: Math.round((at.top - label.bottom) * 10) / 10, edge: Math.abs(at.right - label.right) < 1, flush: bb.height <= tb.height + 1, inside: at.bottom <= bb.bottom + 0.5,"
            " lines: rects.length > 0 && rects.every((r, i) => !i || r.top >= rects[i - 1].bottom - 1), shown: rects.length,"
            " compact, handle: more.checkVisibility() && mr.right <= at.right + 0.5,"
            " scrolls: ['auto', 'scroll'].includes(s.overflowY) && box.scrollHeight > box.clientHeight && scrolled,"
            " beside: lines.every((r) => r.bottom <= at.top + 1 || r.top >= at.bottom - 1 || r.right <= at.left + 0.5) && lines.some((r) => r.top < at.top),"
            " below: lines.some((r) => r.top >= at.bottom - 1 && r.right > at.left + 20),"
            " fit: shown.every((a, i) => Math.abs(rects[i].width - span(a)) < 1.5),"
            " align: compact ? Math.abs(mr.right - at.right) < 1 && mr.left - rects[0].right > 0 && mr.left - rects[0].right < 6 : rects.every((r) => Math.abs(r.right - content) < 1.5) && rects.some((r) => r.width < box.clientWidth - 1),"
            " wrap: compact ? at.width >= rects[0].width + mr.width - 1 : Math.abs(box.clientWidth - Math.max(...rects.map((r) => r.width))) < 1.5,"
            " bare: ['paddingLeft', 'paddingRight', 'borderLeftWidth', 'borderRightWidth'].every((k) => s[k] === '0px')}; })()") % LEAF_BLOCK
    panel_js = ("(() => { const box = %s.querySelector('.block-sources'), rest = box.querySelector(':scope > .sources-rest'), at = box.getBoundingClientRect(), r = rest.getBoundingClientRect(),"
             " first = box.querySelector(':scope > a').getBoundingClientRect(), rows = [...rest.querySelectorAll('a')].map((a) => a.getBoundingClientRect()), up = box.classList.contains('up');"
             " return {open: box.classList.contains('open') && rest.checkVisibility(), up, seam: Math.abs(r.left - at.left) < 1 && Math.abs(r.right - at.right) < 1 && Math.abs(up ? r.bottom - at.top : r.top - at.bottom) < 1.5,"
             " each: rows.length === %d && rows.every((x) => Math.abs(x.right - first.right) < 1.5) && rows.every((x) => up ? x.bottom <= first.top + 1 : x.top >= first.bottom - 1),"
             " hit: [...rest.querySelectorAll('a'), box.querySelector(':scope > a')].every((a) => { const r = a.getBoundingClientRect(); return a.contains(document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2)); }),"
             " padded: Math.min(...rows.map((x) => x.left)) - r.left >= 6 && (up ? Math.min(...rows.map((x) => x.top)) - r.top >= 4 && at.bottom - first.bottom >= 4 : r.bottom - Math.max(...rows.map((x) => x.bottom)) >= 4),"
             " uncut: [...rest.querySelectorAll('a'), box.querySelector(':scope > a')].every((a) => a.scrollWidth <= a.clientWidth + 1),"
             " once: box.querySelectorAll('a').length === %d}; })()")
    panel = lambda count: panel_js % (LEAF_BLOCK, count - 1, count)  # the expanded panel's rows, drawn and reachable by the pointer
    handle, box = f"{LEAF_BLOCK}.querySelector('.sources-more')", f"{LEAF_BLOCK}.querySelector('.block-sources')"
    frame = "new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))"

    def press(element):
        """A real click at the middle of the element, the pointer first moved over it: nothing may cover it there."""
        x, y = page.eval(f"(() => {{ const r = {element}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
        assert page.eval(f"{element}.contains(document.elementFromPoint({x}, {y}))"), "the element is covered at its middle"
        page.mouse("mouseMoved", x, y)
        page.mouse("mousePressed", x, y)
        page.mouse("mouseReleased", x, y)

    page.wait(f"{box}.classList.contains('compact')")
    short = page.eval(look)
    assert 0 <= short.pop("gap") <= 6  # a minimal gap under the label
    short.pop("below")
    assert short == {"edge": True, "flush": True, "inside": True, "lines": True, "shown": 1, "compact": True, "handle": True, "scrolls": False, "beside": True,
                     "fit": True, "align": True, "wrap": True, "bare": True}  # no room for two lines: a one-row panel, the first link and the handle, no height added
    press(handle)
    page.wait(f"{box}.classList.contains('open')")
    assert page.eval(panel(14)) == {"open": True, "up": False, "seam": True, "each": True, "hit": True, "padded": True, "uncut": True, "once": True}  # the same panel expanded: the others joined under the first, every source once
    page.eval(f"{box}.querySelector(':scope > .sources-rest a').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.file-view[data-file=\"src/xxxx.py\"]')")
    assert page.eval(f"{box}.classList.contains('open')") is False  # a pick opens the file in the block and folds the panel
    try:
        page.eval(f"{LEAF_BLOCK}.querySelector('.file-view [data-act=\"close\"]').click()")
        page.eval("document.querySelector('#doc .block[data-uid=\"ROOT\"] .block-body').style.minHeight = '500px'")  # a tall block above: room above the handle
        foot = round(page.eval(f"{handle}.getBoundingClientRect().bottom")) + 20  # a window ending just below the handle: no room below it
        page.tab.set_viewport_size({"width": 1280, "height": foot})
        page.wait(f"innerHeight === {foot}")
        page.eval(frame)
        press(handle)
        page.wait(f"{box}.classList.contains('open')")
        assert page.eval(panel(14)) == {"open": True, "up": True, "seam": True, "each": True, "hit": True, "padded": True, "uncut": True, "once": True}  # no room below: expanded upwards
        page.eval("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))")
        assert page.eval(f"{box}.classList.contains('open')") is False
    finally:
        page.tab.set_viewport_size({"width": 1280, "height": 900})
        page.wait("innerHeight === 900")
    write("Medium\n\n" + " ".join(["It shall leaf and keep a long statement running down the page."] * 8))
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text').textContent.startsWith('Medium') && !{box}.classList.contains('compact')")
    medium = page.eval(look)
    assert 0 <= medium.pop("gap") <= 6
    medium.pop("below")
    assert medium == {"edge": True, "flush": True, "inside": True, "lines": True, "shown": 14, "compact": False, "handle": False, "scrolls": True, "beside": True,
                      "fit": True, "align": True, "wrap": True, "bare": True}  # room for more than one line: every link, right-aligned in a box as wide as the longest, scrolling
    write("Long\n\n" + " ".join(["It shall leaf and keep a long statement running down the page."] * 40), 3)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text').textContent.startsWith('Long') && {LEAF_BLOCK}.querySelectorAll('.block-sources a').length === 3")
    long = page.eval(look)
    assert 0 <= long.pop("gap") <= 6
    assert long == {"edge": True, "flush": True, "inside": True, "lines": True, "shown": 3, "compact": False, "handle": False, "scrolls": False, "beside": True, "below": True,
                    "fit": True, "align": True, "wrap": True, "bare": True}  # a short list in a tall block: the text runs beside it, then beneath it at full width
    write("File view\nopens a linked project file inline as rendered markdown, verbatim text, an image preview or a native audio player. Only markdown is editable.", 2)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text').textContent.startsWith('File view') && {LEAF_BLOCK}.querySelectorAll('.block-sources a').length === 2 && {box}.classList.contains('compact')")
    press(handle)  # a statement of two lines and two sources: the handle expands the panel with the second, and folds it again
    page.wait(f"{box}.classList.contains('open')")
    assert page.eval(panel(2)) == {"open": True, "up": False, "seam": True, "each": True, "hit": True, "padded": True, "uncut": True, "once": True}
    press(handle)
    assert page.eval(f"{box}.classList.contains('open')") is False


class CallsConnector(EchoConnector):
    """Answers the given replies in order, the last one again and again, whatever the question."""

    def __init__(self, *replies):
        super().__init__()
        self.replies = list(replies)

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        return (self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]), "session-2"


def _chat(server, *replies, uid="ROOT"):
    base, app = server
    app.connectors = {"echo": CallsConnector(*replies)}
    return call(base, app, "/api/chat", {"uid": uid, "connector": "echo", "model": "model-a", "effort": "low", "modes": ["tree"], "text": "Go."})


@pytest.mark.syngate("AI_CHAT-040")
def test_a_tree_call_answer_is_applied_to_the_tree_with_or_without_text_beside_its_calls(server, syngate_tree):
    syngate_dir, _ = syngate_tree
    calls = [{"tool": "add", "uid": "NEW-001", "description": "New branch\n\nIt groups.", "tests": []},
             {"tool": "add", "uid": "NEW-002", "parent": "NEW-001", "description": "New leaf\n\nIt shall be new.\n"},
             {"tool": "move", "uid": "LEAF-001", "to": "NEW-001", "before": "NEW-002"},
             {"tool": "remove", "uid": "NEW-002"}]
    status, result = _chat(server, "```syngate\n" + json.dumps(calls) + "\n```", "Applied.")
    assert status == 200 and result["session"] == "session-2" and result["calls"] == calls
    assert result["reply"] == "Applied." and result["applied"] == ["- added NEW-001 under ROOT", "- added NEW-002 under NEW-001", "- moved LEAF-001 under NEW-001", "- removed NEW-002"]  # the reply is the AI's own text alone
    items, errors = syngatelib.load_tree(syngate_dir)
    assert errors == [] and sorted(items) == ["LEAF-001", "NEW-001", "ROOT"]
    assert (items["NEW-001"].title, items["NEW-001"].description, items["NEW-001"].parents, items["NEW-001"].tests) == ("New branch", "New branch\n\nIt groups.\n", ["ROOT"], None)
    assert items["LEAF-001"].parents == ["NEW-001"] and items["LEAF-001"].tests == {None: None}
    status, result = _chat(server, "Just talking.")
    assert (status, result["reply"]) == (200, "Just talking.")
    status, result = _chat(server, "Applying:\n```syngate\n" + json.dumps([{"tool": "add", "uid": "NEW-004", "description": "D"}]) + "\n```\nDone.", "Added.")
    assert (status, result["reply"], result["applied"]) == (200, "Added.", ["- added NEW-004 under ROOT"])  # the text beside the calls is a message of the turn, the calls apply
    status, result = _chat(server, "```syngate\n" + json.dumps([{"tool": "add", "uid": "NEW-003", "description": "D"}, {"tool": "remove", "uid": "@"}]) + "\n```", "Root stays.")
    assert status == 200 and result["reply"] == "Root stays." and result["applied"][0] == "- added NEW-003 under ROOT" and result["applied"][1].startswith("- remove ROOT refused: ROOT still has children")
    assert sorted(syngatelib.load_tree(syngate_dir)[0]) == ["LEAF-001", "NEW-001", "NEW-003", "NEW-004", "ROOT"]  # the refusal ended the batch and came back as the next prompt


@pytest.mark.syngate("SYNGATE-API-RENAME", "chat")
def test_a_rename_carries_the_items_sessions_and_the_anchor_to_the_new_uid_and_is_refused_while_another_turn_of_the_item_runs(server, syngate_tree):
    base, app = server
    syngate_dir, _ = syngate_tree
    batch = lambda *calls: "```syngate\n" + json.dumps(list(calls)) + "\n```"
    gated = GatedConnector()
    app.connectors = {"echo": CallsConnector(batch({"tool": "rename", "uid": "@", "new_uid": "TOP"}, {"tool": "query", "uid": "TOP"}), "Renamed."), "gated": gated}
    setup = {"connector": "echo", "model": "model-a", "effort": "low", "modes": ["tree"]}
    call(base, app, "/api/chat/ROOT", setup)
    chat = app.chats["ROOT"]
    call(base, app, "/api/turn", {**setup, "uid": "ROOT", "text": "Rename yourself."})
    outcome = chat.turn.snapshot(wait=10)
    assert (outcome["turn"], outcome["applied"], outcome["reply"]) == ("TOP/1:1", ["- renamed ROOT to TOP"], "Renamed.")  # the second round ran anchored at TOP
    assert [step["lines"][1].split(": ", 1)[0] for step in outcome["steps"] if step["kind"] == "calls"] == ["- TOP"]  # so did the query after the rename
    assert not (syngate_dir / "ROOT.yml").exists() and syngatelib.load_tree(syngate_dir)[0]["LEAF-001"].parents == ["TOP"]
    listed = call(base, app, "/api/chats")[1]
    chats = listed["chats"]
    assert sorted(chats) == ["TOP/1"] and (chats["TOP/1"]["uid"], chats["TOP/1"]["address"]) == ("TOP", "TOP/1") and listed["live"] == {"TOP": "TOP/1"}  # the address follows the item
    assert [(m["role"], m["text"], m.get("applied")) for m in chats["TOP/1"]["log"]] == [("user", "Rename yourself.", None), ("ai", "Renamed.", ["- renamed ROOT to TOP"])]
    app.save_chats()
    stored = json.loads(app.chats_file.read_text())
    assert sorted(stored["sessions"]) == ["TOP/1"] and stored["live"] == {"TOP": "TOP/1"} and stored["counters"] == {"TOP": 1}
    assert [(m["text"], m.get("applied")) for m in stored["sessions"]["TOP/1"]["log"]] == [("Rename yourself.", None), ("Renamed.", ["- renamed ROOT to TOP"])]

    held = call(base, app, "/api/turn", {**setup, "connector": "gated", "uid": "LEAF-001", "text": "Hold on."})[1]["turn"]
    app.connectors["echo"] = CallsConnector(batch({"tool": "rename", "uid": "LEAF-001", "new_uid": "LEAF-002"}), "Left as it is.")
    status, result = call(base, app, "/api/chat", {**setup, "uid": "TOP", "text": "Rename the leaf."})
    assert (status, result["reply"], result["applied"]) == (200, "Left as it is.", [f"- rename LEAF-001 refused: a turn of LEAF-001 is running ({held})"])
    assert sorted(syngatelib.load_tree(syngate_dir)[0]) == ["LEAF-001", "TOP"] and app.chats["LEAF-001"].running
    gated.release.set()
    assert call(base, app, f"/api/turn/{held}?wait=5")[1]["reply"] == "late reply to Hold on."


@pytest.mark.syngate("ASSASSIN-UI-FEATURE-OFF")
def test_a_feature_switched_off_has_no_affordances_on_the_page(server, chrome, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n", parents=(), features=())
    make_item(syngate_dir, "LEAF-001", "It shall leaf.\n", parents=("ROOT",), header="First leaf")
    page = Page(chrome, f"{base}/?token={app.token}")
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"]')")
    icon = "document.querySelector('#%s [data-uid=\"LEAF-001\"] .status')"
    look = f"[{icon % 'tree'}.className, {icon % 'tree'}.title, getComputedStyle({icon % 'tree'}).backgroundColor, document.querySelectorAll('#tree .status .eyes, #tree [data-act=\"tests\"], #doc .block-status').length]"
    assert page.eval(look) == ["status bare", "run actions", "rgba(0, 0, 0, 0)", 0]  # no fill, no glyph, no test button: the icon stays as the anchor of a run
    entries = "[...document.querySelectorAll('#tests-pop [data-run]')].map((el) => el.dataset.run + ':' + el.textContent)"
    detail = "document.querySelectorAll('#tests-pop .status-lines > div').length"
    page.eval(f"{icon % 'doc'}.click()")
    assert page.eval(entries) == ["test:▶ Run test"] and page.eval(detail) == 0  # the tree awaits no tests, but a run stays offered
    page.eval("document.getElementById('tests-pop').hidePopover()")
    make_item(syngate_dir, "ROOT", "Root branch\n", parents=(), features=("review",))
    page.wait(f"{icon % 'tree'}.className === 'status bare not_reviewed'")  # picked up by the fingerprint poll
    assert page.eval(look)[1:] == ["not reviewed", "rgba(0, 0, 0, 0)", 0]
    page.eval(f"{icon % 'doc'}.click()")
    assert page.eval(entries) == ["test:▶ Run test", "review:👀 Mark reviewed"]
    assert page.eval("[...document.querySelectorAll('#tests-pop .status-lines > div')].map((el) => el.textContent)") == ["○ not reviewed"]


class GatedConnector(EchoConnector):
    """Answers the scripted `first` replies at once, then only when released; interrupted, it fails as a killed process does."""

    def __init__(self, *first):
        super().__init__()
        self.first = list(first)
        self.release = threading.Event()
        self.interrupted = False

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        if self.first:
            return self.first.pop(0), "session-early"
        self.release.wait(10)
        if self.interrupted:
            raise synthetic.connection_error("claude exited with -9")
        return {"kind": "text", "text": f"late reply to {heard(text)}"}, "session-late"

    def interrupt(self, ident):
        self.interrupted = True
        self.release.set()


class SteppingConnector(GatedConnector):
    """Announces a tool step, then its result as the same step announced again, before the gated answer."""

    def dispatch(self, context, text, on_step=None, **kwargs):
        step = {"kind": "tool", "name": "Read", "input": {"file_path": heard(text)}, "result": None, "seconds": None, "at": 0.5}
        on_step(step)
        step.update(result="read", seconds=0.1)
        on_step(step)
        return super().dispatch(context, text, **kwargs)


class NarratingConnector(GatedConnector):
    """Narrates a reasoning and a pending tool call, then -- once `more` is set -- the call's result, a subagent and a diff, before the gated answer."""

    def __init__(self, *first):
        super().__init__(*first)
        self.more = threading.Event()

    def dispatch(self, context, text, on_step=None, **kwargs):
        tool = {"kind": "tool", "name": "Read", "input": {"file_path": "docs/GUIDE.md"}, "result": None, "seconds": None, "at": 0.2}
        on_step({"kind": "reasoning", "text": f"Thinking about {heard(text)}", "at": 0.1})
        on_step(tool)
        self.more.wait(10)
        tool.update(result="read", seconds=0.1)
        on_step(tool)
        on_step({"kind": "agent", "uid": "ROOT", "prompt": "Check the root", "report": "Root checked", "at": 0.4,
                 "steps": [{"kind": "tool", "name": "Grep", "input": {"pattern": "leaf"}, "result": "1 match", "seconds": 0.3, "at": 0.5}]})
        on_step({"kind": "diff", "files": [{"path": "docs/GUIDE.md", "status": "M", "hunks": "@@ -1 +1 @@\n-old\n+new"}], "at": 1.0})
        return super().dispatch(context, text, **kwargs)


LEAF = "document.querySelector('.block[data-uid=\"LEAF-001\"]')"
HEAD = f"{LEAF}.querySelector('.turn-activity .turn-head')"
STEPS = f"[...{LEAF}.querySelectorAll('.chat-step > .turn-step > .step-line')].map((line) => line.textContent)"  # every step a block of the log


@pytest.mark.syngate("AI_CHAT-060")
def test_a_turn_is_awaited_on_the_server_and_a_reloaded_page_re_attaches_to_it(server, chrome):
    base, app = server
    gated = NarratingConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{HEAD} && {HEAD}.querySelector('.spinner') && {HEAD}.textContent.trim().startsWith('1 tool call')")
    assert page.eval(f"Boolean({LEAF}.querySelector('.chat-msg.note'))") is False  # the activity stands for the spinner note
    assert page.eval(STEPS) == ["reasoningThinking about Slow one", "Readdocs/GUIDE.md …"]
    gated.more.set()
    page.wait(f"{HEAD}.textContent.trim().startsWith('1 tool call · 1 subagent · 1 file changed · ')")  # grows live
    assert page.eval(STEPS) == ["reasoningThinking about Slow one", "Readdocs/GUIDE.md · 0.1 s", "agent @ROOTCheck the root", "changeddocs/GUIDE.md"]
    turn = page.eval("liveOf('LEAF-001').turn")
    snapshot = call(base, app, f"/api/turn/{turn}")[1]
    assert turn == "LEAF-001/1:1" and snapshot["running"] and len(snapshot["steps"]) == 4
    reload(page)
    page.wait(f"{HEAD} && {HEAD}.querySelector('.spinner')")
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai').length") == 0 and len(page.eval(STEPS)) == 4  # the steps so far
    gated.release.set()
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    assert page.eval(f"{LEAF}.querySelector('.chat-msg.ai').textContent").strip() == "late reply to Slow one"
    assert page.eval(f"[{HEAD}.querySelector('.spinner'), {LEAF}.querySelector('.chat-msg.ai + .turn-activity') !== null, {STEPS}.length]") == [None, True, 4]
    assert page.eval("[liveOf('LEAF-001').turn, liveOf('LEAF-001').session]") == [None, "session-late"]
    assert call(base, app, f"/api/turn/{turn}")[1]["running"] is False  # the turn's outcome stays readable: it is also the chat's last message


@pytest.mark.syngate("AI_CHAT-STOP-BUTTON")
def test_while_a_turn_runs_the_hide_pill_is_a_stop_button_pressed_once_and_the_turn_reads_as_stopped(server, chrome):
    _, app = server
    gated = NarratingConnector({"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]})
    gated.more.set()
    page = open_chat(server, chrome, echo=gated)
    pills = f"[Boolean({LEAF}.querySelector('.block-ai .chat-hide')), Boolean({LEAF}.querySelector('.block-ai .chat-stop')), Boolean({LEAF}.querySelector('.chat-pill.busy'))]"
    assert page.eval(pills) == [True, False, False]
    send(page, "LEAF-001", "Stuck one")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    assert page.eval(pills) == [False, True, True]
    stop = f"{LEAF}.querySelector('.block-ai .chat-stop')"
    assert page.eval(f"[{stop}.tagName, {stop}.textContent, {stop}.disabled, getComputedStyle({stop}).color]") == ["BUTTON", "■ stop", False, css_color(page, "--red")]
    shown = f"[{stop}.checkVisibility(), {LEAF}.querySelector('.block-ai .chat-send').checkVisibility()]"
    page.eval(f"{LEAF}.querySelector('.chat-input').value = 'typed'")
    assert page.eval(shown) == [False, True]  # text in the reply line: the pill sends, whatever the turn
    page.eval(f"{LEAF}.querySelector('.chat-input').value = ''")
    assert page.eval(shown) == [True, False]
    turn = app.chats["LEAF-001"].turn
    deadline = time.monotonic() + 10  # the stop lands in the second round, the first one's batch answered
    while [step["kind"] for step in turn.steps].count("diff") < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    page.eval(f"{stop}.click(); {stop}.click()")
    assert page.eval(f"[{stop}.textContent.trim(), {stop}.disabled, Boolean({stop}.querySelector('.spinner'))]") == ["stopping…", True, True]  # one press; then it waits
    page.wait(f"{LEAF}.querySelector('.chat-msg.stopped')")
    assert turn.stopped and gated.interrupted and turn.outcome["status"] == 409
    stopped = page.eval(f"{LEAF}.querySelector('.chat-msg.stopped').textContent").strip()
    assert stopped == "turn stopped" and [step["lines"][0][:9] for step in turn.steps if step["kind"] == "calls"] == ["- ROOT: {"]  # what was read stays in the steps
    assert page.eval(f"getComputedStyle({LEAF}.querySelector('.chat-msg.stopped .msg-body'), '::before').content") == '"■ stopped — "'
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-msg.stopped .msg-tools button')].map((el) => el.className)") == ["msg-fold"]  # not an error: no retry, nothing to keep
    assert page.eval(pills) == [True, False, False] and page.eval("state.stopping.size") == 0
    assert page.eval(f"{LEAF}.querySelector('.chat-msg.stopped + .turn-activity .turn-head').textContent").startswith("2 tool calls · 2 subagents · 1 file changed · ")  # a tally, never a fold
    request = f"[...{LEAF}.querySelectorAll('.chat-step.call-request .step-line')].find((line) => line.textContent.startsWith('queryROOT'))"
    response = f"[...{LEAF}.querySelectorAll('.chat-step.call-response .call-text')].find((text) => text.textContent.startsWith('ROOT: '))"  # every call a request line and its response
    page.eval(f"{request}.click()")
    assert page.eval(f"[{request}.tagName, {response}.closest('.turn-step').querySelector('.step-line').tagName, [...{request}.parentElement.querySelectorAll('.step-detail .step-label')].map((el) => el.textContent)]") == ["BUTTON", "BUTTON", ["call"]]  # a read is not applied


class BackgroundConnector(EchoConnector):
    """Answers `Start` by launching a background subagent on ROOT, which holds on `Wait` until released; any other text is echoed."""

    def __init__(self):
        super().__init__()
        self.release = threading.Event()

    def dispatch(self, context, text, **kwargs):
        if heard(text) == "Wait":
            self.release.wait(10)
            return {"kind": "text", "text": "Waited."}, "session-child"
        if heard(text) == "Start":
            return {"kind": "calls", "calls": [{"tool": "agent", "uid": "ROOT", "prompt": "Wait", "background": True}]}, "session-parent"
        return super().dispatch(context, text, **kwargs)


@pytest.mark.syngate("AI_CHAT-AGENT-BACKGROUND")
def test_a_chat_whose_turn_ended_while_a_background_subagent_runs_shows_no_stop_pill_and_sends(server, chrome):
    _, app = server
    connector = BackgroundConnector()
    page = open_chat(server, chrome, echo=connector)
    pills = f"[Boolean({LEAF}.querySelector('.block-ai .chat-hide')), Boolean({LEAF}.querySelector('.block-ai .chat-stop')), Boolean({LEAF}.querySelector('.chat-pill.busy'))]"
    send(page, "LEAF-001", "Start")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai') && {LEAF}.querySelector('.agent-run')")
    assert app.chats["ROOT/1"].running and page.eval(pills) == [True, False, False] and page.eval(f"{LEAF}.getAttribute('aria-busy')") is None
    assert page.eval(f"{LEAF}.querySelector('.chat-log > .turn-activity:last-child .turn-head').textContent.trim()") == "1 background subagent running"
    send(page, "LEAF-001", "Again")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2")
    assert "|Again|" in page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai')[1].textContent") and app.chats["ROOT/1"].running  # the message went while the subagent ran

    connector.release.set()
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai.agent-report') && !{LEAF}.querySelector('.agent-run')")
    report = f"{LEAF}.querySelector('.chat-msg.ai.agent-report')"
    assert page.eval(f"[{report}.querySelector('.msg-from').textContent, {report}.querySelector('.msg-part').textContent.trim()]") == ["report of ROOT/1", "Waited."]
    assert page.eval(f"{report}.querySelector('.msg-from a.session-link').dataset.session") == "ROOT/1"  # the report links the session, never its transcript


class RunningAgentConnector(GatedConnector):
    """Delegates a message to a new session of ROOT, whose answer is gated, and ends the delegating turn on its report."""

    def dispatch(self, context, text, on_step=None, **kwargs):
        if heard(text) == "Check ROOT":
            return super().dispatch(context, text, on_step=on_step, **kwargs)
        if text.startswith(synthetic.RESULTS_PREAMBLE):
            return {"kind": "text", "text": "Checked."}, "session-parent"
        return {"kind": "calls", "calls": [{"tool": "agent", "uid": "ROOT", "prompt": "Check ROOT"}]}, "session-parent"


@pytest.mark.syngate("AI_CHAT-AGENT-LINK")
def test_the_run_indicator_of_a_running_subagent_is_a_link_opening_its_session_in_a_chat_tab(server, chrome):
    gated = RunningAgentConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF}.querySelector('.turn-activity a.agent-run')")
    runs = f"[...{LEAF}.querySelectorAll('a.session-link.agent-run')].map((a) => [a.dataset.session, a.textContent.trim(), Boolean(a.querySelector('.spinner'))])"
    assert page.eval(runs) == [["ROOT/1", "ROOT/1", True]]  # the session the subagent runs in, with the mark of its state
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-step .step-line a.session-link')].map((a) => a.dataset.session)") == ["ROOT/1"]  # the step line names its session alike
    assert page.eval("[state.tab, document.querySelectorAll('#main-panel [data-chat-tab]').length]") == [None, 0]  # a session a turn began opens no tab by itself
    page.eval(f"{LEAF}.querySelector('a.agent-run').click()")
    tab = "document.querySelector('#main-panel .chat-pane:not([hidden])')"
    page.wait(f"{tab}?.querySelector('.chat-msg.user')")
    opened = f"[state.tab, document.querySelector('#main-panel [data-chat-tab][aria-selected=true]').dataset.chatTab, {tab}.dataset.session, document.getElementById('doc-pane').hidden]"
    assert page.eval(opened) == ["ROOT/1", "ROOT/1", "ROOT/1", True]
    assert page.eval(f"[...{tab}.querySelectorAll('.chat-msg.user')].map((el) => el.querySelector('.msg-part').textContent.trim())") == ["Check ROOT"]  # the subagent's own session
    assert page.eval(f"Boolean({tab}.querySelector('.block-ai .chat-stop'))")  # running there, stopped there
    gated.release.set()
    page.wait(f"{tab}.querySelector('.chat-msg.ai')")
    assert page.eval(f"{tab}.querySelector('.chat-msg.ai').textContent.trim()") == "late reply to Check ROOT"
    page.eval("document.getElementById('tab-doc').click()")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai') && !{LEAF}.querySelector('.agent-run')")
    assert page.eval(f"{LEAF}.querySelector('.chat-msg.ai').textContent.trim()") == "Checked." and page.eval(f"{LEAF}.querySelectorAll('.chat-msg.user').length") == 1  # none of its messages here


class FlakyConnector(EchoConnector):
    """Echoes, except where `outcomes` names an error for the turn."""

    def __init__(self, *outcomes):
        super().__init__()
        self.outcomes = list(outcomes)

    def dispatch(self, context, text, **kwargs):
        error = self.outcomes.pop(0) if self.outcomes else None
        if error:
            raise synthetic.connection_error(error)
        return super().dispatch(context, text, **kwargs)


@pytest.mark.syngate("AI_CHAT-RETRY", "retry")
def test_a_failed_turns_message_offers_a_retry_in_the_same_session_and_its_removal(server, chrome):
    base, app = server
    page = open_chat(server, chrome, echo=FlakyConnector(None, "claude exited with 1"))
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    send(page, "LEAF-001", "Second")
    page.wait(f"{LEAF}.querySelector('.chat-msg.error')")
    marks = f"[...{LEAF}.querySelectorAll('.chat-msg')].map((el) => [...el.querySelectorAll('.msg-tools button')].map((b) => b.className).join(' '))"
    assert page.eval(marks) == ["msg-fold msg-child msg-sibling"] * 3 + ["msg-fold msg-retry msg-drop"]
    page.eval(f"{LEAF}.querySelector('.chat-msg.error .msg-retry').click()")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2")
    roles = lambda: [m["role"] for m in live_chat(base, app, "LEAF-001")["log"]]
    assert roles() == ["user", "ai", "user", "error", "ai"]  # the last message went again, not logged twice
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai')[1].textContent").endswith("|Second|model-a|low|edit,internet|session-1")  # the same session
    assert page.eval(marks)[3] == "msg-fold msg-drop"  # the retry stands only on the last message
    page.eval(f"{LEAF}.querySelector('.chat-msg.error .msg-drop').click()")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg').length === 4")
    assert roles() == ["user", "ai", "user", "ai"] and page.eval(f"Boolean({LEAF}.querySelector('.chat-msg.error'))") is False


class CostedConnector(EchoConnector):
    """Echoes after a closing usage step, as the Claude Code connector reports the CLI's result event."""

    def dispatch(self, context, text, on_step=None, **kwargs):
        on_step({"kind": "usage", "seconds": 48.2, "cost_usd": 0.10, "input_tokens": 12000, "cached_tokens": 2000, "output_tokens": 3000, "at": 48.2})
        on_step({"kind": "usage", "seconds": 48.2, "cost_usd": 0.023, "input_tokens": 345, "cached_tokens": 100, "output_tokens": 210, "at": 48.2})
        return super().dispatch(context, text, **kwargs)


@pytest.mark.syngate("AI_CHAT-TURN-COST", "header")
def test_every_reply_closes_with_an_activity_header_carrying_start_wall_time_and_tokens_when_known(server, chrome):
    page = open_chat(server, chrome, echo=EchoConnector(), costed=CostedConnector("Costed"))
    send(page, "LEAF-001", "Plain")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    heads = f"[...{LEAF}.querySelectorAll('.chat-msg + .turn-activity .turn-head')].map((el) => [el.tagName, el.textContent.trim(), getComputedStyle(el).borderTopStyle === 'none' && !el.classList.contains('pill')])"
    base, app = server
    status = lambda m: page.eval(f"new Date({m['started_at']} * 1000).toLocaleTimeString() + ' · ' + seconds({m['elapsed_seconds']})")
    plain = live_chat(base, app, "LEAF-001")["log"][-1]
    assert "steps" not in plain and page.eval(heads) == [["SPAN", status(plain), True]]
    pick(page, "connector", "costed")
    send(page, "LEAF-001", "Costed")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2")
    costed = live_chat(base, app, "LEAF-001")["log"][-1]
    assert plain["started_at"] <= costed["started_at"] <= costed["time"]
    assert 0 <= costed["elapsed_seconds"] < 48.2
    assert page.eval(heads) == [["SPAN", status(plain), True], ["SPAN", status(costed) + " · 12k in / 2.1k cached / 3.2k out", True]]
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg.user + .turn-activity').length") == 0


@pytest.mark.syngate("AI_CHAT-022", "refusal")
@both_mounts
def test_sending_while_a_turn_runs_or_with_an_empty_statement_keeps_the_editor_and_says_so(server, chrome, mount):
    base, app = server
    gated = GatedConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    host = mounted(page, mount)
    editor = f"{host}.querySelector('.block-body textarea')"
    edit_thesis(page, host, "It shall leaf meanwhile.")
    page.eval(CTRL_ENTER % editor)
    assert page.eval(TOASTS) == ["toast info:a turn of LEAF-001 is running — wait for it or stop it"]
    held = f"[state.editing, {host}.querySelector('.chat-input').placeholder, {host}.querySelector('.chat-pill').classList.contains('busy'), Boolean({host}.querySelector('.chat-send'))]"
    assert page.eval(held) == [EDITED[mount], OPEN_HINT, True, False]
    assert [m["role"] for m in live_chat(base, app, "LEAF-001")["log"]] == ["user"]
    gated.release.set()
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    page.eval("document.getElementById('toasts').replaceChildren()")
    edit_thesis(page, host, " ")
    page.eval(CTRL_ENTER % editor)
    page.wait("document.querySelector('#toasts .toast')")
    assert page.eval(TOASTS) == ["toast info:the statement is empty — nothing to send"] and page.eval("state.editing") == EDITED[mount]
    assert [m["role"] for m in live_chat(base, app, "LEAF-001")["log"]] == ["user", "ai"]


@pytest.mark.syngate("AI_CHAT-CONTROLS-FOLD-KEEP", "drop_travels")
def test_a_fold_mark_is_frozen_while_a_turn_runs_and_folded_text_does_not_travel(server, chrome):
    base, app = server
    gated = GatedConnector({"kind": "text", "text": "first reply"})
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    send(page, "LEAF-001", "Second")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    row = page.tab.locator('#doc .block[data-uid="LEAF-001"] .chat-msg.user').first
    row.hover()
    revealed = f"getComputedStyle({LEAF}.querySelector('.chat-msg.user .msg-tools.left')).opacity === '1'"
    page.wait(revealed)
    folds = f"[...{LEAF}.querySelectorAll('.msg-fold')].map((el) => el.getAttribute('aria-disabled'))"
    hovered = f"getComputedStyle({LEAF}.querySelector('.chat-msg.user .msg-fold')).pointerEvents"
    assert page.eval(f"[{folds}, {hovered}, {LEAF}.classList.contains('busy')]") == [["true"] * 3, "none", True]
    with pytest.raises(urllib.error.HTTPError) as frozen:
        call(base, app, "/api/chat/LEAF-001", {"message": {"index": 0, "cuts": [[0, 5]]}})
    assert frozen.value.code == 409
    gated.release.set()
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2")
    row.hover()  # the completed turn has rendered a new row under the pointer
    page.wait(f"{revealed} && {hovered} === 'auto'")
    assert page.eval(f"[{folds}, {LEAF}.classList.contains('busy')]") == [["false"] * 4, False]
    row.locator('.msg-fold').click()
    page.wait(f"{LEAF}.querySelector('.chat-msg.user').classList.contains('dropped')")
    page.wait("liveOf('LEAF-001').session === null")
    send(page, "LEAF-001", "Third")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 3")
    travelled = page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai')[2].textContent")
    assert "user: Second" in travelled and "assistant: first reply" in travelled and "user: First" not in travelled  # the kept messages head the new session


@pytest.mark.syngate("AI_CHAT-RESET", "reset")
def test_the_setup_menu_offers_a_new_session_and_a_confirmed_new_chat_both_refused_while_a_turn_runs(server, chrome):
    base, app = server
    gated = GatedConnector({"kind": "text", "text": "first reply"})
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    entries = "(() => { document.querySelector('.chat-setup').click(); const menu = document.getElementById('status-menu');" \
              " const out = [...menu.querySelectorAll('[data-chat-reset]')].map((b) => [b.dataset.chatReset, b.textContent, b.disabled]); menu.hidePopover(); return out; })()"
    assert page.eval(entries) == [["session", "↺ New session", False], ["begin", "＋ New chat", False], ["chat", "✕ Delete chat", False]]
    reset = lambda strength: page.eval(f"(() => {{ document.querySelector('.chat-setup').click(); document.querySelector('#status-menu [data-chat-reset=\"{strength}\"]').click(); }})()")
    page.eval("window.asked = []; window.confirm = (text) => { window.asked.push(text); return false; }")
    reset("chat")
    assert page.eval("window.asked") == ["Delete this chat of LEAF-001? Its 2 messages and session are erased."]
    assert [m["role"] for m in live_chat(base, app, "LEAF-001")["log"]] == ["user", "ai"]  # declined: nothing erased
    reset("session")
    page.wait("liveOf('LEAF-001').session === null")
    assert page.eval(f"{LEAF}.querySelectorAll('.chat-msg').length") == 2 and page.eval("window.asked.length") == 1  # the history stays, no confirmation needed
    send(page, "LEAF-001", "Second")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    assert page.eval(entries) == [["session", "↺ New session", True], ["begin", "＋ New chat", True], ["chat", "✕ Delete chat", True]]
    gated.release.set()
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2")
    assert "user: First assistant: first reply" in page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai')[1].textContent")  # the kept messages travel as the transcript
    reset("begin")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg').length === 0")
    page.wait("filedOf('LEAF-001').length === 1")
    chat = live_chat(base, app, "LEAF-001")
    assert (chat["log"], page.eval("window.asked.length"), [c["messages"] for c in filed_chats(base, app, "LEAF-001")]) == ([], 1, [4])  # a new chat files the old one, unasked
    send(page, "LEAF-001", "Third")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    page.eval("window.confirm = () => true")
    reset("chat")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg').length === 0")
    deadline = time.monotonic() + 10  # the page shows the delete ahead of the server's answer
    while live_chat(base, app, "LEAF-001")["log"] and time.monotonic() < deadline:
        time.sleep(0.05)
    chat = live_chat(base, app, "LEAF-001")
    assert (chat["log"], [c["messages"] for c in filed_chats(base, app, "LEAF-001")]) == ([], [4])  # the live conversation is deleted, the filed one untouched


LAYOUT = "(() => { const tree = document.getElementById('tree-pane'), width = (el) => Math.round(el.getBoundingClientRect().width), pad = (sel) => parseFloat(getComputedStyle(document.querySelector(sel)).paddingLeft);" \
         " return [innerWidth, getComputedStyle(document.querySelector('main')).flexDirection, getComputedStyle(document.getElementById('splitter')).display, width(tree)," \
         " Math.round(parseFloat(getComputedStyle(tree).maxHeight)) || null, width(document.getElementById('doc-pane')), pad('#tree .kids'), pad('#doc .kids'), width(document.getElementById('search'))]; })()"


@pytest.mark.syngate("ASSASSIN-UI-LAYOUT-WIDTH")
def test_wide_host_content_stays_inside_the_panels_in_both_layouts(server, chrome, syngate_tree):
    _, app = server
    syngate_dir, make_item = syngate_tree
    uid, line = "WIDE-" + "X" * 175, "0123456789" * 100
    model = "ConnectorModel" * 20
    make_item(syngate_dir, "ROOT", "Project" * 100 + "\n")
    make_item(syngate_dir, "LEAF-001", f"Code\n\n```\n{line}\n```\n", parents=("ROOT",), tests=None)
    make_item(syngate_dir, uid, "Original.\n", parents=("ROOT",), tests=None)
    app.cli_prefix = [sys.executable, "-c", f"print({line!r})"]
    connector = EchoConnector()
    connector.models = (f"model-{model}",)
    page = item_page(server, chrome, echo=connector)
    page.wait(f"document.querySelector('#doc .block[data-uid=\"{uid}\"]')")
    ran(page)
    show_bottom(page)
    page.wait(f"document.querySelector('.job-out').textContent.includes({json.dumps(line)})")
    for n in range(1, 7):
        page.eval(f"openChatTab({json.dumps(f'{uid}{n}/1')}, {{ select: false }}); null")  # of six items: six handles, never gathered into one group

    path = json.dumps(f"ROOT/{uid}")
    page.eval(f"select({json.dumps(uid)}, {path}); startEditing({path})")
    page.tab.locator('#doc .block.editing textarea[data-field="description"]').fill("My edit.")
    make_item(syngate_dir, uid, "Edited on disk.\n", parents=("ROOT",), tests=None)
    page.eval("flushAll()")
    page.wait(f"document.querySelector('#conflicts .mono')?.textContent === {json.dumps(uid)}")
    page.wait(f"document.querySelector('#doc .block.editing .chat-setup')?.textContent.includes({json.dumps(model)})")

    measured = {}
    for width, height in ((1920, 1080), (1366, 768), (1280, 900), (390, 800)):
        page.tab.set_viewport_size({"width": width, "height": height})
        page.wait(f"innerWidth === {width} && innerHeight === {height}")
        if width == 1280:
            page.tab.locator("#splitter").press("ArrowLeft")  # the remembered width must stop applying when stacked
        measured[width] = page.eval("""(() => {
            const get = (sel) => document.querySelector(sel), width = (sel) => Math.round(get(sel).getBoundingClientRect().width);
            const panes = ['body', 'main', '#tree-pane', '#main-panel', '#conflicts', '#doc-pane', '#bottom-panel'];
            const overflow = (el) => el.scrollWidth - el.clientWidth;
            const outside = Object.fromEntries(panes.map((sel) => [sel, overflow(get(sel))]).filter(([, px]) => px > 1));
            if (overflow(document.scrollingElement) > 1) outside.viewport = overflow(document.scrollingElement);
            const local = (sel) => {
                const el = get(sel);
                el.scrollLeft = el.scrollWidth;
                const scrolls = el.scrollLeft > 0 && ['auto', 'scroll'].includes(getComputedStyle(el).overflowX);
                el.scrollLeft = 0;
                return scrolls;
            };
            return {outside, direction: getComputedStyle(get('main')).flexDirection,
                widths: ['#tree-pane', '#splitter', '#main-panel', '#bottom-panel'].map(width),
                local: ['#doc .md pre', '.job-out', '#main-panel .tablist'].map(local)};
        })()""")
    assert {width: layout["outside"] for width, layout in measured.items()} == {1920: {}, 1366: {}, 1280: {}, 390: {}}
    assert (measured[1920]["direction"], measured[1920]["widths"]) == ("row", [576, 5, 1339, 1920])
    assert (measured[1366]["direction"], measured[1366]["widths"]) == ("row", [410, 5, 951, 1366])  # a common HD window
    assert (measured[1280]["direction"], measured[1280]["widths"]) == ("row", [368, 5, 907, 1280])
    assert (measured[390]["direction"], measured[390]["widths"]) == ("column", [390, 390, 390, 390])  # stacked, the splitter lies across the window
    assert all(layout["local"] == [True, True, True] for layout in measured.values()), measured


@pytest.mark.syngate("ASSASSIN-UI-NARROW")
def test_the_panes_stack_under_60rem_and_everything_stays_shown_without_hover(violated_page, syngate_tree, ui_browser, request):
    page, (syngate_dir, _) = violated_page, syngate_tree
    sourced = syngatelib.Item(uid="LEAF-002", path=syngate_dir / "LEAF-002.yml", description="Frozen\n\nIt shall freeze.\n", parents=["ROOT"], tests={None: "a" * 64},
                              sources=[f"src/ai_scratcher/a_rather_long_module_name_{i}.py" for i in range(6)])
    sourced.reviewed = syngatelib.compute_stamp(sourced)
    syngatelib.write_item(sourced)
    page.wait("document.querySelectorAll('#doc .block[data-uid=\"LEAF-002\"] .block-sources a').length === 6")
    wide = page.eval(LAYOUT)
    assert wide[:3] == [1280, "row", "block"] and wide[3] == round(0.3 * 1280)
    page.tab.set_viewport_size({"width": 390, "height": 800})
    page.wait("innerWidth === 390")
    page.eval("new Promise((done) => requestAnimationFrame(() => setTimeout(done, 0)))")  # the resize event of the viewport change lands in a frame: let it, so it is not taken for one of the page's own later
    page.eval("setTreeWidth(600)")  # a remembered width does not apply while stacked
    narrow = page.eval(LAYOUT)
    assert narrow[:6] == [390, "column", "block", 390, round(0.38 * 800), 390]  # stacked: the outline capped, the splitter under it, the document at full width
    assert narrow[6:8] == pytest.approx([wide[6] / 2, wide[7] / 2]) and narrow[8] > wide[8]  # half the depth shift in both panes, the search field spanning the outline
    pane = "document.getElementById('doc-pane')"
    assert page.eval(f"{pane}.scrollWidth <= {pane}.clientWidth")  # the six source links wrap: the document never scrolls sideways
    page.eval(f"{pane}.scrollTop = 1e6")
    assert page.eval(f"!inView(document.querySelector('#doc .block[data-uid=\"ROOT\"]'), {pane})")
    page.eval("document.querySelector('#doc .block[data-uid=\"ROOT\"] legend .status').click()")
    assert page.eval(f"new Promise((done) => requestAnimationFrame(() => setTimeout(() => done({POPUP}), 0)))")[:2] == [True, "ROOT"]  # the scroll bringing the block into view is the page's own: the popup stays
    page.eval(f"{pane}.dispatchEvent(new Event('scroll'))")
    assert page.eval(POPUP)[0] is False  # a scroll a frame later is the user's
    edge = "(() => { const s = document.getElementById('splitter'), r = s.getBoundingClientRect(), mark = document.getElementById('tree-collapse'), m = mark.getBoundingClientRect(), t = document.getElementById('tree-pane').getBoundingClientRect();" \
           " const at = document.elementFromPoint((m.left + m.right) / 2, (m.top + m.bottom) / 2);" \
           " return [Math.round(r.width), Math.round(r.height), s.getAttribute('aria-orientation'), getComputedStyle(s).cursor, Math.abs(r.top - t.bottom) < 1," \
           " Math.abs((m.top + m.bottom) / 2 - (r.top + r.bottom) / 2) < 1, innerWidth - m.right < 40, mark.contains(at), getComputedStyle(mark.querySelector('svg')).transform !== 'none']; })()"
    assert page.eval(edge) == [390, 5, "horizontal", "row-resize", True, True, True, True, True]  # a horizontal splitter under the outline, the upward hide mark over its right end
    height = "Math.round(document.getElementById('tree-pane').getBoundingClientRect().height)"
    default = page.eval(height)
    x, y = page.eval("(() => { const r = document.getElementById('splitter').getBoundingClientRect(); return [r.left + r.width / 3, r.top + r.height / 2]; })()")
    page.mouse("mousePressed", x, y)
    page.mouse("mouseMoved", x, y + 60)
    page.mouse("mouseReleased", x, y + 60)
    assert page.eval(height) == default + 60 and page.eval("sessionStorage.getItem('assassin-tree-height')") == str(default + 60)  # dragged down, the outline grows
    page.eval("document.getElementById('splitter').focus()")
    page.eval(KEY % ("document.getElementById('splitter')", "ArrowUp"))
    assert page.eval(height) == default + 44
    page.eval(KEY % ("document.getElementById('splitter')", "ArrowDown"))
    assert page.eval(height) == default + 60
    page.mouse("mousePressed", x, y + 60, clicks=2)
    page.mouse("mouseReleased", x, y + 60, clicks=2)
    assert page.eval(height) == default and page.eval("sessionStorage.getItem('assassin-tree-height')") is None  # a double click restores the default
    page.eval("document.getElementById('tree-collapse').click()")
    assert page.eval(RAIL)[:3] == [False, False, True] and page.eval(RAIL)[5] == "horizontal-tb"  # folded to the rail across the top
    page.eval("document.getElementById('rail-open').click()")
    assert page.eval(RAIL)[:3] == [True, True, False]
    page.eval("setTreeHeight(200)")  # a remembered height does not apply side by side
    page.eval("setTreeWidth(0)")
    page.tab.set_viewport_size({"width": 1280, "height": 900})
    page.wait("innerWidth === 1280")
    assert page.eval(LAYOUT)[:4] == wide[:4] and page.eval(height) > 600
    page.eval("setTreeHeight(0)")
    touch = ui_browser.new_context(has_touch=True, viewport={"width": 1280, "height": 900})
    request.addfinalizer(touch.close)
    page = Page(touch, page.tab.url)
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-002\"]')")
    page.wait("matchMedia('(hover: none)').matches")
    shown = "(() => { const row = document.querySelector('#tree [data-uid=\"LEAF-001\"]'), block = document.querySelector('#doc .block[data-uid=\"LEAF-001\"]');" \
            " return [getComputedStyle(block.querySelector('.block-foot')).visibility, getComputedStyle(block.querySelector('.block-handle')).visibility]; })()"
    page.wait(f"JSON.stringify({shown}) === {json.dumps(json.dumps(['visible', 'visible'], separators=(',', ':')))}")  # a resting, unselected item: nothing hidden
    page.eval("startEditing('ROOT/LEAF-002')")
    page.wait("document.querySelector('#doc .block.editing .block-foot .pill')")
    hit = "(() => { const row = document.querySelector('#tree [data-uid=\"LEAF-002\"]'), block = document.querySelector('#doc .block[data-uid=\"LEAF-002\"]'), size = (el) => el.getBoundingClientRect();" \
          " return [size(block.querySelector('.block-foot .pill')).height >= 30, getComputedStyle(row.querySelector('.status'), '::after').position]; })()"
    assert page.eval(hit) == [True, "absolute"]  # finger-sized: the pills, the hit box around the status icon


@pytest.mark.syngate("AI_CHAT-011", "scheme")
def test_the_waiting_spinner_and_the_permission_pills_use_the_scheme_tokens(server, chrome):
    gated = GatedConnector()
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.note .spinner')")
    spinner = f"(() => {{ const note = {LEAF_BLOCK}.querySelector('.chat-msg.note'), s = getComputedStyle(note.querySelector('.spinner')); return [s.borderTopColor === getComputedStyle(note).color, s.borderTopColor]; }})()"
    on = f"getComputedStyle({LEAF_BLOCK}.querySelector('.chat-mode.on')).color"
    assert page.eval(spinner) == [True, css_color(page, "--dim")] and page.eval(on) == css_color(page, "--accent")  # the spinner takes its line's colour, the pills the accent
    scheme = "getComputedStyle(document.documentElement).colorScheme"
    assert page.eval(scheme) == "light"
    light = css_color(page, "--accent")
    page.tab.emulate_media(color_scheme="dark")
    page.wait("matchMedia('(prefers-color-scheme: dark)').matches")
    dark = css_color(page, "--accent")
    assert dark != light and page.eval(on) == dark and page.eval(spinner)[0] and page.eval(scheme) == "dark"  # the same tokens, redefined by the dark scheme, the browser's own widgets with them
    assert page.eval(f"getComputedStyle({LEAF_BLOCK}.querySelector('.chat-stop')).color") == css_color(page, "--red")
    gated.release.set()
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")


@pytest.mark.syngate("ASSASSIN-UI-CONTENT-JUMP")
def test_an_item_reference_in_a_statement_message_or_file_is_a_jump_link_to_its_block(server, chrome, syngate_tree):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-002", "Second\n\nIt shall be second.\n", parents=("ROOT",), tests=None)
    (app.root / "docs").mkdir()
    (app.root / "docs" / "NOTES.md").write_text("# Notes\n\nSee @LEAF-002 and @NOPE-1.\n")
    (syngate_dir / "LEAF-001.yml").write_text("---\nparents: [ROOT]\ntest: ~\n---\nIt shall leaf after @LEAF-002, like [ROOT], not @NOPE-1 nor `@LEAF-002`; see [notes](docs/NOTES.md).\n")
    page = item_page(server, chrome)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink')")
    links = "[...%s.querySelectorAll('a.jump')].map((a) => a.dataset.uid + ':' + a.textContent)"
    text = f"{LEAF_BLOCK}.querySelector('.block-body .block-text')"
    assert page.eval(links % text) == ["LEAF-002:@LEAF-002", "ROOT:ROOT"]  # written as typed; an unknown UID and a code span stay text
    assert "@NOPE-1" in page.eval(f"{text}.textContent") and page.eval(f"{text}.querySelector('code').textContent") == "@LEAF-002"
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Look at @LEAF-002")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    assert page.eval(links % f"{LEAF_BLOCK}.querySelector('.chat-msg.user')") == ["LEAF-002:@LEAF-002"]
    assert "LEAF-002:@LEAF-002" in page.eval(links % f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval(f"{LEAF_BLOCK}.querySelector('.block-text a.filelink').click()")
    notes = f"{LEAF_BLOCK}.querySelector('.file-view[data-file=\"docs/NOTES.md\"]')"
    page.wait(f"{notes} && {notes}.querySelector('.md')")
    assert page.eval(links % notes) == ["LEAF-002:@LEAF-002"]
    page.eval("state.expanded.clear(); persistExpanded(); render()")
    assert page.eval(PATHS % "#tree") == ["ROOT"]
    page.eval(f"{text}.querySelector('a.jump').click()")
    landed = "[state.selected, document.querySelector('#doc .block.selected')?.dataset.uid, document.querySelector('#tree .row.selected')?.dataset.uid, document.activeElement.dataset.uid]"
    assert page.eval(landed) == ["LEAF-002", "LEAF-002", "LEAF-002", "LEAF-002"]  # the block activated, the outline unfolded to its row


CHAT_MARK = "(() => { const el = document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state'); return [el.hidden, el.className, el.title, el.textContent, Boolean(el.querySelector('.spinner')), getComputedStyle(el).color]; })()"


@pytest.mark.syngate("ASSASSIN-UI-TREE-CHAT-MARK", "live")
def test_the_tree_row_marks_the_state_of_the_item_chat_and_a_click_on_it_shows_the_chat(server, chrome):
    base, app = server
    gated = GatedConnector()
    page = open_chat(server, chrome, echo=gated)
    assert page.eval(CHAT_MARK)[:2] == [True, "chat-state"]  # no chat yet: no mark
    send(page, "LEAF-001", "Slow one")
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.working .spinner')")
    assert page.eval(CHAT_MARK)[:3] == [False, "chat-state working", "working — the AI is answering"] and page.eval(f"{LEAF_BLOCK}.getAttribute('aria-busy')") == "true"
    other = Page(chrome, f"{base}/?token={app.token}")
    other.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.working')")  # every tab sees the running turn
    gated.release.set()
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.waiting')")
    assert page.eval(CHAT_MARK)[1:4] == ["chat-state waiting", "waiting — for your message", "○"] and page.eval(f"{LEAF_BLOCK}.getAttribute('aria-busy')") is None  # shown here: waiting, not unread
    other.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.unread')")
    assert other.eval(CHAT_MARK)[1:4] == ["chat-state unread", "unread — a reply this tab has not shown", "●"] and other.eval(CHAT_MARK)[5] == css_color(other, "--accent")
    mark = other.tab.locator('#tree [data-uid="LEAF-001"] .chat-state')
    transcript = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg .msg-part')].map((el) => el.textContent.trim())"
    mark.click()
    shown = "[state.selected, state.panel, document.querySelector('#doc .block[data-uid=\"LEAF-001\"]').classList.contains('chatting'), document.activeElement.classList.contains('chat-input')]"
    assert other.eval(shown) == ["LEAF-001", True, True, True] and other.eval(CHAT_MARK)[1:4] == ["chat-state waiting", "waiting — for your message", "○"]  # the click activates the block and shows the chat: the mark reads waiting
    assert other.eval(transcript) == ["Slow one", "late reply to Slow one"]
    other.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').click()")
    enter_reply(other, "LEAF-001")
    assert other.eval(shown) == ["LEAF-001", True, True, True] and other.eval(transcript) == []  # the reply line still opens a fresh view
    mark.click()
    assert other.eval(transcript) == ["Slow one", "late reply to Slow one"]
    other.tab.mouse.move(0, 0)  # read the mark's resting color below
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').click()")
    assert page.eval(CHAT_MARK)[:2] == [True, "chat-state"]  # hidden, a waiting chat bears no mark
    app.connectors = {"echo": FlakyConnector("claude exited with 1")}
    send(other, "LEAF-001", "Doomed")
    other.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.failed')")
    assert other.eval(CHAT_MARK)[1:4] == ["chat-state failed", "failed — the last turn ended on an error", "⚠"] and other.eval(CHAT_MARK)[5] == css_color(other, "--red")
    page.activate()
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.failed')")  # the other tab too, its chat hidden
    other.eval("document.querySelector('#doc .block[data-uid=\"LEAF-001\"] .chat-msg.error .msg-drop').click()")
    other.wait("document.querySelector('#tree [data-uid=\"LEAF-001\"] .chat-state.waiting')")  # the failure dropped, the chat shown: waiting
    assert live_chat(base, app, "LEAF-001")["address"] == "LEAF-001/1" and not filed_chats(base, app, "LEAF-001")


@pytest.mark.syngate("ASSASSIN-UI-TREE-CHAT-MARK", "filed")
def test_the_outline_mark_opens_or_selects_its_delegated_session_without_changing_the_live_one(server, chrome):
    base, app = server
    page = open_chat(server, chrome)
    root = "document.querySelector('#doc .block[data-uid=\"ROOT\"]')"
    live_prompt = f"{root}.querySelector('.chat-msg.user .msg-part')"
    enter_reply(page, "ROOT")
    send(page, "ROOT", "Earlier ROOT conversation")
    page.wait(f"{root}.querySelector('.chat-msg.ai')")
    page.eval(f"{root}.querySelector('.chat-hide').click()")
    enter_reply(page, "ROOT")
    send(page, "ROOT", "Live ROOT conversation")
    page.wait(f"{root}.querySelector('.chat-msg.ai') && {live_prompt}?.textContent.trim() === 'Live ROOT conversation'")

    gated = RunningAgentConnector()
    app.connectors = {"echo": gated}
    mark = '#tree [data-uid="ROOT"] .chat-state.working'
    tabs = "[...document.querySelectorAll('#main-panel [data-chat-tab]')].map((el) => [el.dataset.chatTab, el.getAttribute('aria-selected')])"
    visible = "document.querySelector('#main-panel .chat-pane:not([hidden])')"
    try:
        send(page, "LEAF-001", "Delegate to ROOT")
        page.wait(f"document.querySelector('{mark} .spinner')")
        page.tab.locator(mark).click()
        assert page.eval(tabs) == [["ROOT/3", "true"]]
        assert page.eval(f"[{visible}?.dataset.session, {visible}?.querySelector('.chat-msg.user .msg-part')?.textContent.trim()]") == ["ROOT/3", "Check ROOT"]
        page.tab.locator("#tab-doc").click()
        page.tab.locator(mark).dblclick()
        assert page.eval(tabs) == [["ROOT/3", "true"]] and page.eval(f"{visible}?.dataset.session") == "ROOT/3"
        assert live_chat(base, app, "ROOT")["address"] == "ROOT/2" and page.eval(f"{live_prompt}.textContent.trim()") == "Live ROOT conversation"
    finally:
        gated.release.set()
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")


HELD = [sys.executable, "-c", "import sys, time; print('held', *sys.argv[1:]); sys.stdout.flush(); time.sleep(30)"]
RUN_PANEL = "document.querySelector('#bottom-body .run-panel:not([hidden])')"
CONSOLE = ("(() => { const panel = %s; return [document.querySelectorAll('#bottom-tabs [role=tab]').length, panel.querySelector('.argv').textContent,"
           " panel.querySelector('.job-out').textContent, panel.querySelector('.run-stop').hidden, panel.querySelector('.job-state').textContent.trim(), state.job?.id ?? null]; })()") % RUN_PANEL


@pytest.mark.syngate("ASSASSIN-UI-STATUS-POPUP-RUN", "reattach")
def test_a_reloaded_page_re_attaches_to_the_running_run_and_its_run_tab_stops_it(page, server):
    base, app = server
    app.cli_prefix = HELD
    try:
        page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .status').click()")
        page.eval("document.querySelector('#tests-pop [data-run=\"test\"]').click()")
        page.wait(f"{RUN_PANEL}?.querySelector('.job-out').textContent.includes('held')")
        before = page.eval(CONSOLE)
        page.wait(f"{RUN_PANEL}.querySelector('.argv').textContent.includes('--build-dir')")
        before = page.eval(CONSOLE)
        assert before[0] == 1 and before[1].startswith("test LEAF-001 --build-dir") and before[2].startswith("held test LEAF-001 --build-dir") and before[3:] == [False, "running…", 1]
        assert page.eval("document.querySelector('#bottom-tabs .tab-close').hidden")  # a running run's tab is not closed
        reload(page)
        page.wait(f"state.job && {RUN_PANEL}?.querySelector('.job-out').textContent.includes('held') && {RUN_PANEL}.querySelector('.argv').textContent")
        after = page.eval(CONSOLE)
        assert after[0] == 1 and after[1].startswith("test LEAF-001 --build-dir") and after[2] == before[2] and after[3:] == [False, "running…", 1]  # the same run in one tab, named from its argv
        assert page.eval("document.querySelector('#bottom-tabs .tab-label').textContent") == "1. Test"  # the run's own number, the same after the reload
        page.eval(f"{RUN_PANEL}.querySelector('.run-stop').click()")
        page.wait("state.job === null")
        assert page.eval(CONSOLE)[3:5] == [True, "■ stopped"]
        snapshot = call(base, app, "/api/runtime/job/1")[1]
        assert snapshot["running"] is False and snapshot["returncode"] != 0
    finally:
        app.jobs.cancel()


RUN_TABS = "[...document.querySelectorAll('#bottom-tabs [role=tab]')].map((el) => [el.querySelector('.tab-label').textContent, el.getAttribute('aria-selected')])"
RUN_BODY = ("(() => { const panel = %s; return [document.querySelectorAll('#bottom-body .run-panel:not([hidden])').length, panel.querySelector('.argv').textContent,"
            " panel.querySelector('.job-out').textContent, panel.querySelector('.run-stop').hidden, panel.querySelector('.job-state').textContent.trim()]; })()") % RUN_PANEL
BOTTOM_SHOWN = "document.getElementById('bottom-panel').getClientRects().length > 0"


def ran(page, count=1):
    """Start `count` test runs of LEAF-001 one after the other, each awaited to its end."""
    for done in range(count):
        page.eval("run('test', ['LEAF-001'])")
        page.wait(f"document.querySelectorAll('#bottom-tabs [role=tab][data-end]').length === {done + 1}")
        page.wait("[...document.querySelectorAll('#bottom-tabs [role=tab]')].every((el) => el.title.includes('--build-dir'))")  # named from the run's argv


def show_bottom(page):
    """Show the folded bottom panel by hand: its handle unfolds the strip, a click on the tab shown there the panel."""
    page.eval("document.getElementById('bottom-handle').click()")
    page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].find((el) => el.getClientRects().length > 0).click()")


@pytest.mark.syngate("ASSASSIN-UI-TEST-RUN-OPEN")
def test_every_run_opens_a_new_selected_tab_of_the_bottom_panel_captioned_with_its_number_and_action(page):
    assert page.eval(f"[{BOTTOM_SHOWN}, document.querySelectorAll('#bottom-tabs [role=tab]').length]") == [False, 0]  # absent before a run
    page.eval("document.querySelector('#tree [data-uid=\"LEAF-001\"] .status').click()")
    page.eval("document.querySelector('#tests-pop [data-run=\"test\"]').click()")
    page.wait("document.querySelector('#bottom-tabs [role=tab][data-end=ok]')?.title.includes('--build-dir')")
    assert page.eval(RUN_TABS) == [["1. Test", "true"]] and not page.eval(BOTTOM_SHOWN)  # numbered by the run, selected, the panel folded by default
    show_bottom(page)
    ran(page)
    page.wait("document.querySelectorAll('#bottom-tabs [role=tab][data-end=ok]').length === 2")
    assert page.eval(RUN_TABS) == [["1. Test", "false"], ["2. Test", "true"]] and page.eval(BOTTOM_SHOWN)  # a new tab, selected and shown in the panel shown by hand
    assert page.eval("document.querySelectorAll('#bottom-tabs [role=tab]')[1].title").startswith("test LEAF-001 --build-dir")
    page.eval("document.querySelectorAll('#bottom-tabs [role=tab]')[0].click()")
    assert page.eval(RUN_TABS) == [["1. Test", "true"], ["2. Test", "false"]] and page.eval(RUN_BODY)[0] == 1  # one body shown: the selected tab's


@pytest.mark.syngate("ASSASSIN-UI-TEST-RUN-OUTPUT")
def test_the_console_heads_with_the_run_state_and_argv_over_its_streamed_output_and_its_stop_pill_ends_the_run(page, server):
    base, app = server
    ran(page)
    body = page.eval(RUN_BODY)
    assert body[1].startswith("test LEAF-001 --build-dir") and body[2].startswith("stub: test LEAF-001 --build-dir") and [body[0], *body[3:]] == [1, True, "✓ done"]  # an ended run: its argv over its output, no stop pill
    app.cli_prefix = HELD
    try:
        page.eval("run('test', ['LEAF-001'])")
        page.wait(f"{RUN_PANEL}?.querySelector('.job-out').textContent.includes('held') && {RUN_PANEL}.querySelector('.argv').textContent.includes('--build-dir')")
        body = page.eval(RUN_BODY)
        assert body[1].startswith("test LEAF-001 --build-dir") and body[2].startswith("held test LEAF-001 --build-dir") and body[3:] == [False, "running…"]  # streamed while the run goes on
        page.eval(f"{RUN_PANEL}.querySelector('.run-stop').click()")
        page.wait("state.job === null")
        assert page.eval(RUN_BODY)[3:] == [True, "■ stopped"]  # the stop pill ended it
    finally:
        app.jobs.cancel()


@pytest.mark.syngate("ASSASSIN-UI-BOTTOM-THEME")
def test_the_bottom_panel_draws_from_the_page_scheme_tokens_light_under_a_light_preference(page):
    ran(page)
    shown = ("(() => { const cs = (sel, p) => getComputedStyle(document.querySelector(sel))[p]; return [cs('#bottom-panel', 'backgroundColor'),"
             " cs('#bottom-panel', 'color'), cs('#bottom-panel .tabstrip', 'backgroundColor'), cs('#bottom-panel .tabstrip', 'borderBottomColor'),"
             " cs('.run-panel:not([hidden]) .bar', 'borderBottomColor'), cs('.run-panel:not([hidden]) .bar button', 'borderTopColor')]; })()")
    want = lambda: [css_color(page, "--panel"), css_color(page, "--text"), css_color(page, "--panel"), css_color(page, "--line"),
                    css_color(page, "--line"), css_color(page, "--line")]
    light = want()
    assert page.eval(shown) == light  # a light preference: the light tokens, no dark console
    page.tab.emulate_media(color_scheme="dark")
    page.wait("matchMedia('(prefers-color-scheme: dark)').matches")
    dark = want()
    assert dark != light and page.eval(shown) == dark  # the dark scheme redefines the same tokens


@pytest.mark.syngate("ASSASSIN-UI-TEST-RUN-CLOSE")
def test_the_close_mark_removes_an_ended_run_console_a_new_run_closing_none_and_the_panel_going_with_its_last_tab(page):
    ran(page, 2)
    show_bottom(page)
    assert page.eval(RUN_TABS) == [["1. Test", "false"], ["2. Test", "true"]]  # the new run closed nothing
    inside = "(() => { const close = document.querySelector('#bottom-tabs .tab-close').getBoundingClientRect(), tab = document.querySelector('#bottom-tabs .tab').getBoundingClientRect();" \
             " return close.left >= tab.left && close.right <= tab.right && close.top >= tab.top && close.bottom <= tab.bottom; })()"
    assert page.eval(inside)  # the close mark stands inside its tab's frame
    page.eval("document.querySelectorAll('#bottom-tabs .tab-close')[0].click()")
    assert page.eval(RUN_TABS) == [["2. Test", "true"]]
    page.eval("document.querySelector('#bottom-tabs .tab-close').click()")
    assert page.eval(f"[{BOTTOM_SHOWN}, document.querySelectorAll('#bottom-body .run-panel').length]") == [False, 0]  # the panel goes with its last tab


@pytest.mark.syngate("ASSASSIN-UI-TEST-RUN-KEEP")
def test_the_run_consoles_stay_across_a_page_reload_replayed_as_the_server_kept_them_the_selected_one_selected(page, server):
    base, app = server
    ran(page, 2)
    assert call(base, app, "/api/runtime/job/1")[1]["lines"][0].startswith("stub: test LEAF-001")  # the server keeps an ended run once the next one started
    page.eval("document.querySelectorAll('#bottom-tabs [role=tab]')[0].click()")
    reload(page)
    page.wait("[...document.querySelectorAll('#bottom-tabs [role=tab][data-end=ok] .tab-label')].map((el) => el.textContent).join() === '1. Test,2. Test'")
    assert page.eval(RUN_TABS) == [["1. Test", "true"], ["2. Test", "false"]]  # both consoles back, in their order, the selected one selected
    body = page.eval(RUN_BODY)
    assert body[1].startswith("test LEAF-001 --build-dir") and body[2].startswith("stub: test LEAF-001") and body[4] == "✓ done"  # replayed from the start
    page.eval("document.querySelectorAll('#bottom-tabs .tab-close')[1].click()")
    reload(page)
    page.wait("document.querySelector('#bottom-tabs [role=tab][data-end=ok]')?.title.includes('--build-dir')")
    assert page.eval(RUN_TABS) == [["1. Test", "true"]]  # a closed console stays closed
    page.eval("sessionStorage.setItem('assassin-runs', JSON.stringify({ boot: state.boot, ids: [1, 99], selected: 1 }))")
    reload(page)
    page.wait("document.querySelector('#bottom-tabs [role=tab][data-end=ok]')")
    page.wait("document.querySelectorAll('#bottom-tabs [role=tab]').length === 1")  # a run the server no longer holds leaves no tab


class HeldConnector(EchoConnector):
    """An echo whose turns run until `go` is set."""

    def __init__(self):
        super().__init__()
        self.go = threading.Event()

    def dispatch(self, *args, **kwargs):
        self.go.wait(20)
        return super().dispatch(*args, **kwargs)


WIRE_ROWS = ("[...document.querySelectorAll('#bottom-body .wire-entry')].map((row) => [row.dataset.kind, row.querySelector('.wire-route').textContent,"
             " row.querySelector('.wire-outcome').textContent, row.querySelector('.wire-body').hidden, row.classList.contains('failure')])")
WIRE_COUNT = "document.querySelectorAll('#bottom-body .wire-entry').length"


def held_session(app, uid="LEAF-001"):
    """A session of `uid` the server holds with one message and no turn run, so its wire log holds what a test appends alone. -> its address."""
    with app._chat_lock:
        chat = app._numbered(app._chat(uid))
        chat.log.append({"role": "user", "text": "hi"})
        app._bump()
    return chat.address


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-OPEN")
def test_a_turn_of_a_session_opens_its_log_tab_selected_and_shown_one_tab_per_session_however_many_turns(server, chrome):
    base, app = server
    held = HeldConnector()
    page = item_page(server, chrome, echo=held)
    assert page.eval(f"[{BOTTOM_SHOWN}, document.querySelectorAll('#bottom-tabs [role=tab]').length]") == [False, 0]  # no tab before a turn
    call(base, app, "/api/turn", {"uid": "LEAF-001", "text": "hi", "connector": "echo", "model": "model-a", "effort": "low"})
    page.wait("document.querySelector('#bottom-tabs [data-wire=\"LEAF-001/1\"] .spinner')", timeout=15)  # a turn started elsewhere, found running
    assert page.eval(RUN_TABS) == [["LEAF-001/1 log", "true"]] and not page.eval(BOTTOM_SHOWN)  # selected, the panel folded by default
    page.wait(f"{WIRE_COUNT} >= 2")  # the turn's entries so far, live
    held.go.set()
    page.wait("!document.querySelector('#bottom-tabs [data-wire] .spinner')", timeout=15)
    page.eval("openChat(state.docRows.find((r) => r.uid === 'LEAF-001'), true)")  # the live session, shown
    page.eval("sendChat(state.docRows.find((r) => r.uid === 'LEAF-001'), null, false, 'again')")  # a turn started from this page
    page.wait("document.querySelectorAll('#bottom-body .wire-turn').length === 2", timeout=15)
    assert page.eval(RUN_TABS) == [["LEAF-001/1 log", "true"]]  # the same tab, not another
    assert page.eval("document.body.classList.contains('bottom-folded')") and not page.eval(BOTTOM_SHOWN)  # selected, the folded panel staying folded
    page.wait("!liveOf('LEAF-001').turn && liveOf('LEAF-001').log.filter((m) => m.role === 'ai').length === 2", timeout=15)  # a new chat is refused while the turn runs
    page.eval("(() => { document.querySelector('.chat-setup').click(); document.querySelector('#status-menu [data-chat-reset=\"begin\"]').click(); })()")
    page.wait("state.live.get('LEAF-001') === 'LEAF-001/2'")
    show_bottom(page)
    page.eval("sendChat(state.docRows.find((r) => r.uid === 'LEAF-001'), null, false, 'anew')")  # a turn of another session of the item
    page.wait("document.querySelector('#bottom-tabs [data-wire=\"LEAF-001/2\"]')", timeout=15)
    assert page.eval(RUN_TABS) == [["LEAF-001/1 log", "false"], ["LEAF-001/2 log", "true"]] and page.eval(BOTTOM_SHOWN)  # a tab of its own, shown in the panel shown by hand


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-ENTRIES")
def test_raw_view_entries_stand_in_log_order_folded_to_their_header_a_failure_marked_and_unfolded_a_blob_fetched_at_unfold(page, server):
    base, app = server
    address = held_session(app)
    body = {"body": "x" * 5000}  # past the blob limit: a reference until unfolded
    asked = app.wire.append(address, f"{address}:1", "request", "connection mix", "POST https://mix.example/v1", body)
    app.wire.append(address, f"{address}:1", "chunk", "connection mix", "orchestrator", ["data: a", "data: b"], answers=asked)
    app.wire.append(address, f"{address}:1", "response", "connection mix", "orchestrator", {"status": 200}, answers=asked)
    page.eval(f"reloadChats().then(() => attachWire('{address}', {{ view: 'raw' }})).then(() => null)")
    page.wait(f"{WIRE_COUNT} === 3")
    assert page.eval(WIRE_ROWS) == [["request", "connection mix → POST https://mix.example/v1", "200", True, False],  # its outcome: the response answering it
                                    ["chunk", "connection mix → orchestrator", "2 lines", True, False],
                                    ["response", "connection mix → orchestrator", "200", True, False]]
    times = page.eval("[...document.querySelectorAll('#bottom-body .wire-time')].map((el) => el.textContent)")
    assert all(len(time) == 12 and time[2] == time[5] == ":" and time[8] == "." for time in times)  # local time to the millisecond
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-answers')].map((el) => el.textContent)") == [f"↩ {asked}"] * 2
    app.wire.append(address, f"{address}:2", "failure", "cli claude", "orchestrator", {"message": "exit 1\nstderr tail"}, stage="cli claude")
    page.wait(f"{WIRE_COUNT} === 4")  # arrived by the long poll
    assert page.eval(WIRE_ROWS)[3] == ["failure", "cli claude → orchestrator", "cli claude exit 1", False, True]  # marked, shown unfolded
    assert page.eval("document.querySelectorAll('#bottom-body .wire-entry')[3].querySelector('pre').textContent") == json.dumps({"message": "exit 1\nstderr tail"}, indent=2)
    assert page.eval("[...document.querySelectorAll('#bottom-body .wire-turn')].map((el) => el.textContent)") == [f"turn {address}:1", f"turn {address}:2"]
    page.eval("document.querySelector('#bottom-body .wire-entry .wire-head').click()")
    page.wait("document.querySelector('#bottom-body .wire-entry[data-kind=request] pre')")
    assert page.eval("document.querySelector('#bottom-body .wire-entry[data-kind=request] pre').textContent") == json.dumps(body, indent=2)  # the blob verbatim
    page.eval("document.querySelector('#bottom-body .wire-entry .wire-head').click()")
    assert page.eval(WIRE_ROWS)[0][3] is True  # folded again


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-KEEP")
def test_log_tabs_stay_across_a_reload_the_selected_one_selected_and_close_with_their_close_mark(page, server):
    base, app = server
    address = held_session(app)
    app.wire.append(address, f"{address}:1", "message", "user", "orchestrator", {"text": "hi"})
    ran(page)
    page.eval(f"reloadChats().then(() => attachWire('{address}')).then(() => null)")
    page.wait(f"{WIRE_COUNT} === 1")
    assert page.eval(RUN_TABS) == [["1. Test", "false"], ["LEAF-001/1 log", "true"]]
    reload(page)
    page.wait(f"document.querySelector('#bottom-tabs [data-end=ok] .tab-label')?.textContent === '1. Test' && {WIRE_COUNT} === 1")
    assert page.eval(RUN_TABS) == [["1. Test", "false"], ["LEAF-001/1 log", "true"]]  # back in their order, the log selected and read again
    page.eval("document.querySelector('#bottom-tabs [data-wire]').parentElement.querySelector('.tab-close').click()")
    assert page.eval(RUN_TABS) == [["1. Test", "true"]] and page.eval("document.querySelectorAll('#bottom-body .wire-panel').length") == 0
    reload(page)
    page.wait("document.querySelector('#bottom-tabs [data-end=ok] .tab-label')?.textContent === '1. Test'")
    assert page.eval(RUN_TABS) == [["1. Test", "true"]]  # a closed log stays closed


@pytest.mark.syngate("ASSASSIN-UI-CHAT-RUN-MENU")
def test_the_log_entry_of_the_chat_setup_menu_opens_the_log_tab_of_the_session_shown_with_no_turn_running(server, chrome):
    base, app = server
    address = held_session(app)
    app.wire.append(address, f"{address}:1", "message", "user", "orchestrator", {"text": "hi"})
    page = item_page(server, chrome)
    page.eval("openChat(state.docRows.find((r) => r.uid === 'LEAF-001'), true)")  # the live session, shown
    assert page.eval("document.querySelectorAll('#bottom-tabs [role=tab]').length") == 0
    for _ in range(2):  # opened, then selected again and shown from a folded panel
        page.eval("document.querySelector('.chat-setup').click()")
        assert page.eval("[document.querySelector('#status-menu [data-chat-wire]').textContent, document.querySelector('#status-menu [data-chat-wire]').disabled]") == ["≡ Log", False]
        page.eval("document.querySelector('#status-menu [data-chat-wire]').click()")
        assert not page.eval(MENU_OPEN) and page.eval(RUN_TABS) == [["LEAF-001/1 log", "true"]] and page.eval(BOTTOM_SHOWN)
        assert page.eval("!document.body.classList.contains('bottom-folded')")
        page.wait(f"{WIRE_COUNT} === 1")
        page.eval("setBottomFolded(true)")


BOTTOM_HEIGHT = "Math.round(document.getElementById('bottom-body').getBoundingClientRect().height)"
BOTTOM_GRIP = "(() => { const r = document.getElementById('bottom-splitter').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()"


@pytest.mark.syngate("ASSASSIN-UI-BOTTOM-SPLITTER")
def test_the_bottom_splitter_resizes_the_bottom_panel_within_its_height_limits_and_double_click_resets_it(page):
    ran(page)
    show_bottom(page)
    default, high = page.eval(BOTTOM_HEIGHT), page.eval("innerHeight")
    assert default == round(0.3 * high)

    def drag(to):
        x, y = page.eval(BOTTOM_GRIP)
        page.mouse("mousePressed", x, y)
        page.mouse("mouseMoved", x, to(y))
        page.mouse("mouseReleased", x, to(y))

    drag(lambda y: y - 80)
    assert page.eval(BOTTOM_HEIGHT) == default + 80 and page.eval("sessionStorage.getItem('assassin-bottom-height')") == str(default + 80)
    drag(lambda y: 1)
    assert page.eval(BOTTOM_HEIGHT) == round(0.75 * high)  # no higher than its limit
    drag(lambda y: high - 1)
    assert page.eval(BOTTOM_HEIGHT) == 5 * 16  # nor lower
    x, y = page.eval(BOTTOM_GRIP)
    page.mouse("mousePressed", x, y, clicks=2)
    page.mouse("mouseReleased", x, y, clicks=2)
    assert page.eval(BOTTOM_HEIGHT) == default and page.eval("sessionStorage.getItem('assassin-bottom-height')") is None
    page.eval("document.getElementById('bottom-splitter').focus()")
    page.eval(KEY % ("document.getElementById('bottom-splitter')", "ArrowUp"))
    assert page.eval(BOTTOM_HEIGHT) == default + 16
    page.eval("setBottomHeight(0)")


BOTTOM_LOOK = "(() => { const shown = (el) => el.getClientRects().length > 0, hide = document.getElementById('bottom-hide');" \
              " return [shown(document.getElementById('bottom-body')), shown(document.getElementById('bottom-splitter')), [...document.querySelectorAll('#bottom-tabs [role=tab]')].filter(shown).length," \
              " hide.getAttribute('aria-expanded'), Math.round(document.getElementById('bottom-panel').getBoundingClientRect().bottom) === innerHeight]; })()"


@pytest.mark.syngate("ASSASSIN-UI-BOTTOM-HIDE")
def test_the_bottom_hide_mark_folds_the_panel_to_a_corner_handle_whose_click_unfolds_the_one_tab_strip_while_hovered_and_a_tab_shows_the_panel(page):
    ran(page, 2)
    folded = "[document.body.classList.contains('bottom-folded'), document.getElementById('bottom-handle').getClientRects().length > 0]"
    assert page.eval(BOTTOM_LOOK)[:4] == [False, False, 0, "false"] and page.eval(folded) == [True, True]  # folded by default: both runs behind the handle
    show_bottom(page)
    mark = "(() => { const el = document.getElementById('bottom-hide'), r = el.getBoundingClientRect(), s = document.getElementById('bottom-splitter').getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);" \
           " return [el.tagName, getComputedStyle(el).borderRadius, Boolean(el.querySelector('svg')), Math.abs((r.top + r.bottom) / 2 - (s.top + s.bottom) / 2) < 1, innerWidth - r.right < 48, el.contains(at)]; })()"
    assert page.eval(mark) == ["BUTTON", "50%", True, True, True, True]  # a round mark centred over the splitter near its right end, on top of it
    assert page.eval(BOTTOM_LOOK) == [True, True, 1, "true", True]  # shown by hand, both runs gathered under one tab
    page.eval("document.querySelectorAll('#bottom-tabs [role=tab]')[0].click()")  # the first run the front of the group
    handle = "(() => { const el = document.getElementById('bottom-handle'), r = el.getBoundingClientRect();" \
             " return [el.getClientRects().length > 0, el.tagName, el.querySelectorAll('svg rect').length, r.left < 1, Math.round(r.bottom) === innerHeight, el.getAttribute('aria-expanded'), el.querySelectorAll('[role=tab]').length]; })()"
    strip = "(() => { const panel = document.getElementById('bottom-panel').getBoundingClientRect(), grip = document.getElementById('bottom-handle').getBoundingClientRect();" \
            " return [[...document.querySelectorAll('#bottom-tabs [role=tab]')].filter((el) => el.getClientRects().length > 0).length, Math.round(panel.bottom) === innerHeight, panel.left >= grip.right - 1," \
            " document.getElementById('bottom-body').getClientRects().length > 0, document.querySelectorAll('[aria-label=\"run consoles\"]').length]; })()"
    page.eval("document.getElementById('bottom-hide').click()")
    assert page.eval(BOTTOM_LOOK)[:3] == [False, False, 0] and not page.eval(BOTTOM_SHOWN)  # folded: no body, no splitter, no strip
    assert page.eval(handle) == [True, "BUTTON", 3, True, True, "false", 0]  # a triple-stripe handle at the window's bottom-left corner, holding no tab
    assert not page.eval("document.getElementById('bottom-hide').getClientRects().length")  # the handle takes the mark's place
    page.eval("document.getElementById('bottom-handle').click()")
    assert page.eval(strip) == [1, True, True, False, 1]  # the one tab bar unfolded beside the handle at the window's foot, the body still folded
    assert page.eval("document.getElementById('bottom-handle').getAttribute('aria-expanded')") == "true"
    x, y = page.eval("(() => { const r = document.querySelector('#bottom-tabs [role=tab]').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()")
    page.mouse("mouseMoved", x, y)
    assert page.eval(strip)[0] == 1  # stays while the pointer hovers it
    page.mouse("mouseMoved", x, 5)
    assert page.eval(strip)[0] == 0 and page.eval(handle)[0]  # folds away with the pointer leaving, the handle left
    page.eval("document.getElementById('bottom-handle').click()")
    page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].find((el) => el.getClientRects().length > 0).click()")
    assert page.eval(BOTTOM_LOOK) == [True, True, 1, "true", True]  # a click on a tab shows the panel
    assert not page.eval(handle)[0]
    assert page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].map((el) => el.getAttribute('aria-selected'))") == ["true", "false"]  # with that tab
    page.eval("document.getElementById('bottom-hide').click()")
    page.eval("run('test', ['LEAF-001'])")  # a run starting while folded
    page.wait("document.querySelectorAll('#bottom-tabs [role=tab][data-end]').length === 3")
    assert page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].map((el) => el.getAttribute('aria-selected'))") == ["false", "false", "true"]  # its tab joined the strip, selected
    assert page.eval("document.body.classList.contains('bottom-folded')") and not page.eval(BOTTOM_SHOWN) and page.eval(handle)[0]  # the panel staying folded
    page.eval("document.getElementById('bottom-handle').click()")
    assert page.eval(strip) == [1, True, True, False, 1]  # the strip, the new tab at the front of its group
    page.eval("[...document.querySelectorAll('#bottom-tabs [role=tab]')].find((el) => el.getClientRects().length > 0).click()")
    assert page.eval(BOTTOM_LOOK) == [True, True, 1, "true", True]  # shown by hand


@pytest.mark.syngate("ASSASSIN-UI-TREE-HEAD")
def test_the_tree_panel_heads_with_the_title_syngate_status_states_and_search_and_the_page_has_no_header(page):
    inside = "['project-title', 'counts', 'gate-banner', 'engine-state', 'engine-restart', 'page-update', 'save-state', 'search']" \
             ".map((id) => Boolean(document.getElementById(id).closest('#tree-head')))"
    assert page.eval(inside) == [True] * 8
    assert page.eval("[document.querySelector('header'), document.getElementById('help').closest('#tree-pane')]") == [None, None]  # no header; the keys button stays out
    head = "(() => { const head = document.getElementById('tree-head'), tree = document.getElementById('tree');" \
           " return [head.parentElement.id, getComputedStyle(head).position, head.getBoundingClientRect().bottom <= tree.getBoundingClientRect().top + 1, document.getElementById('project-title').textContent]; })()"
    assert page.eval(head) == ["tree-pane", "sticky", True, "Root branch"]  # pinned over the outline it heads
    line = "(() => { const t = document.getElementById('project-title').getBoundingClientRect(), c = document.getElementById('counts').getBoundingClientRect();" \
           " return [document.getElementById('counts').children.length > 0, t.top < c.bottom && c.top < t.bottom]; })()"
    assert page.eval(line) == [True, True]  # the title and the status chips share one line while there is room


RAIL = "(() => { const shown = (el) => el.getClientRects().length > 0, rail = document.getElementById('tree-rail'), bulb = document.getElementById('rail-bulb');" \
       " return [shown(document.getElementById('tree-pane')), shown(document.getElementById('splitter')), shown(rail), document.getElementById('rail-open').textContent.trim()," \
       " document.getElementById('rail-title').textContent, getComputedStyle(document.querySelector('#rail-title .vertical')).writingMode, bulb.className, bulb.textContent]; })()"


@pytest.mark.syngate("ASSASSIN-UI-TREE-COLLAPSE")
def test_the_hide_mark_folds_the_outline_to_a_rail_whose_title_or_menu_button_unfolds_it_at_the_width_it_had(page, server):
    _, app = server
    width = "Math.round(document.getElementById('tree-pane').getBoundingClientRect().width)"
    page.eval("setTreeWidth(500)")
    mark = "(() => { const el = document.getElementById('tree-collapse'), r = el.getBoundingClientRect(), s = document.getElementById('splitter').getBoundingClientRect(), at = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);" \
           " return [el.tagName, getComputedStyle(el).borderRadius, Boolean(el.querySelector('svg')), Math.abs((r.left + r.right) / 2 - (s.left + s.right) / 2) < 1, r.top - s.top < 16, el.contains(at)]; })()"
    assert page.eval(mark) == ["BUTTON", "50%", True, True, True, True]  # a round mark centred over the top of the splitter, on top of the head and the splitter
    assert page.eval(RAIL)[:3] == [True, True, False]
    page.eval("document.getElementById('tree-collapse').click()")
    assert page.eval(RAIL) == [False, False, True, "☰", "Root branch", "vertical-rl", "bulb gray", ""]  # the rail: ☰, the title set vertically, the bulb without text
    assert page.eval("[sessionStorage.getItem('assassin-tree-folded'), Math.round(document.getElementById('tree-rail').getBoundingClientRect().left)]") == ["1", 0]
    page.eval("document.getElementById('rail-title').click()")
    assert page.eval(RAIL)[:3] == [True, True, False] and page.eval(width) == 500  # unfolded at the width it had
    page.eval("document.getElementById('tree-collapse').click()")
    page.eval("document.getElementById('rail-open').click()")
    assert page.eval(RAIL)[:3] == [True, True, False] and page.eval(width) == 500 and page.eval("sessionStorage.getItem('assassin-tree-folded')") is None
    page.eval("document.getElementById('tree-collapse').click()")
    with open(app.run_coverage, "a") as coverage:
        coverage.write(json.dumps({"tags": ["LEAF-001"], "passed": False, "name": "", "log": ""}) + "\n")
    page.wait("document.getElementById('rail-bulb').classList.contains('red')")  # a failed test turns the bulb red
    assert page.eval("document.getElementById('rail-bulb').title") == "2 failed"  # its title the counts: the leaf and the root over it
    page.eval("document.getElementById('rail-open').click()")
    page.eval("setTreeWidth(0)")


@pytest.mark.syngate("ASSASSIN-UI-MAIN-TABS")
def test_the_main_tab_panel_right_of_the_outline_holds_the_document_as_its_first_tab_and_the_keys_button_at_its_strip_end(page):
    tabs = "[...document.querySelectorAll('#main-panel [role=tab]')].map((el) => [el.textContent, el.getAttribute('aria-selected'), el.getAttribute('aria-controls')])"
    assert page.eval(tabs)[0] == ["Root branch", "true", "doc-pane"]  # captioned with the project title
    assert page.eval("[document.getElementById('doc-pane').getAttribute('role'), Boolean(document.getElementById('doc').closest('#main-panel'))]") == ["tabpanel", True]
    place = "(() => { const panel = document.getElementById('main-panel').getBoundingClientRect(), strip = document.querySelector('#main-panel .tabstrip'), help = document.getElementById('help');" \
            " return [Math.abs(panel.left - document.getElementById('splitter').getBoundingClientRect().right) < 1, Math.abs(panel.right - innerWidth) < 1, panel.top < 1," \
            " strip.lastElementChild === help, strip.getBoundingClientRect().right - help.getBoundingClientRect().right < 24]; })()"
    assert page.eval(place) == [True, True, True, True, True]  # right of the outline up to the window's edge, the keys button closing the strip on the right
    page.eval("document.getElementById('help').click()")
    assert page.eval("document.getElementById('help-pop').matches(':popover-open')")


@pytest.mark.syngate("ASSASSIN-UI-KEYS")
def test_the_keys_walk_the_focused_pane_tab_reaches_the_selected_row_its_tools_and_block_and_the_chat_keys_act_on_it(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-002", "Frozen\n\nIt shall freeze.\n", parents=("ROOT",), tests=None)
    gated = GatedConnector()
    page = item_page(server, chrome, echo=gated)
    page.eval("select('LEAF-002', 'ROOT/LEAF-002')")
    page.eval("document.getElementById('search').focus()")
    assert [tab(page) for _ in range(11)] == ["LEAF-002 row", "status", "splitter", "tree-collapse", "tab-doc", "new-agent", "help", "LEAF-002 block", "block-handle", "status", "body"]  # the selected row, its tools, the main tab strip, the selected block, its handle and label: nothing else in the way
    assert page.eval("[...document.querySelectorAll('#tree .row:not(.selected) button, #doc .block:not(.selected) legend .status, #doc .block:not(.selected) > .block-handle')].every((el) => el.tabIndex === -1)")
    page.eval("document.getElementById('search').focus()")
    tab(page)
    press(page, "ArrowUp", "ArrowUp", 38)
    assert page.eval(f"[state.selected, {FOCUS}, getComputedStyle(document.activeElement).outlineStyle]") == ["LEAF-001", "LEAF-001 row", "solid"]  # the tree walks its rows, the focus ring with it
    press(page, "Home", "Home", 36)
    assert page.eval(f"[state.selected, {FOCUS}]") == ["ROOT", "ROOT row"]
    for _ in range(7):
        tab(page)
    press(page, "ArrowDown", "ArrowDown", 40)
    assert page.eval(f"[state.selected, {FOCUS}, getComputedStyle(document.activeElement).outlineStyle]") == ["LEAF-001", "LEAF-001 block", "solid"]  # the document walks its blocks
    press(page, "/", "Slash", 191)
    assert page.eval(FOCUS) == "search"
    press(page, "?", "Slash", 191, 8)
    assert page.eval("[document.getElementById('help-pop').matches(':popover-open'), document.getElementById('search').value]") == [False, "?"]  # not while typing
    page.eval("(() => { const f = document.getElementById('search'); f.value = ''; f.dispatchEvent(new Event('input', { bubbles: true })); f.blur(); })()")
    press(page, "?", "Slash", 191, 8)
    assert page.eval("document.getElementById('help-pop').matches(':popover-open')")
    press(page, "?", "Slash", 191, 8)
    assert page.eval("document.getElementById('help-pop').matches(':popover-open')") is False
    page.eval("select('LEAF-002', 'ROOT/LEAF-002', { focus: 'block' })")
    press(page, "m", "KeyM", 77)
    assert page.eval(MENU_ENTRIES) == [True, ["add-parent", "add", "delete"]] and page.eval("document.activeElement.getAttribute('role')") == "menuitem"  # m: the row menu of the focused block
    press(page, "Escape", "Escape", 27)
    assert page.eval(f"[{MENU_OPEN}, {FOCUS}]") == [False, "LEAF-002 block"]
    press(page, "s", "KeyS", 83)
    assert page.eval(POPUP)[:2] == [True, "LEAF-002"]  # s: its status popup
    page.eval("document.getElementById('tests-pop').hidePopover()")
    page.eval("select('LEAF-001', 'ROOT/LEAF-001', { focus: 'row' })")
    press(page, "s", "KeyS", 83)
    assert page.eval(POPUP)[:2] == [True, "LEAF-001"]  # the same keys on a focused row
    page.eval("document.getElementById('tests-pop').hidePopover()")
    press(page, "m", "KeyM", 77)
    assert page.eval(MENU_ENTRIES) == [True, ["add-parent", "add", "delete"]]
    press(page, "Escape", "Escape", 27)
    assert page.eval(FOCUS) == "LEAF-001 row"  # m on a focused row: its menu, Esc back to the row
    enter_reply(page, "LEAF-001")
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-input').focus()")
    assert tab(page) == "pill" and page.eval("document.activeElement.classList.contains('chat-hide')")  # Tab from the reply line reaches the state pill first
    strip = [tab(page) for _ in range(6)]
    assert strip == ["chat-setup", "pill", "pill", "pill", "pill", "pill"]  # then setup, the four permissions and the advanced list
    divider = f"getComputedStyle({LEAF_BLOCK}.querySelector('.chat-setup')).borderLeftStyle"
    assert page.eval(divider) == "none"  # the setup pill alone, no divider left of it
    assert page.eval("[...document.querySelectorAll('.block-ai .pill.chat-mode, .block-ai .pill.chat-advanced')].length + 3") == 8 and page.eval("document.activeElement.classList.contains('chat-advanced')")
    send(page, "LEAF-001", "Slow one")
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-ai .chat-stop')")
    page.eval(f"{LEAF_BLOCK}.focus()")
    press(page, ".", "Period", 190, 2)
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.stopped')")  # Ctrl+. on the block stops its turn
    assert gated.interrupted


@pytest.mark.syngate("ASSASSIN-UI-STYLE-SOURCE", "buttons")
def test_every_control_is_a_button_with_a_focus_ring_operable_by_keyboard(server, chrome):
    narrated = NarratingConnector()
    narrated.more.set()
    narrated.release.set()
    page = open_chat(server, chrome, echo=narrated)
    send(page, "LEAF-001", "Hi")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    page.eval(f"{LEAF_BLOCK}.querySelector('.turn-head').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.step-line')")
    controls = "#tree .status, #tree .chat-state, #doc legend .status, #doc .block-handle, #doc .block-ai > .pill:not(.chat-pill):not(.save-mark), #doc .chat-pill > *, #doc .msg-tools > *," \
               " #doc .turn-head:not(.bare), #doc .step-line, #sel-tools > *, #counts > *, #help, #tree-collapse, #main-panel [role=tab]"
    assert page.eval(f"[...document.querySelectorAll('{controls}')].map((el) => el.tagName)").count("BUTTON") == page.eval(f"document.querySelectorAll('{controls}').length") >= 20
    assert page.eval("document.querySelectorAll('[role=button]:not(button), [role=switch]:not(button), [role=checkbox]:not(button)').length") == 0
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-input').focus()")
    tab(page)
    ring = "(() => { const s = getComputedStyle(document.activeElement); return [document.activeElement.className, s.outlineStyle, s.outlineColor]; })()"
    assert page.eval(ring) == ["pill chat-hide", "solid", css_color(page, "--accent")]  # reached by Tab: the focus ring
    assert tab(page, back=True) == "block-text" and page.eval("document.activeElement.classList.contains('chat-input')")
    for mark in ("msg-sibling", "msg-child", "msg-fold", "prune-mark", "step-line"):  # the reply's marks precede its line, its prune switch and the turn's steps come before them
        assert tab(page, back=True) == mark
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-fold').focus()")
    assert page.eval(f"[{FOCUS}, getComputedStyle(document.activeElement.parentElement).opacity]") == ["msg-fold", "1"]  # the marks of a message take the focus, and show with it
    press(page, " ", "Space", 32)
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai.dropped')")
    mode = f"{LEAF_BLOCK}.querySelector('.chat-mode')"
    before = page.eval(f"{mode}.getAttribute('aria-checked')")
    page.eval(f"{mode}.focus()")
    press(page, " ", "Space", 32)
    page.wait(f"{mode}.getAttribute('aria-checked') !== '{before}'")  # Space switches a permission
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-hide').focus()")
    press(page, "Enter", "Enter", 13)
    assert page.eval(f"[{LEAF_BLOCK}.classList.contains('chatting'), document.activeElement === {LEAF_BLOCK}]") == [False, True]  # Enter hides the chat, the block takes the focus back


SEARCH_TYPED = "(() => { const f = document.getElementById('search'); f.value = '%s'; f.dispatchEvent(new Event('input', { bubbles: true })); })()"
SEARCH_AT = "[state.selected, state.path, document.querySelector('#tree .row.selected')?.dataset.path, document.querySelector('#doc .block.selected')?.dataset.path]"
SEARCH_INVALID = "document.getElementById('search').getAttribute('aria-invalid')"


@pytest.mark.syngate("ASSASSIN-UI-SEARCH")
def test_the_search_selects_the_first_match_as_it_is_typed_unfolding_the_outline_and_scrolling_both_panes_to_it(page, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n" + "\n\n".join(f"Line {i} of a long root statement." for i in range(45)) + "\n", parents=())
    make_item(syngate_dir, "LEAF-002", "**Frozen** thing\n\nIt shall freeze.\n", parents=("ROOT",), tests=None)
    make_item(syngate_dir, "LEAF-004", "Nested\n\nIt shall hide a needle.\n", parents=("LEAF-001",), tests=None)
    page.wait("state.model.items['LEAF-004'] && state.model.items['LEAF-002'] && state.model.items['ROOT'].description_raw.includes('Line 44')")
    pane, block = "document.getElementById('doc-pane')", "document.querySelector('#doc .block[data-uid=\"%s\"]')"
    assert page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001", "ROOT/LEAF-002"] and page.eval(f"!inView({block % 'LEAF-002'}, {pane})")  # LEAF-004 folded away, LEAF-002 below the long root
    page.eval(SEARCH_TYPED % "freeze")
    assert page.eval(SEARCH_AT) == ["LEAF-002", "ROOT/LEAF-002", "ROOT/LEAF-002", "ROOT/LEAF-002"]  # selected in both panes
    assert page.eval(f"inView({block % 'LEAF-002'}, {pane})")  # the document scrolled to it
    assert page.eval(PATHS % "#doc") == ["ROOT", "ROOT/LEAF-001", "ROOT/LEAF-001/LEAF-004", "ROOT/LEAF-002"]  # nothing is narrowed
    page.eval(SEARCH_TYPED % "SHALL")
    assert page.eval(SEARCH_AT)[:2] == ["LEAF-001", "ROOT/LEAF-001"]  # of several matches the first of the document, whatever the case
    page.eval(SEARCH_TYPED % "frozen thing")
    assert page.eval(SEARCH_AT)[:2] == ["LEAF-002", "ROOT/LEAF-002"]  # the header as the outline shows it, its markdown reduced to the text
    page.eval(SEARCH_TYPED % "leaf-001")
    assert page.eval(SEARCH_AT)[:2] == ["LEAF-001", "ROOT/LEAF-001"]  # a UID
    page.eval(f"{pane}.scrollTop = 0")
    assert page.eval(f"!inView({block % 'LEAF-004'}, {pane})") and page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001", "ROOT/LEAF-002"]
    page.eval(SEARCH_TYPED % "")
    assert page.eval(SEARCH_AT)[0] == "LEAF-001" and page.eval(SEARCH_INVALID) is None  # no text, nothing searched
    page.tab.locator('#search').click()
    page.tab.keyboard.type("needle")
    page.wait("state.selected === 'LEAF-004'")  # found while it is typed
    assert page.eval(SEARCH_AT) == ["LEAF-004"] + ["ROOT/LEAF-001/LEAF-004"] * 3
    assert page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001", "ROOT/LEAF-001/LEAF-004", "ROOT/LEAF-002"]  # the outline unfolded down to it
    assert page.eval(f"[inView({block % 'LEAF-004'}, {pane}), {FOCUS}]") == [True, "search"]  # the document scrolled to it, the focus staying in the field
    page.eval(SEARCH_TYPED % "no such text")
    assert page.eval(SEARCH_AT)[0] == "LEAF-004" and page.eval(SEARCH_INVALID) == "true"  # nothing found: the selection stays, the field is marked
    assert page.eval("getComputedStyle(document.getElementById('search')).borderTopColor") == css_color(page, "--red")
    page.eval(SEARCH_TYPED % "freeze")
    assert page.eval(SEARCH_INVALID) is None and page.eval(SEARCH_AT)[0] == "LEAF-002"


@pytest.mark.syngate("ASSASSIN-UI-SEARCH-CLEAR")
def test_the_clear_mark_is_a_round_button_at_the_field_end_shown_while_it_holds_text_and_empties_it_keeping_the_selection(page):
    clear, field = "document.getElementById('search-clear')", page.tab.locator('#search')
    assert page.eval(f"getComputedStyle({clear}).display") == "none"  # no text, no mark
    field.click()
    page.tab.keyboard.type("leaf")
    look = "(() => { const f = document.getElementById('search'), box = f.getBoundingClientRect(), el = document.getElementById('search-clear'), r = el.getBoundingClientRect();" \
           " return [el.tagName, getComputedStyle(el).borderRadius, Boolean(el.querySelector('svg')), el.getAttribute('aria-label'), Math.abs(r.width - r.height) < 1," \
           " r.right <= box.right && box.right - r.right < 16, r.top >= box.top && r.bottom <= box.bottom && Math.abs((r.top + r.bottom) / 2 - (box.top + box.bottom) / 2) < 2," \
           " parseFloat(getComputedStyle(f).paddingRight) >= r.width]; })()"
    assert page.eval(look) == ["BUTTON", "50%", True, "clear the search", True, True, True, True]  # round, with a cross, inside the field's end, the text kept clear of it
    assert page.eval("state.selected") == "LEAF-001"
    assert tab(page) == "search-clear"  # in the Tab order while shown
    page.tab.locator('#search-clear').click()
    assert page.eval(f"[document.getElementById('search').value, state.search, state.selected, {FOCUS}, getComputedStyle({clear}).display]") == ["", "", "LEAF-001", "search", "none"]


@pytest.mark.syngate("ASSASSIN-UI-STATUS-FILTER")
def test_the_status_chips_narrow_both_panes_to_the_chosen_statuses_keeping_ancestors_and_unfolding_to_every_match_and_refuse_a_move(violated_page, server):
    page, (_, app) = violated_page, server
    page.eval("toggle('ROOT')")
    assert page.eval(PATHS % "#tree") == ["ROOT"]
    with open(app.run_coverage, "a") as coverage:
        coverage.write(json.dumps({"tags": ["LEAF-001"], "passed": True, "name": "", "log": ""}) + "\n")
    page.wait("document.querySelector('#counts .chip.st-test_passed')")
    chip = "document.querySelector('#counts .chip.st-test_passed')"
    assert page.eval(f"{chip}.textContent") == "1 passed"
    page.eval(f"{chip}.click()")
    assert page.eval(f"[{chip}.classList.contains('on'), getComputedStyle({chip}, '::after').content]") == [True, '" ×"']
    assert page.eval(PATHS % "#tree") == ["ROOT", "ROOT/LEAF-001"] and page.eval(PATHS % "#doc") == ["ROOT", "ROOT/LEAF-001"]  # the chosen status only, with its ancestor, the folded outline unfolded to it
    page.eval("move('LEAF-001', 'ROOT', 'ROOT', null)")
    assert page.eval(TOASTS) == ["toast info:clear the status filter to move items"]
    page.eval(f"{chip}.click()")
    assert page.eval(PATHS % "#tree") == ["ROOT"] and page.eval(PATHS % "#doc") == ["ROOT", "ROOT/LEAF-001", "ROOT/LEAF-002"]


@pytest.mark.syngate("ASSASSIN-UI-LIVE")
def test_the_tree_is_re_read_after_a_change_on_disk_with_the_selection_editor_chat_and_draft_surviving(page, server, syngate_tree):
    _, app = server
    syngate_dir, make_item = syngate_tree
    enter_reply(page, "ROOT")
    edit_leaf(page, "It shall leaf, typed.")
    make_item(syngate_dir, "ROOT", "Root renamed\n", parents=())
    make_item(syngate_dir, "LEAF-002", "Second\n\nIt shall be second.\n", parents=("ROOT",), tests=None)
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-002\"]') && document.getElementById('project-title').textContent === 'Root renamed'")  # picked up by the poll, not by a reload
    kept = "[state.selected, state.editing, document.querySelector('#doc .block.editing textarea').value, document.activeElement === document.querySelector('#doc .block.editing textarea')," \
           " document.querySelector('#doc .block[data-uid=\"ROOT\"]').classList.contains('chatting')]"
    assert page.eval(kept) == ["LEAF-001", "ROOT/LEAF-001", "It shall leaf, typed.", True, True]
    with open(app.run_coverage, "a") as coverage:
        coverage.write(json.dumps({"tags": ["LEAF-002"], "passed": False, "name": "", "log": ""}) + "\n")
    page.wait("document.querySelector('#tree [data-uid=\"LEAF-002\"] .status.red')")  # a coverage file too
    assert page.eval(kept) == ["LEAF-001", "ROOT/LEAF-001", "It shall leaf, typed.", True, True]


@pytest.mark.syngate("ASSASSIN-UI-CONFLICT")
def test_a_save_refused_for_a_disk_change_raises_the_conflict_bar_and_the_save_marks_read_the_state(page, server, syngate_tree):
    syngate_dir, make_item = syngate_tree
    marks = "[document.getElementById('save-state').className, document.getElementById('save-state').textContent, document.querySelector('#doc .block.editing .save-mark')?.textContent ?? null]"
    bar = "[...document.querySelectorAll('#conflicts .conflict')].map((el) => [el.textContent.split('keep')[0], [...el.querySelectorAll('button')].map((b) => b.textContent)])"
    edit_leaf(page, "It shall leaf, mine.")
    assert page.eval(marks) == ["unsaved", "● unsaved", "● unsaved"]
    make_item(syngate_dir, "LEAF-001", "It shall leaf, theirs.\n", parents=("ROOT",), tests=None)
    page.eval("flushAll()")
    assert page.eval(bar) == [["⚠ LEAF-001 description changed on disk while you were editing it", ["keep mine", "take theirs"]]]
    atop = "(() => { const bar = document.getElementById('conflicts'); return [bar.previousElementSibling.classList.contains('tabstrip'), bar.nextElementSibling.id]; })()"
    assert page.eval(atop) == [True, "doc-pane"]  # atop the document, under the main tab strip
    assert page.eval(marks) == ["unsaved", "⚠ conflict", "⚠ conflict"]
    page.eval("document.querySelector('#conflicts [data-take]').click()")
    page.wait("drafts.size === 0 && document.querySelector('#doc .block.editing textarea').value === 'It shall leaf, theirs.'")  # theirs: the draft dropped, the disk value shown
    assert page.eval(bar) == []
    edit_leaf(page, "It shall leaf, mine again.")
    make_item(syngate_dir, "LEAF-001", "It shall leaf, theirs again.\n", parents=("ROOT",), tests=None)
    page.eval("flushAll()")
    assert page.eval(f"{bar}.length") == 1
    page.eval("document.querySelector('#conflicts [data-keep]').click()")
    page.wait("drafts.size === 0 && document.getElementById('save-state').textContent.startsWith('✓ saved ')")
    assert tree_item(server, "LEAF-001")["description_raw"] == "It shall leaf, mine again.\n"  # mine: stored over the disk value
    page.eval("window.served = syngate.command; syngate.command = (op, args) => op === 'edit'"
              " ? Promise.reject(Object.assign(new Error('boom'), { status: 500, body: { error: 'boom' } })) : window.served(op, args)")
    edit_leaf(page, "It shall leaf, blocked.")
    page.eval("flushAll()")
    assert page.eval(marks) == ["failed", "✗ not saved — click to retry", "✗ not saved — click to retry"] and page.eval(TOASTS) == ["toast :not saved: boom"]
    assert page.eval("document.querySelector('#doc .block.editing .save-mark').classList.contains('failed')")
    page.eval("syngate.command = window.served")
    page.eval("document.querySelector('#doc .block.editing .save-mark').click()")
    page.wait("drafts.size === 0")
    assert tree_item(server, "LEAF-001")["description_raw"] == "It shall leaf, blocked.\n"  # the click retries


@pytest.mark.syngate("AI_CHAT-CONTROLS")
def test_every_message_carries_its_fold_marks_on_the_handle_line_and_its_extraction_marks_at_the_right_edge_shown_under_the_pointer_and_the_statement_none(server, chrome):
    page = open_chat(server, chrome, echo=CallsConnector("Reply line one\n\nReply line two, a paragraph of its own."))
    send(page, "LEAF-001", "Question")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai')")
    place = f"[...{LEAF_BLOCK}.querySelectorAll('.chat-msg')].map((msg) => {{ const block = {LEAF_BLOCK}.getBoundingClientRect(), line = parseFloat(getComputedStyle(msg).lineHeight), part = msg.querySelector('.msg-part').getBoundingClientRect()," \
            " mid = (el) => {{ const r = el.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }}, [fold, child, sibling] = [...msg.querySelectorAll('.msg-tools button')].map(mid);" \
            " return [msg.classList[1], [...msg.querySelectorAll('.msg-tools button')].map((b) => b.className), Math.abs(fold[0] - block.left) < 2, Math.abs(child[0] - block.right) < 2, Math.abs(sibling[0] - block.right) < 2," \
            " Math.abs(fold[1] - (part.top + line / 2)) < 3, Math.abs(child[1] - fold[1]) < 1, sibling[1] >= Math.max(part.bottom - line / 2 - 3, child[1] + 20), [...msg.querySelectorAll('.msg-tools')].map((el) => [getComputedStyle(el).opacity, getComputedStyle(el).pointerEvents].join())]; })"
    marks = ["msg-fold", "msg-child", "msg-sibling"]
    handle = f"(() => {{ const at = {LEAF_BLOCK}.querySelector('.block-handle').getBoundingClientRect(), fold = {LEAF_BLOCK}.querySelector('.msg-fold').getBoundingClientRect(); return Math.abs(fold.left + fold.width / 2 - at.left) < 2; }})()"
    assert page.eval(handle) is True  # the fold marks centred on the handle's line
    assert page.eval(place) == [["user", marks, True, True, True, True, True, True, ["0,none", "0,none"]], ["ai", marks, True, True, True, True, True, True, ["0,none", "0,none"]]]  # fold on the handle line, child and sibling at the right edge, level with the first and the last line, hidden without the pointer
    x, y = page.eval(f"(() => {{ const r = {LEAF_BLOCK}.querySelector('.chat-msg.ai').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }})()")
    page.mouse("mouseMoved", x, y, buttons=0)
    page.wait(f"[...{LEAF_BLOCK}.querySelector('.chat-msg.ai').querySelectorAll('.msg-tools')].every((el) => getComputedStyle(el).opacity === '1')")
    assert page.eval(place)[0][-1] == ["0,none", "0,none"]  # the pointer reveals the marks of its row alone
    assert page.eval(f"{LEAF_BLOCK}.querySelectorAll('.block-body .msg-tools, .block-body .tools').length") == 0  # the statement, shown once as the content, carries none
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-fold').click()")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai.dropped')")
    assert page.eval(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai').getBoundingClientRect().height <= 2 * parseFloat(getComputedStyle({LEAF_BLOCK}.querySelector('.chat-msg.ai')).lineHeight)")  # the mark acts on the whole message: both paragraphs fold away


@pytest.mark.syngate("AI_CHAT-TURN-BLOCKS")
def test_a_turns_steps_are_blocks_of_the_log_in_order_each_call_its_own_line_unfolding_to_its_input_and_result(server, chrome):
    _, app = server
    batch = [{"tool": "query", "uid": "LEAF-001"}, {"tool": "context", "uid": "@"}]
    narrated = NarratingConnector({"kind": "calls", "text": "Let me look first.", "calls": batch})
    narrated.more.set()
    narrated.release.set()
    page = open_chat(server, chrome, echo=narrated)
    send(page, "LEAF-001", "Hi")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai:not(.interim)')")
    blocks = f"[...{LEAF}.querySelector('.chat-log').children].map((el) => [el.className, (el.querySelector('.call-text') || el.querySelector('.step-line, .msg-part') || el).textContent.trim().slice(0, 24)])"
    round = [["chat-step", "reasoningThinking about "], ["chat-step", "Readdocs/GUIDE.md · 0.1 "], ["chat-step", "agent @ROOTCheck the roo"],
             ["chat-step", "changeddocs/GUIDE.md"]]
    sent_lines = next(step for step in app.chats["LEAF-001"].log[-1]["steps"] if step["kind"] == "calls")["lines"]
    assert sent_lines[1].startswith("- context of LEAF-001:\n")
    sent_context = sent_lines[1].partition("\n")[2].strip()[:24]
    assert page.eval(blocks) == [
        ["chat-msg user", "Hi"], *round,
        ["chat-msg ai interim", "Let me look first."],  # said beside the calls: an AI message of its own, before what the calls brought
        ["chat-step call-request", "queryLEAF-001"], ["chat-step call-response", "LEAF-001: {\"uid\": \"LEAF-"],  # every call of the batch: its request, its response
        ["chat-step call-request", "context@"], ["chat-step call-response", sent_context], *round,  # less the heading naming the call again
        ["chat-msg ai", "late reply to Results of"],  # the reply is the last block, no step folded under it
        ["turn-activity", "2 tool calls · 2 subagen"]]
    assert page.eval(f"{LEAF}.querySelectorAll('.turn-activity .turn-steps, .turn-activity button').length") == 0
    steps = app.chats["LEAF-001"].log[-1]["steps"]
    assert [step["inputs"] for step in steps if step["kind"] == "calls"] == [batch]  # every line of a batch knows its call
    request = f"{LEAF}.querySelector('.call-request .step-line')"
    page.eval(f"{request}.click()")
    page.wait(f"{request}.parentElement.querySelector('.step-detail')")
    assert page.eval(f"[...{request}.parentElement.querySelectorAll('.step-detail > *')].map((el) => el.textContent)") == ["call", json.dumps(batch[0], indent=2)]
    line = next(step for step in steps if step["kind"] == "calls")["lines"][0][2:]  # a one-line result: less its bullet alone
    handle, sent = f"{LEAF}.querySelector('.call-response .step-line')", f"{LEAF}.querySelector('.call-response .call-text')"
    look = f"[{sent}.textContent, getComputedStyle({sent}).webkitLineClamp, {handle}.textContent, {handle}.getAttribute('aria-label'), {LEAF}.querySelectorAll('.call-response .step-detail, .call-response .step-label, .call-response .step-kind').length]"
    assert page.eval(look) == [line, "2", "", "unfold the response", 0]  # the text the AI is sent, verbatim under no label, two lines of it
    page.eval(f"{handle}.click()")
    page.wait(f"{handle}.getAttribute('aria-expanded') === 'true'")
    assert page.eval(look) == [line, "none", "", "fold the response", 0]  # unclamped in place, shown once


class QueueConnector(EchoConnector):
    """Answers each dispatch from `script` in turn -- `(reply, gate)`, held until the gate is set when there is one -- recording what it
    heard in which session; interrupted, the held dispatch fails as a killed process does."""

    def __init__(self, *script):
        super().__init__()
        self.script, self.heard, self.held, self.interrupted = list(script), [], None, False
        self.entered = {gate: threading.Event() for _, gate in script if gate is not None}

    def dispatch(self, context, text, model=None, effort=None, modes=(), session=None, on_step=None, stopped=None):
        self.heard.append((text, session))
        reply, self.held = self.script.pop(0)
        if self.held is not None:
            self.entered[self.held].set()
            self.held.wait(10)
            if self.interrupted:
                self.interrupted = False
                raise synthetic.connection_error("claude exited with -9")
        return reply, f"session-{len(self.heard)}"

    def interrupt(self, ident):
        self.interrupted = True
        self.held.set()


def queue(page, text, now=False):
    page.eval(f"{LEAF}.querySelector('.chat-input').value = '{text}'")
    page.eval(f"{LEAF}.querySelector('.chat-input').dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', ctrlKey: true, shiftKey: {str(now).lower()}, bubbles: true }}))")


FRAMES = "new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => setTimeout(done, 0))))"
# The active block of LEAF-001 measured with its margins in the content panel's own scroll coordinates: the panel's scroll, the top of the
# block's margin box from the panel's top edge, its bottom -- the foot -- from the panel's bottom edge, the strip's distance from that edge,
# the panel's visible height, the log's height, overflow and scroll, and whether the panel is the block's offset parent.
HEIGHT = "(() => { const pane = document.getElementById('doc-pane'), block = %s, css = getComputedStyle(block), strip = block.querySelector('.block-foot')," \
         " log = block.querySelector('.chat-scroll'), view = pane.scrollTop + pane.clientHeight;" \
         " return { scroll: pane.scrollTop, top: block.offsetTop - parseFloat(css.marginTop) - pane.scrollTop," \
         " foot: block.offsetTop + block.offsetHeight + parseFloat(css.marginBottom) - view, strip: pane.getBoundingClientRect().top + pane.clientTop + pane.clientHeight - strip.getBoundingClientRect().bottom," \
         " view: pane.clientHeight, log: log.clientHeight, over: log.scrollHeight - log.clientHeight, at: log.scrollTop, parent: block.offsetParent === pane }; })()" % LEAF_BLOCK


@pytest.mark.syngate("AI_CHAT-HEIGHT")
def test_an_active_block_grows_down_then_up_within_the_panel_its_log_scrolling_while_the_panel_scrolls_freely(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n" + "\n\n".join(f"Line {i} of a long root statement." for i in range(45)) + "\n", parents=())
    replies = [({"kind": "text", "text": f"Reply {i}.\n\nIt carries a second paragraph."}, None) for i in range(40)]
    page = open_chat(server, chrome, echo=QueueConnector(*replies))
    page.wait(f"{LEAF_BLOCK}.classList.contains('chatting')")
    sent = [0]

    def turn():
        sent[0] += 1
        send(page, "LEAF-001", f"Question {sent[0]}?")
        page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === {sent[0]} && !{LEAF_BLOCK}.classList.contains('busy') && !{LEAF_BLOCK}.querySelector('.chat-msg.sending')")
        page.eval(FRAMES)
        return page.eval(HEIGHT)

    def scroll(by):
        page.eval(f"document.getElementById('doc-pane').scrollTop += {by}")
        page.eval(FRAMES)
        return page.eval(HEIGHT)

    view = page.eval(HEIGHT)["view"]
    assert page.eval(HEIGHT)["parent"]  # measured in the panel's own scroll coordinates
    below = scroll(page.eval(HEIGHT)["foot"] - 40)
    assert below["foot"] > 30  # the foot below the panel's bottom edge
    grown = turn()
    assert grown["scroll"] == below["scroll"] and abs(grown["top"] - below["top"]) < 1 and grown["foot"] > below["foot"]  # grew out of view, the panel left alone

    start = scroll(grown["top"] - 300)
    assert abs(start["top"] - 300) < 1 and start["foot"] < -100  # in view, room below it
    steps = [start]
    while not (abs(steps[-1]["top"]) <= 2 and steps[-1]["over"] > 0) and len(steps) < 30:
        steps.append(turn())
    final = steps[-1]

    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-scroll').scrollTop = 0")
    page.eval(FRAMES)
    held = turn()
    assert held["at"] == 0 and held["scroll"] == final["scroll"] and abs(held["top"]) <= 2  # grows no more; the log stays where it was scrolled
    page.eval(f"{LEAF_BLOCK}.querySelector('.chat-scroll').scrollTop = 1e6")
    page.eval(FRAMES)
    followed = turn()
    assert followed["over"] > held["over"] and abs(followed["at"] - followed["over"]) <= 2  # scrolled to its end, it follows the end

    out = scroll(500)
    assert out["scroll"] == followed["scroll"] + 500 and abs(out["top"] - followed["top"] + 500) < 1  # the panel scrolls freely, carrying the block out of view
    scroll(-500)

    make_item(syngate_dir, "LEAF-001", "Long leaf\n\n" + "\n\n".join(f"Paragraph {i} of a statement taller than the panel." for i in range(60)) + "\n", parents=("ROOT",), tests=None)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text').textContent.startsWith('Long leaf')")
    page.eval(FRAMES)
    tall = page.eval(HEIGHT)
    rem = page.eval("parseFloat(getComputedStyle(document.documentElement).fontSize)")
    assert tall["log"] >= 3 * 0.9 * 1.55 * rem and tall["over"] > 0 and tall["foot"] - tall["top"] > 0  # the log keeps a few lines, the block exceeding the visible height

    page.eval("openChatTab(state.live.get('LEAF-001'))")
    tab = "document.querySelector('.chat-pane:not([hidden])')"
    log = f"{tab}.querySelector('.block-chat > .chat-scroll')"
    page.wait(f"{tab} && {tab}.querySelectorAll('.chat-log .chat-msg.ai').length === {sent[0]}")
    page.eval(f"{tab}.scrollTop = {tab}.scrollHeight")
    page.eval(FRAMES)
    assert page.eval(f"[getComputedStyle({log}).maxHeight !== 'none', getComputedStyle({log}).overflowY, {log}.scrollHeight > {log}.clientHeight, {tab}.scrollHeight - {tab}.clientHeight <= 1]") == [True, "auto", True, True]  # a chat tab is bounded as a block is: its log scrolls, the tab does not
    margin = page.eval(f"(() => {{ const pane = {tab}; return pane.getBoundingClientRect().top + pane.clientTop + pane.clientHeight - pane.querySelector('.block-foot').getBoundingClientRect().bottom; }})()")
    assert margin > 4  # scrolled to its end, a chat tab leaves a margin under its controls
    page.eval("selectMainTab(null)")
    page.eval(FRAMES)
    assert page.eval(HEIGHT)["log"] == tall["log"] and view > 0 and page.errors == []

    edge = 0  # where the bounded block's margin box ends: at the panel's bottom edge
    down = [step for step in steps[1:] if step["scroll"] == start["scroll"]]
    pinned = [step for step in steps[1:] if step["scroll"] > start["scroll"]]
    assert down and all(abs(step["top"] - 300) < 1 and step["foot"] <= edge + 1 for step in down)  # while it fits, it grows down as any block does
    assert pinned and all(abs(step["foot"] - edge) <= 2 and step["top"] >= -2 for step in pinned)  # then its foot stays the margin above the bottom edge
    assert any(step["top"] > 2 for step in pinned)  # and it grows upwards
    assert abs(final["top"]) <= 2 and abs(final["foot"] - edge) <= 2 and final["over"] > 0 and abs(final["at"] - final["over"]) <= 2  # the visible height above the margin filled, the log at its end
    assert abs(held["foot"] - edge) <= 2 and abs(followed["foot"] - edge) <= 2  # its controls never touch the bottom edge
    assert all(abs(step["strip"] - margin) <= 2 for step in pinned + [held, followed]), (margin, [step["strip"] for step in pinned + [held, followed]])  # its controls stand as far from the edge as a chat tab's


# The bottom margin of an active block, in pixels: the page's --chat-gap.
CHAT_GAP = "(() => { const root = getComputedStyle(document.documentElement); return parseFloat(root.getPropertyValue('--chat-gap')) * parseFloat(root.fontSize); })()"
# A point of LEAF-001's active block in viewport coordinates, on the first element of its `kind` standing in view -- within the panel and the
# log's box: free -- the empty end of a line, the gap between two lines, the row beside a message, the empty part of the activity line -- or
# taken -- a character of a reply, the setup pill, the reply line.
FIT_POINT = ("((kind) => { const block = " + LEAF_BLOCK + ", pane = document.getElementById('doc-pane').getBoundingClientRect();"
             " const seen = (el) => { const r = el.getBoundingClientRect(), box = el.closest('.chat-scroll')?.getBoundingClientRect() ?? pane;"
             "  return r.height > 0 && r.top >= Math.max(pane.top + 2, box.top - 1) && r.bottom <= Math.min(pane.bottom - 2, box.bottom + 1); };"
             " const pick = (sel) => { const found = [...block.querySelectorAll(sel)]; return found.find(seen) ?? (() => { throw new Error(`${kind}: no ${sel} in view of ${found.length}`); })(); }, mid = (r) => [(r.left + r.right) / 2, (r.top + r.bottom) / 2];"
             " const glyph = (el) => { const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT), range = document.createRange(); let n = walk.nextNode();"
             "  while (n && !n.data.trim()) n = walk.nextNode(); const at = n.data.search(/\\S/); range.setStart(n, at); range.setEnd(n, at + 1); return mid(range.getBoundingClientRect()); };"
             " const end = (el) => { const range = document.createRange(); range.selectNodeContents(el); const text = [...range.getClientRects()].at(-1), box = el.getBoundingClientRect();"
             "  return box.right - text.right > 8 ? [(text.right + box.right) / 2, (text.top + text.bottom) / 2] : null; };"
             " switch (kind) {"
             "  case 'line end': return end(pick('.chat-msg.ai .msg-part > p:first-of-type'));"
             "  case 'step end': return end(pick('.chat-step.call-request .step-line'));"
             "  case 'between lines': { const p = pick('.chat-msg.ai .msg-part > p:first-of-type'), a = p.getBoundingClientRect(), b = p.nextElementSibling.getBoundingClientRect();"
             "   return b.top - a.bottom > 2 ? [a.left + 4, (a.bottom + b.top) / 2] : null; }"
             "  case 'row end': { const body = pick('.chat-msg.user > .msg-body'), a = body.getBoundingClientRect(), row = body.parentElement.getBoundingClientRect();"
             "   return row.right - a.right > 8 ? [(a.right + row.right) / 2, (a.top + a.bottom) / 2] : null; }"
             "  case 'activity': { const act = pick('.turn-activity'), r = act.getBoundingClientRect(), head = act.querySelector('.turn-head').getBoundingClientRect();"
             "   return head.left - r.left > 16 ? [r.left + 8, (head.top + head.bottom) / 2] : null; }"
             "  case 'ai glyph': return glyph(pick('.chat-msg.ai .msg-part > p'));"
             "  case 'setup': return mid(block.querySelector('.block-foot .chat-setup').getBoundingClientRect());"
             "  case 'reply line': return mid(block.querySelector('.chat-input').getBoundingClientRect());"
             " } })")


@pytest.mark.syngate("AI_CHAT-FIT")
def test_a_double_click_on_a_free_part_of_an_active_blocks_chat_scrolls_the_block_just_into_the_visible_height(server, chrome, syngate_tree):
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root branch\n\n" + "\n\n".join(f"Line {i} of a long root statement." for i in range(45)) + "\n", parents=())
    page = open_chat(server, chrome, echo=QueueConnector(({"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}, None),
                                                       ({"kind": "text", "text": "Reply.\n\nIt carries a second, longer paragraph."}, None)))
    page.wait(f"{LEAF_BLOCK}.classList.contains('chatting')")
    send(page, "LEAF-001", "Question?")
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === 1 && !{LEAF_BLOCK}.classList.contains('busy') && !{LEAF_BLOCK}.querySelector('.chat-msg.sending')")
    page.eval(FRAMES)
    gap = page.eval(CHAT_GAP)
    margins = page.eval(f"['marginTop', 'marginBottom'].map((side) => parseFloat(getComputedStyle({LEAF_BLOCK})[side]))")
    assert gap > 0 and all(abs(margin - gap) < 0.5 for margin in margins)  # the room above and below the block: its own margins, alike

    def scroll(by):
        page.eval(f"document.getElementById('doc-pane').scrollTop += {by}")
        page.eval(FRAMES)
        return page.eval(HEIGHT)

    def place(key, at):  # the panel scrolled so that the block's top -- or foot -- stands `at` from the panel's edge
        return scroll(page.eval(HEIGHT)[key] - at)

    def dbl(kind):  # a real double click of the mouse at the point FIT_POINT finds
        x, y = page.eval(f"{FIT_POINT}('{kind}')")
        page.mouse("mouseMoved", x, y, buttons=0)
        page.mouse("mousePressed", x, y)
        page.mouse("mouseReleased", x, y)
        page.mouse("mousePressed", x, y, clicks=2)
        page.mouse("mouseReleased", x, y, clicks=2)
        page.eval(FRAMES)
        return page.eval(HEIGHT)

    free, taken = ["line end", "between lines", "row end", "step end", "activity"], ["ai glyph", "setup", "reply line"]
    step = f"{LEAF_BLOCK}.querySelector('.chat-step.call-request .step-line').getAttribute('aria-expanded')"

    shown = place("top", 20)
    assert abs(shown["top"] - 20) < 1 and shown["foot"] < -10  # in full view
    for kind in free:  # a block already in full view does not move, and the double click selects nothing
        assert dbl(kind)["scroll"] == shown["scroll"] and page.eval("getSelection().isCollapsed"), kind
    assert page.eval(step) == "false"  # the two clicks on a step line's empty end fold it open and back

    below = place("foot", 100)
    assert abs(below["foot"] - 100) < 1
    fit = dbl("step end")  # the empty end of a line
    assert abs(fit["foot"]) <= 1 and abs(fit["scroll"] - (below["scroll"] + 100)) <= 1 and fit["top"] > 0  # just enough: the margin box ending at the edge
    assert page.eval("getSelection().isCollapsed") and page.eval(step) == "false"

    above = place("top", -100)
    for kind in taken:  # not on a control, the reply line or a character of text
        assert dbl(kind)["scroll"] == above["scroll"], kind
        assert kind != "ai glyph" or page.eval("getSelection().toString()") == "Reply"  # the double click on a word selects it
        page.eval("getSelection().removeAllRanges(); hideMenus(); document.activeElement.blur()")
    fit = dbl("between lines")
    assert abs(fit["top"]) <= 1 and abs(fit["scroll"] - (above["scroll"] - 100)) <= 1 and fit["foot"] < 0  # its top brought to the top edge

    make_item(syngate_dir, "LEAF-001", "Long leaf\n\n" + "\n\n".join(f"Paragraph {i} of a statement taller than the panel." for i in range(60)) + "\n", parents=("ROOT",), tests=None)
    page.wait(f"{LEAF_BLOCK}.querySelector('.block-text').textContent.startsWith('Long leaf')")
    page.eval(FRAMES)
    tall = place("foot", 40)
    assert tall["foot"] - tall["top"] > tall["view"]  # taller than the visible height
    assert abs(dbl("activity")["foot"]) <= 1  # its margin box brought up to the edge
    place("foot", -200)
    assert abs(dbl("activity")["foot"]) <= 1  # and down to it
    assert page.errors == []


@pytest.mark.syngate("AI_CHAT-QUEUE")
def test_a_message_sent_while_a_turn_runs_is_queued_reaches_the_ai_at_its_next_step_or_next_turn_and_can_be_withdrawn(server, chrome):
    _, app = server
    first, second = threading.Event(), threading.Event()
    connector = QueueConnector(({"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}, first), ({"kind": "text", "text": "Took it."}, second),
                               ({"kind": "text", "text": "And that."}, None))
    page = open_chat(server, chrome, echo=connector)
    send(page, "LEAF-001", "First")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    queue(page, "Mid")
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.queued')")
    queued = f"[...{LEAF}.querySelectorAll('.chat-msg.user.queued')].map((el) => el.querySelector('.msg-body').textContent.trim())"
    marks = f"(() => {{ const el = {LEAF}.querySelector('.chat-msg.user.queued'); return [Boolean(el.querySelector('.spinner')), Boolean(el.querySelector('.msg-from'))]; }})()"
    assert page.eval(marks) == [True, False]  # a spinner at its left, no hint above it
    assert page.eval(queued) == ["Mid"] and page.eval(f"{LEAF}.querySelector('.chat-input').value") == ""
    assert page.eval(TOASTS) == []  # not refused
    first.set()
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.delivered')")  # the next round took it, in its place among the turn's blocks
    deadline = time.monotonic() + 10  # the step is recorded ahead of the round's dispatch
    while len(connector.heard) < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert connector.heard[1][0].startswith(synthetic.RESULTS_PREAMBLE) and connector.heard[1][0].endswith(assassin_ui.QUEUED_NOTE.format(text="Mid"))
    order = f"[...{LEAF}.querySelector('.chat-log').children].map((el) => el.className)"
    assert page.eval(order) == ["chat-msg user", "chat-step call-request", "chat-step call-response", "chat-msg user delivered", "turn-activity"] and page.eval(queued) == []
    queue(page, "Oops")
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.queued .msg-drop')")
    page.eval(f"{LEAF}.querySelector('.chat-msg.user.queued .msg-drop').click()")  # withdrawn: back into the reply line
    page.wait(f"!{LEAF}.querySelector('.chat-msg.user.queued') && {LEAF}.querySelector('.chat-input').value === 'Oops'")
    assert app.chats["LEAF-001"].queue == []
    send(page, "LEAF-001", "Later")  # the green send pill of a running turn queues too
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.queued')")
    gap, resend = [], app._resend
    def watched(chat, waiting):  # between the turn's end and the next turn's start the message is still queued, shown somewhere
        with app._chat_lock:
            gap.append((chat.snapshot().get("queue"), chat.running))
        resend(chat, waiting)
    app._resend = watched
    second.set()  # the turn ends on text: what is still queued goes at once as the next turn, in the same session
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai:not(.interim)').length === 2 && !{LEAF}.querySelector('.block-ai .chat-stop')")
    log = app.chats["LEAF-001"].log
    assert [(m["role"], m["text"]) for m in log] == [("user", "First"), ("ai", "Took it."), ("user", "Later"), ("ai", "And that.")]
    assert [step["text"] for step in log[1]["steps"] if step["kind"] == "user"] == ["Mid"]
    assert connector.heard[2] == ("Later", "session-2") and app.chats["LEAF-001"].kept()[1] == {"role": "user", "text": "Mid"}
    assert gap == [([{"text": "Later"}], False)] and app.chats["LEAF-001"].queue == []


@pytest.mark.syngate("AI_CHAT-SEND-NO-WAIT")
def test_a_sent_message_shows_at_once_and_the_reply_line_takes_the_next_one_before_the_server_answered(server, chrome):
    _, app = server
    page = open_chat(server, chrome)
    # the sends are held in the page, unsent and unanswered, until the test lets them go in their order
    page.eval("(() => { const command = synthetic.command; window.held = []; window.letGo = () => window.held.splice(0).reduce((done, go) => done.then(go), Promise.resolve());"
              " synthetic.command = (op, args) => (op !== 'send' ? command(op, args) : new Promise((resolve, reject) => window.held.push(() => command(op, args).then(resolve, reject)))); })()")
    line, sending = f"{LEAF}.querySelector('.chat-input').value", f"[...{LEAF}.querySelectorAll('.chat-msg.user.sending')].map((el) => el.textContent)"
    send(page, "LEAF-001", "First")
    assert page.eval(line) == "" and page.eval(sending) == ["First"]  # the line empties and the message shows the moment it is sent
    send(page, "LEAF-001", "Second")  # the line takes the next message while the first is still unanswered
    assert page.eval(line) == "" and page.eval(sending) == ["First", "Second"] and page.eval("window.held.length") == 2
    assert "LEAF-001" not in app.live or not app.live["LEAF-001"].log  # the server has heard nothing yet
    page.eval("window.letGo()")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai:not(.interim)').length === 2 && !{LEAF}.querySelector('.chat-msg.user.sending') && !liveOf('LEAF-001').turn")
    assert [(m["role"], m["text"]) for m in app.live["LEAF-001"].log if m["role"] == "user"] == [("user", "First"), ("user", "Second")]
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-msg.user')].map((el) => el.textContent)") == ["First", "Second"]
    page.eval("synthetic.command = ((command) => (op, args) => (op !== 'send' ? command(op, args) : Promise.reject(Object.assign(new Error('the send was refused'), { status: 503 }))))(synthetic.command)")
    send(page, "LEAF-001", "Third")
    page.wait(f"{line} === 'Third' && !{LEAF}.querySelector('.chat-msg.user.sending')")  # a refused send puts the message back, told why
    assert any("the send was refused" in toast for toast in page.eval(TOASTS))


@pytest.mark.syngate("AI_CHAT-SEND-NOW")
def test_the_send_pill_of_a_queued_message_stops_the_running_turn_and_sends_the_queue_in_the_same_session_while_stop_withdraws_it(server, chrome):
    _, app = server
    slow, again = threading.Event(), threading.Event()
    connector = QueueConnector(({"kind": "text", "text": "Hello."}, None), ({"kind": "text", "text": "never"}, slow),
                               ({"kind": "text", "text": "Now then."}, None), ({"kind": "text", "text": "never"}, again))
    page = open_chat(server, chrome, echo=connector)
    send(page, "LEAF-001", "Hi")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai')")
    send(page, "LEAF-001", "Slow")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    # The stop control appears before routing has dispatched: interrupt the scripted reply, not its setup.
    assert connector.entered[slow].wait(10), connector.heard
    queue(page, "Now")
    pill = f"{LEAF}.querySelector('.chat-msg.user.queued .queue-send')"
    page.wait(pill)
    look = f"[{pill}.tagName, {pill}.textContent.trim(), getComputedStyle({pill}).color, getComputedStyle({pill}.querySelector('.go')).color, getComputedStyle({pill}).borderTopLeftRadius]"
    assert page.eval(look) == ["BUTTON", "➤ send", css_color(page, "--red"), css_color(page, "--green"), "999px"]  # red stops, the green triangle sends
    right = f"(() => {{ const p = {pill}.getBoundingClientRect(), m = {pill}.closest('.chat-msg').getBoundingClientRect(), t = {pill}.closest('.chat-msg').querySelector('.msg-body').getBoundingClientRect(); return [m.right - p.right < 2, p.left >= t.right, Math.abs(p.top - t.top) < 12]; }})()"
    assert page.eval(right) == [True, True, True]  # inlined at the right of the message, level with its first line
    page.eval(f"{pill}.click()")  # stop, send, carry on
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.ai').length === 2 && !{LEAF}.querySelector('.block-ai .chat-stop')")
    assert [m["role"] for m in app.chats["LEAF-001"].log] == ["user", "ai", "user", "stopped", "user", "ai"]
    assert connector.heard[2] == ("Now", "session-1")  # the session the stopped turn ran in
    send(page, "LEAF-001", "Slower")
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    assert connector.entered[again].wait(10), connector.heard
    queue(page, "Keep me")
    page.wait(f"{LEAF}.querySelector('.chat-msg.user.queued')")
    queue(page, "Me too")
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.user.queued').length === 2")
    page.eval(f"{LEAF}.querySelector('.block-ai .chat-stop').click()")  # a plain stop sends nothing more: the queue is back in the line
    page.wait(f"{LEAF}.querySelectorAll('.chat-msg.stopped').length === 2 && !{LEAF}.querySelector('.block-ai .chat-stop')")
    page.wait(f"{LEAF}.querySelector('.chat-input').value === 'Keep me\\n\\nMe too'")
    assert page.eval(f"Boolean({LEAF}.querySelector('.chat-msg.user.queued'))") is False and len(connector.heard) == 4 and app.chats["LEAF-001"].queue == []


@pytest.mark.syngate("AI_CHAT-FOLD-LIST")
def test_a_details_section_of_a_reply_renders_collapsed_to_its_summary_expands_and_keeps_its_state_over_re_renders(server, chrome):
    _, app = server
    reply = ("All done.\n\n<details>\n<summary>3 tests passed</summary>\n\n- test_one\n- test_two\n- test_three\n</details>\n\n"
             "<details open><summary>2 items reworded</summary>\n\n- ITEM-1\n- ITEM-2\n</details>\n\nPlease review.")
    gate = threading.Event()
    gated = QueueConnector(({"kind": "text", "text": reply}, None), ({"kind": "text", "text": "Second."}, gate))
    page = open_chat(server, chrome, echo=gated)
    send(page, "LEAF-001", "Report")
    page.wait(f"{LEAF}.querySelector('.chat-msg.ai details.md-fold')")
    folds = f"[...{LEAF}.querySelectorAll('.chat-msg.ai details.md-fold')].map((d) => [d.open, d.querySelector('summary').textContent, d.querySelectorAll('li').length, d.querySelector('li').checkVisibility()])"
    assert page.eval(folds) == [[False, "3 tests passed", 3, False], [True, "2 items reworded", 2, True]]  # folded unless marked open
    assert page.eval(f"[...{LEAF}.querySelectorAll('.chat-msg.ai .msg-part > p')].map((p) => p.textContent)") == ["All done.", "Please review."]
    page.eval(f"{LEAF}.querySelector('.chat-msg.ai details.md-fold summary').click()")
    page.eval(f"{LEAF}.querySelectorAll('.chat-msg.ai details.md-fold')[1].querySelector('summary').click()")
    assert [fold[0] for fold in page.eval(folds)] == [True, False]
    send(page, "LEAF-001", "More")  # the log re-renders with the running turn: the reader's choice stays
    page.wait(f"{LEAF}.querySelector('.block-ai .chat-stop')")
    assert [fold[0] for fold in page.eval(folds)] == [True, False]
    # The stop control appears before routing has dispatched: interrupt the scripted reply, not its setup.
    assert gated.entered[gate].wait(10), gated.heard
    page.eval(f"{LEAF}.querySelector('.block-ai .chat-stop').click()")
    page.wait(f"!{LEAF}.querySelector('.block-ai .chat-stop')")


@pytest.mark.syngate("AI_CHAT-USER-MARKDOWN")
def test_a_user_message_renders_as_markdown_with_the_line_breaks_it_was_typed_with(server, chrome):
    page = open_chat(server, chrome, echo=QueueConnector(({"kind": "text", "text": "A **bold** reply\nwhose lines join."}, None)))
    send(page, "LEAF-001", "First line with **bold**\\nsecond line")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-part p')")
    look = f"(() => {{ const user = {LEAF_BLOCK}.querySelector('.chat-msg.user .msg-part p'), ai = {LEAF_BLOCK}.querySelector('.chat-msg.ai .msg-part p');" \
           " return [user.querySelector('strong')?.textContent, user.querySelectorAll('br').length, user.textContent, ai.querySelector('strong')?.textContent, ai.querySelectorAll('br').length]; })()"
    assert page.eval(look) == ["bold", 1, "First line with boldsecond line", "bold", 0]  # the user's break kept, the reply's lines joined


# A stand-in of the drawing library: an ES module drawing every source as an SVG whose <desc> tells how many drawings the frame made so far,
# the frame's origin, whether the page's document is in reach, whether the frame's URL carries a token, and the theme and labels it was set up with.
MERMAID_STUB = b"""let drawn = 0, config = {};
export default {
  initialize(given) { config = given; },
  async render(id, source) {
    if (source.includes("broken")) throw new Error("Parse error on line 1");
    drawn += 1;
    let reach;
    try { reach = typeof parent.document; } catch (err) { reach = "blocked"; }
    const facts = [drawn, self.origin, reach, location.href.includes("token"), config.theme, config.htmlLabels].join(" ");
    return { svg: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 40"><desc>${facts}</desc><text x="4" y="24">${source.replace(/[<&]/g, "")}</text></svg>` };
  },
};
"""
MERMAID = "```mermaid\ngraph TD\n  A --> B\n```"
BLOCK2 = "document.querySelector('#doc .block[data-uid=\"LEAF-002\"]')"
# The facts of every drawing shown under the element `%s`, read back from the SVG of its image.
FACTS = "[...%s.querySelectorAll('.md-mermaid img.md-diagram')].map((img) => decodeURIComponent(img.src.slice(img.src.indexOf(',') + 1)).split('<desc>')[1].split('</desc>')[0].split(' '))"


@pytest.fixture
def diagram_library(server):
    """The stand-in library served on a loopback port of its own, named by the `markdown` section of the server settings."""
    _, app = server

    class Library(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/javascript")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Content-Length", str(len(MERMAID_STUB)))
            self.end_headers()
            self.wfile.write(MERMAID_STUB)

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Library)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/mermaid.mjs"
    (app.root / assassin_ui.SETTINGS_FILE).write_text(json.dumps({"markdown": {"mermaid": url}}))
    yield url
    httpd.shutdown()
    thread.join()


@pytest.mark.syngate("ASSASSIN-UI-MARKDOWN-MERMAID", "draw")
def test_a_mermaid_block_shows_as_its_drawing_in_statements_files_and_both_roles_of_the_chat_drawn_once_per_source(server, chrome, syngate_tree, diagram_library):
    _, app = server
    syngate_dir, make_item = syngate_tree
    (app.root / "docs").mkdir()
    (app.root / "docs" / "FLOW.md").write_text(f"# Flow\n\n{MERMAID}\n")
    make_item(syngate_dir, "LEAF-002", f"Drawn leaf\n\nIt shall draw.\n\n{MERMAID}\n\n[flow](docs/FLOW.md)\n", parents=("ROOT",), tests=None)
    reply = "Here:\n\n```mermaid\ngraph LR\n  C --> D\n```"
    page = item_page(server, chrome, echo=QueueConnector(({"kind": "text", "text": reply}, None), ({"kind": "text", "text": "Again."}, None)))
    page.wait(f"{BLOCK2}.querySelector('.block-body .md-mermaid img.md-diagram')")
    shown = f"(() => {{ const box = {BLOCK2}.querySelector('.block-body .md-mermaid'); return [box.querySelector('pre').hidden, box.querySelector('img').naturalWidth > 0, box.querySelector('img').getBoundingClientRect().width <= box.getBoundingClientRect().width]; }})()"
    page.wait(f"{BLOCK2}.querySelector('.block-body .md-mermaid img').complete")
    assert page.eval(shown) == [True, True, True]  # the drawing in place of the source, within the width it stands in
    page.eval(f"{BLOCK2}.querySelector('.block-text a.filelink').click()")
    page.wait(f"{BLOCK2}.querySelector('.file-view .md-mermaid img.md-diagram')")
    enter_reply(page, "LEAF-001")
    send(page, "LEAF-001", "Mine:\\n\\n```mermaid\\ngraph LR\\n  E --> F\\n```")
    page.wait(f"{LEAF_BLOCK}.querySelector('.chat-msg.user .md-mermaid img.md-diagram') && {LEAF_BLOCK}.querySelector('.chat-msg.ai .md-mermaid img.md-diagram')")
    send(page, "LEAF-001", "Again?")  # the log re-renders: the drawings kept are shown, none is drawn again
    page.wait(f"{LEAF_BLOCK}.querySelectorAll('.chat-msg.ai').length === 2 && {LEAF_BLOCK}.querySelectorAll('.chat-msg .md-mermaid img.md-diagram').length === 2")
    statement, file, chat = page.eval(FACTS % f"{BLOCK2}.querySelector('.block-body')"), page.eval(FACTS % f"{BLOCK2}.querySelector('.file-view')"), page.eval(FACTS % LEAF_BLOCK)
    assert statement == file and len(chat) == 2  # one source, one drawing, in the statement and in the file
    assert sorted(facts[0] for facts in statement + chat) == ["1", "2", "3"]  # three sources, three drawings, however often shown
    assert {(facts[4], facts[5]) for facts in statement + chat} == {("default", "false")}  # the light scheme's theme, labels as SVG text


@pytest.mark.syngate("ASSASSIN-UI-MARKDOWN-MERMAID", "error")
def test_a_diagram_that_cannot_be_drawn_keeps_its_source_followed_by_the_reason(server, chrome, syngate_tree, diagram_library):
    _, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-002", "Broken leaf\n\n```mermaid\nbroken diagram\n```\n", parents=("ROOT",), tests=None)
    look = f"(() => {{ const box = {BLOCK2}.querySelector('.md-mermaid'); return [box.querySelector('.md-diagram-error').textContent, box.querySelector('pre').hidden, box.querySelector('pre').textContent, box.querySelectorAll('img').length]; }})()"
    page = item_page(server, chrome)
    page.wait(f"{BLOCK2}.querySelector('.md-mermaid .md-diagram-error')")
    assert page.eval(look) == ["diagram not drawn: Parse error on line 1", False, "broken diagram", 0]  # a syntax error
    (app.root / assassin_ui.SETTINGS_FILE).write_text(json.dumps({"markdown": {"mermaid": "http://127.0.0.1:9/mermaid.mjs"}}))
    page = item_page(server, chrome)
    page.wait(f"{BLOCK2}.querySelector('.md-mermaid .md-diagram-error')")
    reason, hidden, source, images = page.eval(look)
    assert reason.startswith("diagram not drawn: ") and len(reason) > len("diagram not drawn: ") and [hidden, source, images] == [False, "broken diagram", 0]  # the library out of reach


@pytest.mark.syngate("ASSASSIN-UI-MARKDOWN-SANDBOX")
def test_the_drawing_library_runs_in_a_sandboxed_frame_of_an_opaque_origin_served_without_the_token(server, chrome, syngate_tree, diagram_library):
    base, app = server
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-002", f"Drawn leaf\n\n{MERMAID}\n", parents=("ROOT",), tests=None)
    page = item_page(server, chrome)
    page.wait(f"{BLOCK2}.querySelector('.md-mermaid img.md-diagram')")
    frame = "(() => { const f = document.querySelector('iframe.md-diagram-frame'), at = new URL(f.src); return [f.getAttribute('sandbox'), at.pathname, at.search, f.contentDocument === null, Boolean(f.closest('#doc, #tree'))]; })()"
    assert page.eval(frame) == ["allow-scripts", "/markdown-frame", "", True, False]
    assert page.eval(FACTS % BLOCK2)[0][1:4] == ["null", "blocked", "false"]  # an opaque origin, the page's document out of reach, no token
    assert page.eval(f"{BLOCK2}.querySelector('.md-mermaid img.md-diagram').src.startsWith('data:image/svg+xml')") is True  # taken back as an image
    with urllib.request.urlopen(base + "/markdown-frame") as response:  # no token asked
        policy, body = response.headers["Content-Security-Policy"], response.read().decode()
    nonce = policy.split("script-src 'nonce-")[1].split("'")[0]
    assert "default-src 'none'" in policy and f'nonce="{nonce}"' in body and app.token not in body and app.token not in policy
    request = urllib.request.Request(base + "/", headers={"X-Assassin-Token": app.token})
    with urllib.request.urlopen(request) as response:
        assert "frame-src 'self'" in response.headers["Content-Security-Policy"]


@pytest.mark.syngate("ASSASSIN-UI-MARKDOWN-LIBRARY")
def test_the_diagram_frame_loads_the_pinned_library_unless_the_settings_name_another_copy(server):
    base, app = server
    settings = app.root / assassin_ui.SETTINGS_FILE

    def frame():
        with urllib.request.urlopen(base + "/markdown-frame") as response:
            policy, body = response.headers["Content-Security-Policy"], response.read().decode()
        return policy.split("script-src")[1].split(";")[0], body

    assert assassin_ui.MERMAID_URL == "https://cdn.jsdelivr.net/npm/mermaid@11.17.2/dist/mermaid.esm.min.mjs"
    scripts, body = frame()
    assert json.dumps(assassin_ui.MERMAID_URL) in body and " https://cdn.jsdelivr.net" in scripts
    settings.write_text(json.dumps({"markdown": {"mermaid": "http://127.0.0.1:8000/lib/mermaid.mjs"}}))
    scripts, body = frame()
    assert '"http://127.0.0.1:8000/lib/mermaid.mjs"' in body and " http://127.0.0.1:8000" in scripts and "jsdelivr" not in body + scripts
    for wrong in ("javascript:alert(1)", "file:///etc/passwd", 42, "https://user@x.example/m.mjs", "https://x.example/a'b.mjs"):
        settings.write_text(json.dumps({"markdown": {"mermaid": wrong}}))
        scripts, body = frame()
        assert json.dumps(assassin_ui.MERMAID_URL) in body and " https://cdn.jsdelivr.net" in scripts, wrong


def test_the_pinned_mermaid_library_draws_a_diagram(server, chrome, syngate_tree):
    try:
        urllib.request.urlopen(assassin_ui.MERMAID_URL, timeout=5).close()
    except OSError:
        pytest.skip("the Mermaid CDN is out of reach")
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "LEAF-002", f"Drawn leaf\n\n{MERMAID}\n", parents=("ROOT",), tests=None)
    page = item_page(server, chrome)
    page.wait(f"{BLOCK2}.querySelector('.md-mermaid img.md-diagram, .md-mermaid .md-diagram-error')", timeout=60)
    assert page.eval(f"{BLOCK2}.querySelector('.md-diagram-error')?.textContent ?? null") is None
    svg = page.eval(f"(() => {{ const src = {BLOCK2}.querySelector('img.md-diagram').src; return decodeURIComponent(src.slice(src.indexOf(',') + 1)); }})()")
    assert svg.startswith("<svg") and ">A<" in svg and ">B<" in svg  # the nodes drawn as SVG text
