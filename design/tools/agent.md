# Agent tool

**Explicit delegation, harness-controlled.** `{"tool": "agent", "uid", "prompt", "model",
"effort", "modes"}` begins a new session of the named item, anchored there with that item's own
seed context, and runs its first turn. That statement and seed context are the whole briefing:
without a `prompt` the session starts with the standing instruction to carry out the item's
statement and report (`synthetic.DELEGATION_TEXT`); a `prompt` only adds a detail the tree does not
hold, and one past 300 characters is refused as restating the task, the parent putting what the
statement lacks into it with `edit` instead — so a delegation never pays twice for context the
tree already carries. Every `agent` call of a batch runs in parallel after the batch's other
calls. The parent awaits the task, not the conversation: newer input lets it reply while a child
is still running. A pending foreground report automatically resumes the current parent conversation,
without interrupting a request in flight or superseding newer instructions. Each report identifies
its delegation: `- agent UID (session UID/s): report`. The delegated
session is never an open one: the item's live session and its other sessions go on untouched, so a
busy item refuses nothing; a call naming the calling session's own item is refused. The session is
listed with its item's sessions and shown as any session is, its whole transcript there and
nowhere else.

A call marked `"background": true` is not awaited: it is answered at once with `- agent UID:
started in the background (session UID/s)`, the parent turn goes on and may end while the child
runs, and the child is stopped by a stop of the parent only while the parent runs. When the
child's turn ends, its report joins the parent's log as an agent report message linking the
session and waits among the parent's unreported reports — kept with it across restarts — to head
the next message without starting a request of its own, in a conversation with a connector session; without one the kept
history carries them.

**A session the caller began** is addressed by `session` instead of `uid` or `name`, any other
session refused:

- `{"tool": "agent", "session": "UID/s"}` tells its status — its state, its turn count and the
  reply of its last ended turn — and with `"wait": true` is awaited until the turn it runs ends,
  answered with that turn's delegation report.
- `{"tool": "agent", "session": "UID/s", "prompt": "…"}` sends the prompt as the session's next
  message — its next turn, or a queued message of the turn it runs — awaited and answered as a
  delegation is, `background` included; the prompt limit holds.

On a new session, `connection` and `model` select a pair from the models listing. The harness checks the agent’s required permissions against that connection and uses the pair for dispatch, including later rounds and messages to the session. An invalid pair is refused before a child starts; it never selects a default instead. Without an override, an item inherits its caller’s setup and a named agent uses its configured locator.

`{"tool": "agent", "name": "explore", "prompt": "…"}` names an agent of the prompt library instead
of an item and runs it as an off-context session `explore/s`; its report comes back as an
item-bound call's does, `background`, status and further messages included.
