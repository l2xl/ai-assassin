# Synthetic AI harness core

An **agent** manages one conversation for one purpose. Its user is whoever sends the first
message to the model, whether a person, a tool, the harness or another model. To that user,
the agent is the conversation. Synthetic supplies the prompts, connections and tool calls.

- An **off-context agent** runs an ordinary chat from a named prompt and a request, without a DAG seed.
- A **context-bound agent** starts with AI Assassin’s **seed context**. The harness fills the
  system prompt with a projection of the project DAG focused on one item, the **anchor**.
  The model can continue the conversation or record what it learns through tree calls.
- An **orchestrator agent** works privately for the harness. Only the harness can invoke it.
  Its result guides the chat, while the exchange stays out of chat history and the agent
  stays off the chat model’s list of callable agents.

A **subagent** is a context-bound or off-context agent working on another chat’s behalf.
When the harness consults `match` and routes a request to `commit`, it opens an off-context
chat. When another chat delegates to `commit` through the `agent` tool, `commit` runs as
its subagent and reports back.
