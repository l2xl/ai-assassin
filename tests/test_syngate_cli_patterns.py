# Open Trader
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""`syngate review` / `syngate clear` accept several UIDs and glob patterns
(`BUOY-00?`, `BUOY-*`), expanding patterns against the loaded tree.
`SYNGATE-TEST-RUN` covers selection and recording of bound test outcomes."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import pytest

import syngate
import syngatelib


def _leaf(uid, reviewed=None):
    return syngatelib.Item(uid=uid, path=Path(f"{uid}.yml"), description="x shall y\n", parents=["PAT"], tests={None: None}, reviewed=reviewed)


def _tree(test=True, review=True):
    branch = syngatelib.Item(uid="PAT", path=Path("PAT.yml"), description="Pattern\n\nbranch\n", parents=[], features={"test": test, "review": review})
    items = {"PAT": branch}
    for n in range(1, 4):
        uid = f"PAT-00{n}"
        items[uid] = _leaf(uid)
    return items


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "leaves_only")
def test_pattern_expands_to_matching_leaves_only():
    items = _tree()
    uids, errors = syngate._expand_uids(items, ["PAT-00?"], lambda item: item.is_leaf, "leaf")
    assert uids == ["PAT-001", "PAT-002", "PAT-003"]
    assert errors == []


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "branch_skip")
def test_star_pattern_skips_non_selectable_branch():
    items = _tree()
    uids, errors = syngate._expand_uids(items, ["PAT*"], lambda item: item.is_leaf, "leaf")
    assert uids == ["PAT-001", "PAT-002", "PAT-003"]
    assert errors == []


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "literal_passthrough")
def test_literals_pass_through_for_downstream_diagnostics():
    items = _tree()
    uids, errors = syngate._expand_uids(items, ["PAT", "NOPE-001"], lambda item: item.is_leaf, "leaf")
    assert uids == ["PAT", "NOPE-001"]
    assert errors == []


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "no_match_error")
def test_unmatched_pattern_is_an_error():
    items = _tree()
    uids, errors = syngate._expand_uids(items, ["ZZZ-*"], lambda item: item.is_leaf, "leaf")
    assert uids == []
    assert errors == ["pattern 'ZZZ-*' matches no leaf item"]


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "dedup")
def test_mixed_literals_and_patterns_deduplicate_preserving_order():
    items = _tree()
    uids, errors = syngate._expand_uids(items, ["PAT-002", "PAT-00?"], lambda item: item.is_leaf, "leaf")
    assert uids == ["PAT-002", "PAT-001", "PAT-003"]
    assert errors == []


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "clear_batch")
def test_clear_with_pattern_touches_only_reviewed_items(monkeypatch):
    items = _tree()
    items["PAT-001"] = _leaf("PAT-001", reviewed="a" * 64)
    items["PAT-003"] = _leaf("PAT-003", reviewed="b" * 64)
    written = []
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "write_item", written.append)
    assert syngate.cmd_clear(argparse.Namespace(uid=["PAT-*"])) == 0
    assert [item.uid for item in written] == ["PAT-001", "PAT-003"]
    assert all(item.reviewed is None for item in written)


@pytest.mark.syngate("SYNGATE-BATCH-REVIEW", "clear_unknown_literal")
def test_clear_with_unknown_literal_fails_after_processing_the_rest(monkeypatch):
    items = _tree()
    items["PAT-002"] = _leaf("PAT-002", reviewed="c" * 64)
    written = []
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "write_item", written.append)
    assert syngate.cmd_clear(argparse.Namespace(uid=["NOPE-001", "PAT-002"])) == 1
    assert [item.uid for item in written] == ["PAT-002"]


