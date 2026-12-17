---
kind: skill
description: Use the item and file views already in a context-bound chat
default: true
---
# Seed context
In a context-bound chat, AI Assassin seeds your system prompt with the project DAG focused on one item. The sections appear in order.
- Default instructions from the offered prompt library for your connection.
- `# Tree features` with the anchor's `test: enabled|disabled` switch.
- Complete item views for the ancestors, root first, and then the anchor. Each `@UID`, `Item metadata:` JSON line and Markdown statement together give every `query` field. Only the anchor (`@` in calls) bears `@UID (active item)` or the label supplied to `context`.
- `# Descendants` lists one `@UID — title` line per descendant. Use `query` for a full view or `context` to read with that item as the focus. Explicit `@UID` references in a message supply missing full views, not their files.
- Files of the complete views: linked files under `# Design <path>`, then key sources under `# Source <path>`. Contents use four-backtick fences. A missing source reads `(file not found)`. Focus and direct-parent files enter whole; farther ancestors' files can appear by reference.

Treat included material as already read. Read only missing or changed material and do not open, grep or query again what you have. A resumed chat reports descendant additions and retitles without automatically including their statements or files.
