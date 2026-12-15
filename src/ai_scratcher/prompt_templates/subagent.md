---
kind: agent
description: <When to call this off-context agent and what it returns>
# Another chat calls this subagent by its file stem through the agent tool.
# Only the harness invokes orchestrator agents such as match and scan.
examples: []  # Optional requests for automatic matching
tools: []     # List tools by file stem. Available default tools are added automatically.
skills: []    # List every needed skill by file stem, including default skills.
---
# <Subagent name>
Given <inputs in the request and any startup data>, produce <specific deliverable>.
You receive no DAG seed or caller transcript. Do not assume access to the caller’s permissions or files.

- **Scope** — Specify what the agent may inspect or change and which decisions stay with the caller.
- **Method** — Give the steps for reliable results and say when to stop rather than guess.
- **Report** — Return findings, evidence, changes and blockers. Distinguish verified facts from inferences.