@pytest.mark.syngate("SYNGATE-TEST-RUN", "selection")
def test_bound_routines_are_selected_by_node_id_and_by_tag_pairs(monkeypatch, tmp_path):
    items = _tree()
    items["PAT-003"].tests = {"a": None, "b": None}
    located = {
        ("PAT-001", None): [syngatelib.Location("scripts/tests/test_pat.py", 1, "scripts/tests/test_pat.py::test_one", "")],
        ("PAT-002", None): [syngatelib.Location("test/pat/test_pat.cpp", 1, "test/pat/test_pat.cpp:1", "")],
        ("PAT-003", "a"): [syngatelib.Location("test/pat/test_pat.cpp", 9, "test/pat/test_pat.cpp:9", "")],
        ("PAT-003", "b"): [syngatelib.Location("test/pat/test_pat.cpp", 17, "test/pat/test_pat.cpp:17", "")],
    }
    (tmp_path / "test_pat").touch()
    runs, written = [], []
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "discover_bindings", lambda: located)
    monkeypatch.setattr(syngatelib, "write_item", written.append)
    monkeypatch.setattr(syngate.subprocess, "run", lambda argv, **kwargs: runs.append(argv) or argparse.Namespace(returncode=0))
    assert syngate.cmd_test(argparse.Namespace(uid=["PAT-00?"], build_dir=str(tmp_path), coverage_out=None)) == 0
    assert runs == [[sys.executable, "-m", "pytest", "scripts/tests/test_pat.py::test_one"], [str(tmp_path / "test_pat"), "[PAT-002],[PAT-003][a],[PAT-003][b]"]]
    assert written == []


@pytest.mark.syngate("SYNGATE-TEST-RUN", "unrun_record")
def test_a_binding_without_a_routine_is_recorded_as_failed(monkeypatch, tmp_path):
    items = _tree()
    coverage = tmp_path / "coverage.jsonl"
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "discover_bindings", lambda: {})
    assert syngate.cmd_test(argparse.Namespace(uid=["PAT-001"], build_dir=str(tmp_path), coverage_out=str(coverage))) == 1
    records, errors = syngatelib.load_coverage([coverage])
    assert errors == [] and list(records) == [("PAT-001", None)]
    assert records[("PAT-001", None)][0]["passed"] is False
    assert "must match exactly one routine" in records[("PAT-001", None)][0]["log"]

    named = syngatelib.Location("scripts/tests/test_pat.py", 1, "scripts/tests/test_pat.py::test_api", "")
    monkeypatch.setattr(syngatelib, "discover_bindings", lambda: {("PAT-001", "api"): [named]})
    assert syngate.cmd_test(argparse.Namespace(uid=["PAT-001", "PAT-002:api", "PAT-002"], build_dir=str(tmp_path), coverage_out=str(coverage))) == 1
    records, errors = syngatelib.load_coverage([coverage])
    assert errors == [] and records[("PAT-001", None)][0]["log"].endswith(  # a mistagged routine is named where the binding finds none
        "found: none; routines tagged for PAT-001: [PAT-001][api] scripts/tests/test_pat.py::test_api")
    assert [(r["passed"], r["log"]) for r in records[("PAT-002", "api")]] == [(False, "PAT-002: no binding named api, the item declares [PAT-002]")]
    assert records[("PAT-002", None)][0]["log"] == "binding [PAT-002] must match exactly one routine, found: none"  # the whole item, narrowed or not


