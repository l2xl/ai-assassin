# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Browser selection for UI tests."""

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import types

import pytest


@pytest.mark.syngate("ASSASSIN-UI-BROWSER-SELECTION")
def test_browser_selection(monkeypatch, tmp_path):
    spec = importlib.util.spec_from_file_location("ui_browser_selection", Path(__file__).with_name("ui_browser_selection.py"))
    selection = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(selection)
    events = []

    class Engine:
        def __init__(self, name):
            self.name = name

        def launch(self, **kwargs):
            events.append(("launch", self.name))
            if self.name != "firefox":
                raise RuntimeError("engine missing")
            return types.SimpleNamespace(close=lambda: events.append(("close", self.name)))

    class Playwright:
        def __enter__(self):
            return types.SimpleNamespace(**{name: Engine(name) for name in ("chromium", "firefox", "webkit")})

        def __exit__(self, *args):
            events.append(("stop",))

    api = types.ModuleType("playwright.sync_api")
    api.sync_playwright = Playwright
    monkeypatch.setitem(sys.modules, "playwright", types.ModuleType("playwright"))
    monkeypatch.setitem(sys.modules, "playwright.sync_api", api)
    monkeypatch.setenv("ASSASSIN_TEST_BROWSER", "firefox")
    with selection.launch_browser() as browser:
        assert browser is not None
    assert events == [("launch", "firefox"), ("close", "firefox"), ("stop",)]
    events.clear()
    monkeypatch.delenv("ASSASSIN_TEST_BROWSER")
    with selection.launch_browser():
        pass
    assert events[:2] == [("launch", "chromium"), ("launch", "firefox")]

    # Exercise pytest's actual exit code, not only the exception type.
    package = tmp_path / "playwright"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "sync_api.py").write_text("class sync_playwright:\n def __enter__(self):\n  return self\n def __exit__(self, *args): pass\n @property\n def chromium(self): return self\n def launch(self, **kwargs): raise RuntimeError('engine missing')\n")
    (tmp_path / "test_missing.py").write_text("from ui_browser_selection import launch_browser\ndef test_missing():\n with launch_browser(): pass\n")
    env = dict(os.environ, ASSASSIN_TEST_BROWSER="chromium", PYTHONPATH=os.pathsep.join((str(tmp_path), str(Path(__file__).parent))))
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", str(tmp_path / "test_missing.py")], env=env, capture_output=True, text=True)
    assert result.returncode == 1, result.stdout + result.stderr
    env["ASSASSIN_TEST_BROWSER"] = "unknown"
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", str(tmp_path / "test_missing.py")], env=env, capture_output=True, text=True)
    assert result.returncode == 1, result.stdout + result.stderr
