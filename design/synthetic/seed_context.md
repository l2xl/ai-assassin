# Seed context

The seed context begins with the default prompt from the library offered to the exchange, then the
focus item's test switch under `# Tree features` (`test: enabled|disabled`). Item views and the
descendant outline follow, with linked design files and key sources last. The switch is what the
delivery skill (`deliver.md`) reads to tell a task that reworks items how to carry them into the
project: tests bound to the changed leaves first and the listed sources until the `test` call
passes when enabled, the listed sources alone — the need of a test rework being the turn's own
judgement — when disabled.

- **Every item enters once**, at its first occurrence, and the default prompt once at the head. The
  selection is the item selection walk (`syngatelib.walk(items, uid, descendants=True)`): the
  ancestors root first, then the item, then its descendants in sibling order, depth first. A parent
  brings only its own ancestry. The root's selection is the whole DAG.
- **The focus and ancestors enter in full.** Each enters under its `@UID` line, followed by an
  `Item metadata:` JSON line and the Markdown statement. Together these carry every `query` field,
  including the full child list in sibling order, test bindings and setup where present. Only the
  focus is marked `@UID (active item)` unless `context` supplies another one-line `label`.
- **Descendants are an outline.** Under `# Descendants`, each gets one `@UID — title` line in walk
  order. The title is the item's outline title, not its statement or metadata. `query` reads a full
  view when needed; `context` can read the seed with that item as the focus.
- **Explicit references supply complete views.** A message's `@UID` references append an unlabelled
  complete view for each known item outside the current full selection, once in first mention order.
  This includes outlined descendants and items outside the seed. References alone bring no files
  and do not change the seed selection. On resume, those views come with the context update.
- **Linked design files follow the outline.** Every project file the complete seed views link,
  each once and none a key source already lists, follows them as a `# Design <path>` section holding
  its text in a four-backtick fence; a linked file that does not exist is left out.
- **Key sources close the seed.** The `sources` of the complete seed views, each file once in
  selection order, follow as `# Source <path>` sections holding the file's text in a four-backtick
  fence; a missing file says so in place.
- **Only farther ancestors' files are budgeted.** In a measured seed, files named by the focus or
  any direct parent enter whole without using the budget, even when named farther up as well.
  The `syngate context` CLI uses the same item and outline layout and includes eligible files
  whole, without measuring or calling model services.
