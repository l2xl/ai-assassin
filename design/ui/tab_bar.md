# Tab bar

Both tab panels of the page — the main tab panel and the bottom tab panel — head their bodies with
a strip of tab handles, and the strip is one component of the page. The panel mounting it names each
tab's key, group, caption and mark, and what selecting and closing a tab does; the component holds
the handles, their groups, the group drop-down and the strip's scrolling. No strip markup, style or
handler exists beside it, so a tab reads and acts alike in both panels.

## Handles

A handle is a `role=tab` button of the strip's `role=tablist`: the mark its panel gives it — a chat
state, a run going on or ended — then its caption. It is as wide as its caption up to 14rem, a longer
caption cut with an ellipsis and whole in the handle's tooltip. A closable tab's close mark `✕`
stands inside the handle's frame, at its right end. The selected handle joins the body below it and
alone of its strip takes the focus by Tab.

The strip never wraps: holding more than its width it scrolls sideways, by its scrollbar and by the
mouse wheel, whose vertical turn over a strip wider than its panel becomes the strip's sideways
scroll; a strip that fits leaves the wheel to the page. Selecting a tab out of view scrolls the strip,
never the page, until its handle shows.

## Groups

Each tab belongs to the group its panel names:

- **Main tab panel.** The content panel's tab stands alone. A chat tab is gathered with the other tabs
  of its session's item, an off-context session's with those of its agent — the head of the session's
  address either way (`AREA-010/4` with `AREA-010/1`, `commit/7` with `commit/2`). A new off-context
  chat not yet sent has no session and stands alone, joining its agent's group once its first send
  gives it an address.
- **Bottom tab panel.** The test run consoles form one group. A chat run log is gathered by its
  session's item, an off-context session's by its agent; an item's legacy log joins its item's.

The groups stand in the order their first tab opened, the tabs of a group in the order they opened.
A group of one tab is a plain tab. A group of several is one handle: its front tab's handle, the `▾`
standing inside its frame at its left end — the mark and the caption right after it, with no gap, as
the close mark stands at its right end — so the frame of the selected handle encloses the whole of it.
The `▾` shows no number; its tooltip tells how many tabs the group holds.
A click on the `▾` opens the page's drop-down listing every tab of the group in their order, the front marked `●`: an entry selects its
tab, and the `✕` beside it closes that tab where the tab may be closed — a test run still going has
none. A group left with one tab is a plain tab again.

## Front

The front of a group is its tab last selected — by a click on its handle, a pick from the drop-down or
the page selecting it — and, of a group none of whose tabs was selected yet, its tab opened last. A tab
whose run, turn or chat starts is selected at that moment, which brings it to its group's front: a new
test run's console, the log of a session whose turn starts, a chat tab opened for a session started
from this page. Selecting a tab of another group leaves every group's front as it was.

Closing the selected tab selects its group's next front; the last tab of its group closed, the
selection goes to the front of the group after it, else of the group before it.

## What the tab remembers

The tabs come back after a reload in the order of their panel's own memory, each group's front the tab
selected then or, where none of the group was, its tab opened last.
