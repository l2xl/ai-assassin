# Turn pruning

Much of what a turn adds to a session adds nothing to its meaning: a tree query the seed context
already answers, passing test output, a closing text restating the calls applied.

Nothing of it is cut automatically: the Orchestrator judges no turn when it ends and asks no
model what to keep. Pruning is the user's mark alone, and the Orchestrator only carries it out.
- **Stubs.** A cut step leaves one line naming its turn and step and what it was (`[turn 7 step 3:
  test run, 12 passed — read with log]`), carried in the harness's next message, never written
  into an AI message.
- **Pruned is a state of its own**, not the user's fold. A pruned message stays in the log in full
  under its mark. The **prune switch** is that mark, on every step line and AI message of the log,
  the user's messages aside: a dim icon of a page of text lines, drawn by the page itself in the
  text colour — an eye over it on what the session keeps, a cross over it on what is pruned or
  set to be — whose tooltip and accessible name tell the state in words; a click returns a pruned
  one to the session or cuts a kept one. Every block of a step carries the switch of its step —
  each call of a batch, each file of a diff — and all of them stand in one column at the right
  edge of the log, a step line's and an AI message's alike. It takes effect with the chat's
  next message, brought into the running session, which is not ended for it — and, being the
  user's act, it asks no worth. The user's fold stays what it was: text the user took out of the
  exchange.
- **Taking effect.** A switch takes effect with the chat's next message, brought into the running
  session, which is not ended for it. A session the harness writes — an API connection's message
  list — is cut in place; a session its connection owns takes the switches through that
  connection's replay and is never restarted for them; a connection offering neither holds them
  until the conversation's next session.
- **Session continuity.** No token bound ends a turn, restarts the session or stands in the
  settings; what the session holds shrinks only by the switches the user sets.
- **New session head.** A conversation that starts a session anew — after a reset, a fold changed
  by hand, a new connection or model — heads it with its turns as the pruning holds them: the
  user's messages, the AI texts and every step result the user did not cut, the stubs standing
  where the cut ones stood, each line told as the user's, the assistant's or the harness's. It is never the
  message texts alone, so a file the turn read and still rests on reaches the new session.
- **The log tool** reads back what was pruned — not what the user folded
  out, nor what a security finding dropped.
