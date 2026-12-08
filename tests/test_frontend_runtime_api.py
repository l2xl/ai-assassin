# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin backend API, the `frontend` and `runtime` components: the page shell, the status, the engine and page events, the reload
and stop commands, and a job's snapshot, its console and end as events and its cancel -- [ASSASSIN-FRONTEND-API-PAGE],
[ASSASSIN-FRONTEND-API-STATUS], [ASSASSIN-FRONTEND-API-SUBSCRIBE], [ASSASSIN-FRONTEND-API-RELOAD], [ASSASSIN-FRONTEND-API-STOP],
[ASSASSIN-RUNTIME-API-JOB], [ASSASSIN-RUNTIME-API-SUBSCRIBE], [ASSASSIN-RUNTIME-API-CANCEL]."""

import os
import re
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

import assassin_ui
import frontend_api
import runtime_api
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests
from wsclient import Socket

# A job that says `one`, waits for the file named by its first argument to appear, then says `two` and `three`.
GATED = [sys.executable, "-c", "import os, sys, time\nprint('one', flush=True)\nwhile not os.path.exists(sys.argv[1]): time.sleep(0.02)\nprint('two'); print('three')"]


def started(app, argv, tmp_path, *args):
    """The job of `argv` run in `tmp_path`, waited for until it has said its first line."""
    job = app.jobs.start([*argv, *args], cwd=tmp_path)
    deadline = time.monotonic() + 5
    while not job.lines and time.monotonic() < deadline:
        time.sleep(0.02)
    return job


def events_until(sock, kind, timeout=5):
    """The events heard up to and including the first of `kind`."""
    heard = []
    while not heard or heard[-1]["event"] != kind:
        heard.append(sock.next_event(timeout))
    return heard


@pytest.mark.syngate("ASSASSIN-FRONTEND-API-PAGE")
def test_the_page_shell_holds_no_project_data_and_runs_under_a_nonce_only_policy(server, tmp_path):
    base, app = server
    request = urllib.request.Request(base + "/", headers={"X-Assassin-Token": app.token})
    with urllib.request.urlopen(request) as response:
        body, policy = response.read().decode(), response.headers["Content-Security-Policy"]
    for data in (str(tmp_path), "LEAF-001", "It shall leaf.", "Root branch", app.token, app.boot):
        assert data not in body
    nonce = re.search(r"script-src 'nonce-([^']+)'", policy).group(1)
    assert "unsafe-inline" not in policy.split("style-src-attr")[0] and "unsafe-eval" not in policy and "script-src 'nonce-" in policy
    assert "'self'" not in policy.split("script-src")[1].split(";")[0] and f"'nonce-{nonce}'" in policy.split("style-src-elem")[1].split(";")[0]
    assert re.findall(r"<script\b[^>]*>", body) and all(f'nonce="{nonce}"' in tag for tag in re.findall(r"<script\b[^>]*>|<style\b[^>]*>", body))
    with pytest.raises(urllib.error.HTTPError) as refused:  # no token, no page
        urllib.request.urlopen(base + "/")
    assert refused.value.code == 401


@pytest.mark.syngate("ASSASSIN-FRONTEND-API-STATUS")
def test_the_frontend_status_tells_the_boot_id_the_page_version_and_the_engine_state(server):
    base, app = server
    status, snapshot = call(base, app, "/api/frontend/status")
    assert status == 200 and snapshot == {"boot": app.boot, "page": assassin_ui.page_sha(), "engine": app.engine_state(), "version": app.hub.version("frontend")}
    app.engine["error"] = "does not load"
    assert call(base, app, "/api/frontend/status")[1]["engine"]["error"] == "does not load"


@pytest.mark.syngate("ASSASSIN-FRONTEND-API-SUBSCRIBE")
def test_a_frontend_subscription_hears_the_engine_state_the_page_version_and_the_boot(server, tmp_path, monkeypatch):
    base, app = server
    first = Socket(server, "frontend")
    assert first.hello()["result"]["boot"] == app.boot
    assert first.command("subscribe", since=0)["ok"]  # the boot event is the frontend's first: a page holding no version hears it
    assert first.next_event(2) == {"event": "boot", "version": 1, "boot": app.boot}
    held = app.hub.version("frontend")
    sock = Socket(server, "frontend")
    sock.hello()
    assert sock.command("subscribe", since=held)["result"] == {"version": held}
    with pytest.raises(TimeoutError):
        sock.next_event(0.3)

    app.engine["error"] = "does not load"
    app.frontend.observe()
    assert sock.next_event(2) == {"event": "engine", "version": held + 1, "engine": app.engine_state()}
    app.frontend.observe()
    with pytest.raises(TimeoutError):
        sock.next_event(0.3)  # an engine state unchanged is no event

    page = tmp_path / "page.html"
    page.write_bytes(assassin_ui.PAGE_FILE.read_bytes() + b"<!-- another version -->")
    monkeypatch.setattr(assassin_ui, "PAGE_FILE", page)
    monkeypatch.setattr(frontend_api, "FRONTEND_POLL", 0.05)
    stop = threading.Event()
    threading.Thread(target=app.frontend.watch, args=(stop,), daemon=True).start()
    try:
        assert sock.next_event(5) == {"event": "page", "version": held + 2, "page": assassin_ui.page_sha()}
        app.engine["requested"] = True  # the watch carries an engine change too
        assert sock.next_event(5)["engine"]["requested"] is True
    finally:
        stop.set()


@pytest.mark.syngate("ASSASSIN-FRONTEND-API-RELOAD")
def test_the_reload_command_restarts_the_engine_in_place_answered_once_it_is_scheduled(server, monkeypatch):
    base, app = server
    sock = Socket(server, "frontend")
    sock.hello()
    refused = sock.command("reload")
    assert (refused["ok"], refused["status"]) == (False, 409)  # a server that does not restart itself says so
    restarts = []
    app.relaunch = [sys.executable, "-m", "ai_scratcher.assassin_ui", "--no-browser"]
    app.execv = lambda path, argv, env: restarts.append((path, argv))
    monkeypatch.setattr(assassin_ui, "preflight", lambda: None)
    held = app.hub.version("frontend")
    assert sock.command("subscribe", since=held)["ok"]
    reply = sock.command("reload")
    assert reply["ok"] and reply["result"]["requested"] is True and restarts == []  # scheduled, not yet carried out
    assert sock.next_event(2)["engine"]["requested"] is True
    assert app.check_engine() and restarts == [(sys.executable, app.relaunch)]  # the engine's own watch then re-executes it


@pytest.mark.syngate("ASSASSIN-FRONTEND-API-STOP")
def test_the_stop_command_is_answered_before_the_server_process_ends(server, monkeypatch):
    base, app = server
    ended = threading.Event()
    monkeypatch.setattr(frontend_api, "terminate", ended.set)
    monkeypatch.setattr(frontend_api, "STOP_DELAY", 0.4)
    sock = Socket(server, "frontend")
    sock.hello()
    reply = sock.command("stop")
    assert reply["ok"] and not ended.is_set()  # the answer is out before the process ends
    assert ended.wait(5)


@pytest.mark.syngate("ASSASSIN-RUNTIME-API-JOB")
def test_a_job_snapshot_tells_its_command_its_console_with_the_offset_after_it_and_its_return_code_once_ended(server, tmp_path):
    base, app = server
    gate = tmp_path / "gate"
    job = started(app, GATED, tmp_path, str(gate))
    status, snapshot = call(base, app, f"/api/runtime/job/{job.id}")
    assert status == 200 and snapshot == {"job": job.id, "command": [*GATED, str(gate)], "lines": ["one"], "offset": 1, "running": True,
                                          "returncode": None, "version": app.hub.version("runtime")}
    gate.write_text("")
    list(job.stream())
    _, ended = call(base, app, f"/api/runtime/job/{job.id}")
    assert (ended["lines"], ended["offset"], ended["running"], ended["returncode"]) == (["one", "two", "three"], 3, False, 0)
    assert call(base, app, f"/api/runtime/job/{job.id}?since_offset=2")[1]["lines"] == ["three"]  # the console from an offset on
    with pytest.raises(urllib.error.HTTPError) as unknown:
        call(base, app, "/api/runtime/job/99")
    assert unknown.value.code == 404


@pytest.mark.syngate("ASSASSIN-RUNTIME-API-SUBSCRIBE")
def test_a_runtime_subscription_sends_the_console_lines_from_the_offset_given_then_the_end_with_the_return_code(server, tmp_path):
    base, app = server
    gate = tmp_path / "gate"
    job = started(app, GATED, tmp_path, str(gate))
    sock = Socket(server, "runtime")
    sock.hello()
    assert sock.command("subscribe", job=job.id, since_offset=1)["ok"]
    snapshot = sock.next_event(2)  # the console from the offset given: nothing yet, the first line being held
    assert (snapshot["event"], snapshot["job"], snapshot["lines"], snapshot["offset"], snapshot["running"]) == ("snapshot", job.id, [], 1, True)
    other = Socket(server, "runtime")
    other.hello()
    assert other.command("subscribe", job=job.id + 1)["ok"]  # another job's console is another subscription's
    gate.write_text("")
    heard = events_until(sock, "end")
    assert [(event["event"], event.get("lines"), event["offset"]) for event in heard] == [("output", ["two"], 2), ("output", ["three"], 3), ("end", None, 3)]
    assert heard[-1]["returncode"] == 0 and all(event["job"] == job.id for event in heard)
    assert other.next_event(2)["event"] == "snapshot"
    with pytest.raises(TimeoutError):
        other.next_event(0.3)
    # Renewed from the version of an earlier snapshot, only the lines past the offset given are sent again.
    late = Socket(server, "runtime")
    late.hello()
    assert late.command("subscribe", job=job.id, since=0, since_offset=2)["ok"]
    assert [(event["event"], event.get("lines"), event["returncode"] if event["event"] == "end" else None) for event in events_until(late, "end")] == [
        ("output", ["three"], None), ("end", None, 0)]


@pytest.mark.syngate("ASSASSIN-RUNTIME-API-CANCEL")
def test_the_cancel_command_stops_a_running_job_with_every_process_it_started(server, tmp_path):
    base, app = server
    script = "import subprocess, time\nprint(subprocess.Popen(['sleep', '60']).pid, flush=True)\ntime.sleep(60)"
    job = started(app, [sys.executable, "-c", script], tmp_path)
    child = int(job.lines[0])
    sock = Socket(server, "runtime")
    sock.hello()
    assert sock.command("subscribe", job=job.id, since=app.hub.version("runtime"))["ok"]
    assert sock.command("cancel", job=job.id)["ok"]
    assert events_until(sock, "end", 15)[-1]["returncode"] not in (None, 0)
    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail("the process the job started is still alive")
    missing = sock.command("cancel", job=99)
    assert (missing["ok"], missing["status"]) == (False, 404)
    assert sock.command("cancel", job="x")["status"] == 400
