---
kind: skill
description: Use the item and file views already in a context-bound chat
default: true
---
# Seed context
In a context-bound chat, AI Assassin seeds your system prompt with the project DAG focused on one item. The sections appear in order.
- Default instructions from the offered prompt library for your connection.
- `# Tree features` with the anchor's `test: enabled|disabled` switch.
- Complete item views, each once. Ancestors come first from the root, then the anchor and its descendants. Each `@UID`, `Item metadata:` JSON line and Markdown statement together give every `query` field. Only the anchor (`@` in calls) bears `@UID (active item)`. Message references append missing views.
- Linked files under `# Design <path>`, then key sources under `# Source <path>`. Contents use four-backtick fences. A missing source reads `(file not found)`.

Treat included material as already read. Read only missing or changed material and do not open, grep or query again what you have. Heavy files may appear by reference. Item views always remain complete.
