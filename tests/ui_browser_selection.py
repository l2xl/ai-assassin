# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Select a Playwright browser for UI tests."""

from contextlib import contextmanager
import os

import pytest


@contextmanager
def launch_browser():
    """Yield a browser, respecting an explicit engine selection."""
    selected = os.environ.get("ASSASSIN_TEST_BROWSER")
    engines = ("chromium", "firefox", "webkit")
    if selected is not None and selected not in engines:
        raise ValueError(f"Unknown ASSASSIN_TEST_BROWSER {selected!r}; choose chromium, firefox or webkit")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        if selected is not None:
            raise RuntimeError("Playwright is required for the selected browser") from exc
        pytest.skip("Playwright is not installed")

    with sync_playwright() as playwright:
        failures = []
        browser = None
        for name in (selected,) if selected is not None else engines:
            try:
                browser = getattr(playwright, name).launch(headless=True)
                break
            except Exception as exc:
                if selected is not None:
                    raise RuntimeError(f"Could not launch selected browser {name}: {exc}") from exc
                failures.append(f"{name}: {exc}")
        if browser is None:
            pytest.skip("No Playwright browser available: " + "; ".join(failures))
        try:
            yield browser
        finally:
            browser.close()
