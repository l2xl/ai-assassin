# Library delivery

A connection declares `library_delivery` and receives the library at dispatch. For a
context-bound chat, `text` puts the default prompt at the head of the seed context and builds
the answer schema from the library. With `native`, only the default skills head the seed
context; skills on request and tools use the provider's own configuration.

Off-context chats use the named prompt's skills and tools plus the library's default tools.
Private orchestrator requests use the agent's own prompt and answer schema without skills or tools.

A tool's front matter lists its `calls` — each with its `required` string fields and `optional`
JSON-schema properties — so a tool added to the library needs no change of the connector. The
Claude Code connector is `native`: for a context-bound chat, every skill on request is a
`skills/<name>/SKILL.md` of a temporary plugin folder
given with `--plugin-dir` (the `Skill` tool allowed for the turn); the calls of the tools make the
JSON schema of the structured answer, the tools' texts its description.
