# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""assassin-status (ORCHESTRATOR-SERVICES-DIAGNOSE): report the live server process, current role locators, unserved roles and
non-idle chats with their questions, queued messages and running or held turns."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

SERVER_FILE = "assassin_server.json"


def find_record(start):
    """The server record of the project `start` lies in: the nearest ancestor holding `assassin_server.json`. -> (path, record) or (None, {})."""
    for folder in (Path(start).resolve(), *Path(start).resolve().parents):
        path = folder / SERVER_FILE
        if path.is_file():
            try:
                return path, json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return path, {}
    return None, {}


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def call(record, path, timeout=120):
    """The JSON answer of the server the record names to a GET of `path`."""
    request = urllib.request.Request(f"http://127.0.0.1:{record['port']}{path}", headers={"X-Assassin-Token": record["token"]})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def report(state, out=None):
    """Print the available routes, unserved roles and non-idle chats on `out`, stdout by default."""
    out = out or sys.stdout
    print("model services:", file=out)
    for role, listed in state["roles"].items():
        if listed:
            print(f"  ✓ {role} → " + ", ".join(f"{locator['connection']}/{locator['model']}" for locator in listed), file=out)
    for role, why in state["unserved"].items():
        print(f"  ✗ {role}: {why}", file=out)
    chats = state.get("chats") or {}
    print(f"chats not idle: {len(chats)}", file=out)
    for uid, chat in chats.items():
        line = f"  {uid}: {chat.get('state')}"
        if chat.get("turn"):
            line += f", turn {chat['turn']}" + (" held" if chat.get("held") is not None else "")
        if chat.get("asked"):
            line += f" — asked: {chat['asked']}"
        print(line, file=out)
        for text in chat.get("queue") or ():
            print(f"      queued: {text[:160]}{'…' if len(text) > 160 else ''}", file=out)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="assassin-status", description=__doc__)
    parser.add_argument("--root", default=".", help="the managed project, or any folder inside it (default: the working directory)")
    parser.add_argument("--json", action="store_true", help="print the diagnosis as JSON")
    args = parser.parse_args(argv)
    path, record = find_record(args.root)
    if path is None:
        print(f"assassin-status: no {SERVER_FILE} at or above {Path(args.root).resolve()}: no server was started for this project", file=sys.stderr)
        return 2
    if not all(record.get(key) for key in ("pid", "port", "token")):
        print(f"assassin-status: {path} is not a server record", file=sys.stderr)
        return 2
    if not alive(record["pid"]):
        print(f"assassin-status: the server of {path} (pid {record['pid']}) is gone; start `assassin` again", file=sys.stderr)
        return 1
    try:
        state = call(record, "/api/synthetic/services")
        state.pop("version", None)
    except urllib.error.HTTPError as err:
        hint = " (a server started before this tool lacks /api/synthetic/services: restart it)" if err.code == 404 else ""
        print(f"assassin-status: the server answered {err.code}{hint}", file=sys.stderr)
        return 1
    except (OSError, ValueError, EOFError) as err:
        print(f"assassin-status: the server on port {record['port']} does not answer: {err}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"server": {"pid": record["pid"], "port": record["port"]}, **state}, indent=1, ensure_ascii=False))
    else:
        print(f"server: pid {record['pid']}, port {record['port']} ({path})")
        report(state)
    return 0


if __name__ == "__main__":
    sys.exit(main())
