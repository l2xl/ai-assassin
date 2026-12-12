# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Engine-neutral browser fixtures and page operations for the UI suite."""

import time

import pytest


@pytest.fixture(scope="session")
def ui_browser():
    from ui_browser_selection import launch_browser

    with launch_browser() as browser:
        yield browser


@pytest.fixture
def chrome(ui_browser):
    """One isolated context per test; keep the fixture name used by frozen routines."""
    context = ui_browser.new_context(viewport={"width": 1280, "height": 900})
    try:
        yield context
    finally:
        context.close()


class Page:
    def __init__(self, context, url, init_script=None):
        self.tab = context.new_page()
        self.errors = []
        self.tab.on("pageerror", lambda error: self.errors.append(str(error)))
        if init_script:
            self.tab.add_init_script(script=init_script)
        self.tab.goto(url, wait_until="domcontentloaded")

    def activate(self):
        self.tab.bring_to_front()

    def eval(self, script):
        # Evaluate a script for its completion value; never invoke a function it assigned.
        return self.tab.evaluate("source => (0, eval)(source)", script)

    def mouse(self, kind, x, y, clicks=1, buttons=1):
        mouse = self.tab.mouse
        mouse.move(x, y)
        if kind == "mousePressed":
            mouse.down(click_count=clicks)
        elif kind == "mouseReleased":
            mouse.up(click_count=clicks)
        elif kind != "mouseMoved":
            raise ValueError(kind)

    def wait(self, predicate, timeout=10):
        # Page-side polling compiles the predicate under the application's no-eval CSP.
        deadline = time.monotonic() + timeout
        while not self.eval(f"Boolean({predicate})"):
            assert time.monotonic() < deadline, f"page never reached: {predicate}; errors: {self.errors}"
            time.sleep(0.05)
