# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""AI Assassin page connections: one socket per component and four REST requests at once per tab, no held HTTP request, every
subscription of a component multiplexed over its socket -- [ASSASSIN-UI-CONNECTIONS]."""

import pytest

from test_assassin_ui import Page, app, chrome, server  # noqa: F401 -- the page fixtures

# Counts in the page, installed before its own script runs: the sockets of each component open at once and the most of them, the
# subscriptions sent over each, the REST requests out at once and the most of them, the slowest one, and the event streams opened.
COUNTER = """(() => {
  const seen = window.seen = { open: {}, most: {}, subscribes: {}, out: 0, mostOut: 0, requests: 0, slowest: 0, streams: 0 };
  const Socket = window.WebSocket;
  window.WebSocket = class extends Socket {
    constructor(url, ...rest) {
      super(url, ...rest);
      const name = new URL(url).pathname, send = this.send.bind(this);
      seen.open[name] = (seen.open[name] || 0) + 1;
      seen.most[name] = Math.max(seen.most[name] || 0, seen.open[name]);
      this.addEventListener("close", () => { seen.open[name]--; });
      this.send = (data) => { if (JSON.parse(data).op === "subscribe") seen.subscribes[name] = (seen.subscribes[name] || 0) + 1; return send(data); };
    }
  };
  const fetched = window.fetch;
  window.fetch = (...args) => {
    const began = performance.now();
    seen.requests++;
    seen.mostOut = Math.max(seen.mostOut, ++seen.out);
    return fetched(...args).finally(() => { seen.out--; seen.slowest = Math.max(seen.slowest, performance.now() - began); });
  };
  window.EventSource = class { constructor() { seen.streams++; throw new Error("no event stream"); } };
})()"""
LEAF = "document.querySelector('#doc .block[data-uid=\"LEAF-001\"]')"


@pytest.mark.syngate("ASSASSIN-UI-CONNECTIONS")
def test_a_tab_holds_one_socket_per_component_and_four_requests_at_once_none_of_them_held(server, chrome):
    base, app = server
    docs = app.root / "docs"
    docs.mkdir()
    for n in range(8):
        (docs / f"D{n}.md").write_text(f"# Doc {n}\n")
    links = ", ".join(f"[d{n}](docs/D{n}.md)" for n in range(8))
    (app.syngate_dir / "LEAF-001.yml").write_text(f"---\nparents: [ROOT]\ntest: ~\n---\nIt shall leaf, see {links}.\n")
    page = Page(chrome, "about:blank")
    chrome.call("Page.enable", session=page.session)
    chrome.call("Page.addScriptToEvaluateOnNewDocument", {"source": COUNTER}, page.session)
    chrome.call("Page.navigate", {"url": f"{base}/?token={app.token}"}, page.session)
    page.wait(f"{LEAF}?.querySelectorAll('.block-text a.filelink').length === 8")
    page.eval(f"{LEAF}.querySelectorAll('.block-text a.filelink').forEach((link) => link.click())")  # eight documents read at once, each subscribed
    page.wait(f"{LEAF}.querySelectorAll('.file-view .md h1').length === 8")
    (docs / "D3.md").write_text("# Doc 3 changed\n")
    page.wait(f"{LEAF}.querySelector('.file-view[data-file=\"docs/D3.md\"] h1')?.textContent === 'Doc 3 changed'")  # told by its document event
    page.eval("refresh().then(() => true)")  # a burst: the tree, the chats and the eight documents read anew
    page.eval("run('test', ['LEAF-001'])")  # a run, its console followed over the runtime socket
    page.wait("document.querySelector('#bottom-tabs [role=tab][data-end=ok]')")
    seen = page.eval("window.seen")
    sockets = {f"/api/{name}/ws": 1 for name in ("frontend", "syngate", "runtime", "synthetic")}
    assert seen["most"] == sockets and seen["open"] == sockets  # one socket per component, kept
    assert seen["subscribes"]["/api/syngate/ws"] >= 9  # the tree and the eight documents over the one syngate socket
    assert seen["mostOut"] == 4 and seen["requests"] > 12  # the bursts queued behind four requests at once
    assert seen["slowest"] < 2000 and seen["streams"] == 0  # no request held open, no event stream
