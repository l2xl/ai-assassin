# Agent match

A message asking for work that needs no item context is handed to the off-context agent that does it.

- **Gate.** The embedded message is ranked against the agents — each by its best `example` — and
  the statements of the items together, and an element is *in* when its cosine reaches the match
  threshold (`orchestrator.match_threshold` of the server settings, 0.75 by default). No agent in:
  the message stays with the DAG and nothing is asked of a model — the usual message costs no call
  here. One agent in and nothing else: that agent runs, still with no call.
- **Confirmation.** Several elements in, an agent among them: the match agent answers
  `{"agent": "<name>" | null}` over the message, the conversation's last exchange and the agents
  in alone — the items are dropped. Only a confirmed agent runs: a message that merely mentions
  testing (`why does the queue test fail?`) stays with the DAG, and so does every doubt. The
  question is narrow, so it runs on a cheap model: the `orchestrator.agents.match` model locator of the
  server settings, else Claude Code's `haiku` at `low` effort.
- **In a session of its own.** The matched message begins an off-context session of the agent and
  is its first message; the session it was typed in keeps a link line naming the agent and that
  session's address, outside its exchange, and runs no turn for that message. The agent's report is the reply of
  the off-context session, which the log tool finds there.
- **Status.** The agent itself judges how its job ended and opens its closing reply with one line,
  `Status: silent`, `Status: success` or `Status: failure`, the report following it. `silent`: the job is
  done and nothing needs the caller (a commit that went through). `success`: done, and the caller may go on with
  what follows. `failure`: the job is not done and the agent cannot mend it (a test run with a failed
  binding, a refused commit, a missing input) — the caller must react. The agent prompts instruct this. A reply without the
  line counts as `success`; a session that ended in an error, a stop or a turn the harness closed is a `failure`
  whatever it wrote.
- **Return.** The harness hands the report back by its status. `silent` returns nothing: the link line only
  shows the agent ended. `success` and `failure` return it to the session the message was typed in as a harness
  message — the agent, its session address, its status and the report, a `failure` saying the caller must react —
  which starts that session's next turn at once, or queues behind a turn it runs. The message is harness text,
  never matched to an agent again, so a failure the caller answers with a delegation or an edit goes on from there.
