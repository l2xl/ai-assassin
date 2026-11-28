# Test run console

A run the page starts on an item from its status popup — a test run or, by the same means, a review or
clear run — is shown in a console: a tab of the bottom tab panel, beside the chat run logs. The
console only shows the run and stops it; what a run does and stamps is the status popup's design.

## The tab

- **One console per run.** Every run gets a console of its own, opened as a new tab, selected and
  shown, which unfolds a folded panel. The page opens one as well for a run it finds running, at
  load.
- **Caption.** The tab is captioned with the run's number on the server and its action — `3. Test`,
  `4. Review`, `5. Clear` — the exact run standing in the console alone and in the tab's tooltip.
- **Mark.** The tab carries a spinner while the run goes on and `✓`, `✗` or `■` once it ended.

## The console

The console heads with the run's state and its argv as run, `■ stop` while it runs, over the
streamed output. The stop pill ends the run, the state then reading `■ stopped`.

## Closing

A finished run's tab has the close mark `✕` that removes it, the panel going away with its last
tab; a running run's tab has none. A new run never closes an earlier console, so a finished run
stays readable while the next one goes on.

## Keep

The consoles stay across a reload of the page: the browser tab keeps, for the session, which runs
it shows and which one is selected, the server keeps its last 20 runs with their output, and the
reloaded page opens each again, replayed from the start — a run the server no longer holds, after
an engine restart, leaving no tab.
