# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Shared fixtures for the AI Assassin suite + coverage JSONL emitter.

Tests bind to items with @pytest.mark.syngate("UID"[, "binding_name"]).
When SYNGATE_COVERAGE_FILE is set, each executed syngate-marked test appends a
{"tags": [...], "passed": bool, "name": nodeid} record for `syngate report`.
"""

import importlib
import json
import os
import sys
from pathlib import Path

import pytest
import yaml

from ui_browser import ui_browser  # noqa: F401 -- session fixture shared by the page tests

# The bound (frozen) routines import the toolkit modules by their bare names from the pre-package era; alias them so those spans stay byte-identical.
for _name in ("syngatelib", "syngate", "assassin_ui", "synthetic", "check_self_approval", "render_syngate_report", "api_connection", "tiering", "matching", "testtags", "testselect", "testreport", "wirelog", "services", "backend_api",
              "frontend_api", "runtime_api", "syngate_web_api", "synthetic_api"):
    sys.modules.setdefault(_name, importlib.import_module(f"ai_scratcher.{_name}"))


def pytest_configure(config):
    config.addinivalue_line("markers", "syngate(uid, name=None): bind this test to a leaf binding")
    config.addinivalue_line("markers", "real_ranking: the app's model ranking asks the rank agent, as the server does")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    coverage_file = os.environ.get("SYNGATE_COVERAGE_FILE")
    if not coverage_file or (report.when != "call" and report.passed):
        return
    for marker in item.iter_markers("syngate"):
        tags = [str(arg) for arg in marker.args]
        if not tags:
            continue
        log = "" if report.passed else report.longreprtext[-4000:]
        record = {"tags": tags, "passed": report.passed, "name": item.nodeid, "log": log}
        with open(coverage_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def make_item(syngate_dir, uid, description, parents=(), header="", order=0, tests="absent", reviewed=None, features=("test", "review")):
    """Write a syngate item file in the legacy flat shape, so the whole suite keeps reading it -- `header` reads as the first line of
    the body; tests: 'absent' | None | sha | {name: sha}. A root (no parents) switches on `features`, both by default."""
    syngate_dir.mkdir(parents=True, exist_ok=True)
    data = {"header": header, "description": description, "parents": list(parents)}
    if order:
        data["order"] = order
    if tests != "absent":
        data["test"] = tests
    elif not parents:
        data["test"] = "enabled" if "test" in features else "disabled"
    if reviewed is not None:
        data["review"] = reviewed
    elif not parents:
        data["review"] = "enabled" if "review" in features else "disabled"
    (syngate_dir / f"{uid}.yml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))


@pytest.fixture(autouse=True)
def x11_desktop(monkeypatch):
    """Pins the tiling method of every app to `browser`, as on X11, so the desktop the suite runs on changes no expectation."""
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")


@pytest.fixture
def syngate_tree(tmp_path):
    """Yields (syngate_dir, make_item); load with syngatelib.load_tree(syngate_dir) once built."""
    syngate_dir = tmp_path / "syngate"
    syngate_dir.mkdir()
    return syngate_dir, make_item


def ranked(app, roles):
    """Stand a fixed model ranking on `app` -- role -> a model locator or a list of them, best first -- in place of the rank agent, the
    ranking kept made anew from it at the next turn. A `default` entry serves every agent of the app's library the entries do not name."""
    from ai_scratcher import services, synthetic
    agents = synthetic.load_agents(app.library)
    named = {role: services.locators(entry) for role, entry in roles.items()}
    default = named.pop("default", [])
    app.fixed_ranking = {**{name: list(default) for name in agents if name != services.RANK_AGENT}, **named}
    app.ranking = None


@pytest.fixture(autouse=True)
def fixed_ranking(request, monkeypatch):
    """The model ranking of every app is the one `ranked` stood on it -- none by default, every role unserved -- and asks no model, so a stub
    connection hears the turns alone; a test marked `real_ranking` has its app ask the rank agent, as the server does."""
    if request.node.get_closest_marker("real_ranking"):
        return
    from ai_scratcher import assassin_ui

    def rank_models(self, ranker):
        roles = {role: list(listed) for role, listed in (getattr(self, "fixed_ranking", None) or {}).items()}
        return {"roles": roles, "unserved": {}}
    monkeypatch.setattr(assassin_ui.AssassinApp, "rank_models", rank_models)