@pytest.mark.syngate("SYNGATE-TEST-RUN", "pytest_skip")
@pytest.mark.parametrize("phase", ["setup", "call", "teardown"])
def test_pytest_skip_supersedes_coverage_and_fails_the_cli(monkeypatch, syngate_tree, phase):
    syngate_dir, make_item = syngate_tree
    root = syngate_dir.parent
    make_item(syngate_dir, "PAT", "branch\n")
    make_item(syngate_dir, "PAT-001", "x shall y\n", parents=("PAT",), tests={"check": None})
    tests = root / "tests"
    tests.mkdir()
    for name in ("conftest.py", "ui_browser.py"):
        (tests / name).write_bytes(Path(__file__).with_name(name).read_bytes())
    (tests / "test_pat.py").write_text('''import os
import pytest

def skip_at(phase):
    if os.environ.get("PAT_SKIP_PHASE") == phase:
        pytest.skip(f"fixture project skipped in {phase}")

@pytest.fixture
def lifecycle():
    skip_at("setup")
    yield
    skip_at("teardown")

@pytest.mark.syngate("PAT-001", "check")
def test_pat(lifecycle):
    skip_at("call")
''', encoding="utf-8")
    coverage = root / "coverage.jsonl"
    prior = {"tags": ["PAT-001", "check"], "passed": True, "name": "stale pass"}
    unrelated = {"tags": ["PAT-002"], "passed": False, "name": "unrelated failure"}
    coverage.write_text("".join(json.dumps(record) + "\n" for record in (prior, unrelated)), encoding="utf-8")
    argv = [sys.executable, "-m", "ai_scratcher.syngate", "test", "PAT-001:check", "--coverage-out", str(coverage)]
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.setenv("PYTEST_ADDOPTS", "")
    monkeypatch.setenv("PAT_SKIP_PHASE", phase)
    done = subprocess.run(argv, cwd=root, capture_output=True, text=True)
    assert done.returncode == 1 and "test: 1/1 item(s) run -- FAILED" in done.stdout, (done.stdout, done.stderr)
    records, errors = syngatelib.load_coverage([coverage])
    skipped = records[("PAT-001", "check")]
    assert errors == [] and all(record["name"] == "tests/test_pat.py::test_pat" for record in skipped)
    assert any(not record["passed"] and f"fixture project skipped in {phase}" in record["log"] for record in skipped)
    assert records[("PAT-002", None)][0]["name"] == "unrelated failure"
    monkeypatch.delenv("PAT_SKIP_PHASE")
    done = subprocess.run(argv, cwd=root, capture_output=True, text=True)
    assert done.returncode == 0 and "test: 1/1 item(s) run -- passed" in done.stdout, (done.stdout, done.stderr)


def _option_at_root(syngate_dir, option):
    """The feature switch read off a root file carrying `option` (a `key: value` line, or nothing)."""
    (syngate_dir / "PAT.yml").write_text(f"header: Pattern\ndescription: branch\nparents: []\n{option}", encoding="utf-8")
    return syngatelib.features(syngatelib.load_tree(syngate_dir)[0])


_load_tree = syngatelib.load_tree  # the tests below monkeypatch the module's own


def _rooted(syngate_tree, features, tests="absent"):
    """A file-backed tree: root PAT switching `features`, childless PAT-001 with `tests`."""
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "PAT", "branch\n", header="Pattern", features=features)
    make_item(syngate_dir, "PAT-001", "x shall y\n", parents=("PAT",), tests=tests)
    return _load_tree(syngate_dir)[0]


