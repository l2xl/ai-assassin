# Offered library

The **offered library** is the part of the prompt library the server can use for a chat.
The harness checks requirements in each prompt’s front matter and selects the preferred
available alternative for each feature. A chat sees only the selected tool definitions.

```yaml
---
kind: tool
feature: grep
rank: 1
requires:
  - command: [rg, --version]
---
```

- **Requirements.** Each entry in `requires` gives a `command` as an argument list and optional
  `output` text. The harness runs each command in the project root without a shell or stdin.
  The command must exit 0 within a short time limit and print any required text on stdout or
  stderr. A malformed entry, missing command, failure or timeout excludes the prompt. A prompt
  without `requires` passes this check automatically.
- **Feature.** `feature` names a facility several prompts serve as alternatives, `rank` their
  order of preference — a lower rank first, a prompt without one after every ranked one, ties by
  name. Of the prompts of one feature the offered library holds the first whose requirements are
  all met and none of the others; with none met the feature is absent. A prompt without `feature`
  is its own.
- **Probe.** Each requirement is probed once in a server's run, at its first need, and its outcome
  kept in the server's memory, keyed by its command and its output, for every later turn. The
  library stays live — a prompt file added or edited shapes the next turn — only a requirement
  already probed is not run again; installing a program while the server runs takes a restart.
- **Chat prompts.** Item chats and independent user chats use the same offered library for
  the default instructions, native skills and tools, answer schema and call validation.
  Only item chats receive a DAG seed. An off-context agent’s
  `skills` and `tools` must also come from this selection. A missing entry prevents launch.
  Readers outside chats retain the full `synthetic.LIBRARY`.
- **Agent names.** The `agent` tool offers no agent of the library by name: a chat delegates
  by item `uid` alone. Only the harness starts off-context agents such as `commit` and `test`,
  and only it invokes orchestrator agents such as `match` and `scan` or uses their results.
- **Default tools.** A tool marked `default: true` still goes through the same selection.
  The selected read-only grep alternative reaches both context-bound and off-context chats,
  even when unlisted. If no alternative qualifies, no chat gets grep. Orchestrator agents
  receive no tools, including defaults.
- **Git** is the first requirement: the git tool requires `git rev-parse --is-inside-work-tree` to
  print `true` in the project root, the hook carrying what used to be its special case.

What the hook does not do: it never installs or suggests a program, never changes a prompt's text
by what it found — an alternative of its own is written for each carrier — and never probes on a
turn's behalf beyond the commands the prompts name.
