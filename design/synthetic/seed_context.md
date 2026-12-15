# Seed context

The seed context begins with the default prompt from the library offered to the exchange, then the
anchored item's test switch under `# Tree features` (`test: enabled|disabled`). Complete item views
follow, with linked design files and key sources last. The switch is what the
delivery skill (`deliver.md`) reads to tell a task that reworks items how to carry them into the
project: tests bound to the changed leaves first and the listed sources until the `test` call
passes when enabled, the listed sources alone — the need of a test rework being the turn's own
judgement — when disabled.

- **Every item enters once**, at its first occurrence, and the default prompt once at the head. The
  selection is the item selection walk (`syngatelib.walk(items, uid, descendants=True)`): the
  ancestors root first, then the item, then its descendants in sibling order, depth first. A parent
  brings only its own ancestry. The root's selection is the whole DAG.
- **Every item view is complete.** Each selected item enters under its `@UID` line, followed by an
  `Item metadata:` JSON line and the Markdown statement. Together these carry every `query` field,
  including the full child list in sibling order, test bindings and setup where present. Only file
  contents can be held back, not item information. No follow-up query is needed for a selected item.
- **Every item is addressable.** Only the anchor is marked `@UID (active item)` unless `context`
  supplies another one-line `label`. A message's `@UID` references append only items missing from
  the seed, in the same complete format without a label.
- **Linked design files follow the statements.** Every project file the selected statements link,
  each once and none a key source already lists, follows them as a `# Design <path>` section holding
  its text in a four-backtick fence; a linked file that does not exist is left out.
- **Key sources close the context.** The `sources` of the selected items, each file once in
  selection order, follow as `# Source <path>` sections holding the file's text in a four-backtick
  fence; a missing file says so in place.
