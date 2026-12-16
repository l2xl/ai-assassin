# Prompt library

The package’s `prompts/` folder holds Markdown prompts named by file stem. `synthetic.LIBRARY`,
`SKILLS`, `PROMPTS` and `ANSWER_SCHEMA` are live views that reread the files on each access.
Each round uses one consistent read for the default prompt, answer schema and skill calls.

Each prompt’s front matter gives its `description` and `kind`.

- A **skill** adds instructions to the model’s context. `syngate.md` gives the DAG rules.
  `reply.md` puts the main point first and folds long or supporting lists of tests, reworded
  items or changed files into a `<details>` section that initially shows only its summary.
- A **tool** defines the calls a model can include in an answer. The harness runs the calls
  and returns their results in the next prompt.
- An **agent** prompt guides one conversation for one purpose. An **off-context agent** such
  as `commit` or `test` runs an ordinary chat from that prompt and a request, without a DAG
  seed. The `chat` prompt is `user_only: true`: independent chats use their own selected model,
  and the prompt is unavailable for routing, matching or delegation.
  Only the harness invokes **orchestrator agents** such as `match` and `scan` and uses
  their results to guide a chat. These private exchanges stay out of chat history.

## Prompt delivery

The harness builds the default prompt from the offered library without a `CLAUDE.md`.
For `text` delivery it includes the default skills, the names and descriptions of skills on
request, then every offered tool definition. `{"tool": "skill", "name": "test_setup"}` returns
the requested skill as the next prompt. For `native` delivery the seed contains the applicable
default skills and the connector supplies tool definitions and on-request skills.

An independent user chat receives the same offer as an item chat, without the item seed.
Its `chat` instructions precede the default prompt for the connection. Callable agents are
listed by name and description; their instructions stay in their own sessions.

A named subagent lists every skill it needs, even those marked `default: true`.
Available default tools such as read-only grep reach both context-bound and off-context
chats even when unlisted. Orchestrator agents receive no tools or skills.

A skill’s `delivery`, if set, must match the connection for the skill to enter a system
prompt, whether by default or through an agent’s list. `call_tool.md` describes the round
for all connections. `call_tool_text.md` (`text`) describes the answer object in the message
or the plain form with a fenced block. `call_tool_structured.md` (`native`) describes the answer tool.

## Function declarations

The same `calls` that define the answer schema supply `synthetic.function_tools` with one
OpenAI chat completion function per call. Each uses the call’s name and `description`, typed
parameters with text from `describe`, and the `required` list. Extra fields are forbidden.
When alternatives share a call name, as the three grep tools do, only the first declares it.

The `skill` function lists on-request skills as `name` values with their descriptions.
The `agent` function lists only off-context agents as `name` values. A chat can also delegate
by `uid` to a context-bound agent whose DAG seed is anchored at that item. Either agent is a
**subagent** when another chat delegates work to it.

## Prompt authoring

Start a tool, skill or callable off-context agent from `tool.md`, `skill.md` or `subagent.md`
under `src/ai_scratcher/prompt_templates/`. Only `prompts/` is read at runtime. Before publishing,
check the prompt against the library parser and its handler or connector. Give each call a
`description` and each field a `describe` entry. Keep instructions short, technical and free of repetition.
