# Agent match

Only a user's message starting a turn in a context-bound chat goes through the gate. The
harness can route it directly to a visible off-context chat (`commit` or `test`) without
delegation.

- **Gate.** The harness ranks item statements and off-context agents together by cosine
  similarity to the embedded message. Each agent scores by its best `example`. Entries at
  or above `orchestrator.match_threshold` (default 0.75) make the shortlist. With no agent
  on the list, the message stays with the DAG. If an agent is the only entry, it runs.
  Both cases skip `match`.
- **Confirmation.** If an agent shares the shortlist with any other entry, the harness
  privately calls the orchestrator agent `match` on the originating chat's connection,
  model and effort. It sends the message, the last exchange and only the shortlisted agents.
  `match` returns `{"agent": "<name>"}` for one agent that covers the whole request or
  `{"agent": null}`. Questions such as `why does the queue test fail?` and doubtful cases
  stay with the DAG.
- **Matched chat.** The user's message opens the selected agent's session. The originating
  chat runs no turn for it and keeps a link line outside the exchange naming the agent and
  session address. The `log` tool reads the report as the off-context session's reply.
- **Status.** The agent's prompt tells it to judge the outcome and open its closing reply
  with one status line followed by the report. A missing line defaults to `success`. An
  error, a stop or a turn closed by the harness always counts as `failure`.
  - `Status: silent` means the job is done and needs no follow-up, as with a completed commit.
  - `Status: success` means the job is done and the originating chat can continue.
  - `Status: failure` means the agent cannot finish unaided, as with a failed test binding,
    a refused commit or missing input.
- **Return.** For `silent`, only the link shows that the session ended. For `success` or
  `failure`, the harness sends the originating chat the agent name, session address, status
  and report. A failure explicitly requires a response. This message starts the next turn
  immediately or queues behind a running turn. It bypasses matching, so the context-bound
  agent can respond with an edit or a delegation.
