---
kind: agent
description: <When this off-context agent fits and what it returns>
# Only the harness starts this agent, by its file stem: the orchestrator's match or an action of the page, never a model's call.
# Only the harness invokes orchestrator agents such as match and scan.
examples: []  # Optional requests for automatic matching
tools: []     # List tools by file stem. Available default tools are added automatically.
skills: []    # List every needed skill by file stem, including default skills.
---
# <Agent name>
Given <inputs in the request and any startup data>, produce <specific deliverable>.
You receive no DAG seed or transcript of the chat you were started from. Do not assume access to its permissions or files.

- **Scope** — Specify what the agent may inspect or change and which decisions stay with the user.
- **Method** — Give the steps for reliable results and say when to stop rather than guess.
- **Report** — Return findings, evidence, changes and blockers. Distinguish verified facts from inferences.