@pytest.mark.syngate("SYNGATE-TEST-OPT")
def test_the_test_option_at_the_root_withholds_bindings_and_stamping_alone(monkeypatch, capsys, tmp_path, syngate_tree):
    syngate_dir, _ = syngate_tree
    assert _option_at_root(syngate_dir, "test: enabled\n")["test"] is True
    assert _option_at_root(syngate_dir, "test: disabled\n")["test"] is False
    assert _option_at_root(syngate_dir, "")["test"] is False
    review = argparse.Namespace(uid=["PAT-001"], build_dir=str(tmp_path), coverage_out=None)
    items = _rooted(syngate_tree, features=("review",))
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "discover_bindings", lambda: {})
    assert syngate.cmd_test(argparse.Namespace(uid=["PAT-001"], build_dir=str(tmp_path), coverage_out=None)) == 0  # the run is never closed
    written = []
    monkeypatch.setattr(syngatelib, "write_item", written.append)
    assert syngate.cmd_review(review) == 0  # a childless item stamps without any routine
    assert [(item.uid, item.tests, item.reviewed == syngatelib.compute_stamp(item)) for item in written] == [("PAT-001", None, True)]
    assert "feature is off" not in capsys.readouterr().err
    items = _rooted(syngate_tree, features=("test", "review"))
    written.clear()
    assert syngate.cmd_review(review) == 0  # with the option on, an item without a binding of its own still stamps, nothing to run
    assert [(item.uid, item.tests, item.reviewed == syngatelib.compute_stamp(item)) for item in written] == [("PAT-001", None, True)]
    make_item = syngate_tree[1]  # the option of an item is what the switches above it set: a subtree switched off under a root switched on
    make_item(syngate_dir, "PAT-OFF", "sub\n", parents=("PAT",), tests="disabled")
    make_item(syngate_dir, "PAT-001", "x shall y\n", parents=("PAT-OFF",))
    make_item(syngate_dir, "PAT-002", "x shall z\n", parents=("PAT",), tests=None)
    items = _load_tree(syngate_dir)[0]
    assert syngatelib.features(items, "PAT-001")["test"] is False and syngatelib.leaves_under(items, "PAT") == ["PAT-002", "PAT-001"]
    passed = {("PAT-002", None): [{"passed": True, "name": "", "log": ""}]}
    assert syngatelib.compute_axes(items, passed)["PAT"]["test"] == syngatelib.TEST_PASSED  # the items awaiting no tests stand outside it
    assert syngatelib.compute_status(items, passed)["PAT"]["status"] == syngatelib.TEST_PASSED


@pytest.mark.syngate("SYNGATE-REVIEW-OPT")
def test_the_review_option_at_the_root_closes_the_stamping_commands(monkeypatch, capsys, tmp_path, syngate_tree):
    syngate_dir, _ = syngate_tree
    assert _option_at_root(syngate_dir, "review: enabled\n")["review"] is True
    assert _option_at_root(syngate_dir, "review: disabled\n")["review"] is False
    assert _option_at_root(syngate_dir, "")["review"] is False
    items = _rooted(syngate_tree, features=("test",), tests=None)
    monkeypatch.setattr(syngatelib, "load_tree", lambda: (items, []))
    monkeypatch.setattr(syngatelib, "discover_bindings", lambda: {})
    assert syngate.cmd_review(argparse.Namespace(uid=["PAT-001"], build_dir=str(tmp_path), coverage_out=None)) == 1
    assert syngate.cmd_clear(argparse.Namespace(uid=["PAT-001"])) == 1
    assert capsys.readouterr().err.count("the review feature is off for the item; switch it on with 'review: enabled' on the root item") == 2
    items = _rooted(syngate_tree, features=("test", "review"), tests=None)
    items["PAT-001"].reviewed = syngatelib.item_stamp(items, "PAT-001")
    written = []
    monkeypatch.setattr(syngatelib, "write_item", written.append)
    assert syngate.cmd_clear(argparse.Namespace(uid=["PAT-001"])) == 0  # with the option on, the stamp is dropped
    assert [(item.uid, item.reviewed) for item in written] == [("PAT-001", None)]
    make_item = syngate_tree[1]  # the option of an item is what the switches above it set: a subtree switched off under a root switched on
    make_item(syngate_dir, "PAT-OFF", "sub\n", parents=("PAT",), reviewed="disabled")
    make_item(syngate_dir, "PAT-001", "x shall y\n", parents=("PAT-OFF",))
    make_item(syngate_dir, "PAT-002", "x shall z\n", parents=("PAT",))
    items = _load_tree(syngate_dir)[0]
    for uid in ("PAT-002", "PAT"):
        items[uid].reviewed = syngatelib.item_stamp(items, uid)
    assert syngatelib.compute_axes(items, {})["PAT"]["review"] == syngatelib.REVIEWED  # the items carrying no stamp stand outside it
    capsys.readouterr()
    assert syngate.cmd_review(argparse.Namespace(uid=["PAT-001"], build_dir=str(tmp_path), coverage_out=None)) == 1
    assert syngate.cmd_clear(argparse.Namespace(uid=["PAT-001"])) == 1
    assert capsys.readouterr().err.count("PAT-001: the review feature is off for the item") == 2
