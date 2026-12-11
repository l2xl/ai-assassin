# Turn failure

A turn passes a fixed path of **phases**, and every fault the harness meets is told by the phase it
met it in, never as a bare error and never by blocking the chat.

| phase | what runs | what fails it |
|---|---|---|
| turn preparation | the setup, the notices, the parts of the message read back | a part no longer kept, a route that cannot be resolved |
| model ranking | the rank agent, at the first turn of a configuration | the ranking model not answering, no ranking in its answer |
| agent match | the embedding gate and the match agent | every locator of `embed` or of `match` failing |
| file measuring | the seed context of a new session or of a `for` | every locator of `embed` or `rerank` failing |
| LLM query | a round sent to the chat's connection | the connection refused, timed out, failed or ended |
| answer format | the answer of a round read against the tool definitions | the rounds of the turn run out on answers refused |
| security scan | the scan agent before an altering call | every locator of `scan` failing |
| tool execution | the calls of an answer applied | a fault of the harness applying one — not a refusal |
| pruning | the prune agent over the ended turn | every locator of `prune` failing |

## What the model mends is not a failure

A malformed answer, an unknown tool, a refused call, a test run that fails, a shell command that
exits non-zero — all of it goes back to the chat's model as the next prompt of the turn: the model
reads it and answers again. Those are the exchange, not failures. A **failure** is what the model
cannot be told within the turn: the turn ends at once with it.

## A failed turn

- **Its outcome** names the `phase` and the `diagnosis` — the fault in words, with what was tried:
  every model locator of a failed role with the fault met on each, the exit and stderr of a CLI, the
  HTTP status of a connection.
- **Every failure ends the turn**, at the phase it met: a fault of the match or the measuring does not
  fall back to a turn without them, and a failing scan never lets an altering call through. Pruning is
  the one phase after the reply: its failure leaves the reply and the turn's steps as they are, and is
  told the same way.
- **A stop is no failure**: a turn the user stopped is marked stopped, whatever phase it stood in.

## Where it is shown

- **On the user's message.** The message the failed turn answered carries a failure mark at its right,
  in the column of the message's own marks: a warning sign with the phase, its tooltip the phase and
  the diagnosis, a click unfolding the diagnosis under the message. The mark is kept with the message
  in the chat log, and stays when later turns succeed.
- **In the log.** The failed turn's error message names the phase above its text and keeps its retry
  and remove marks.
- **Beside the reply line.** While the chat's last turn failed, a warning pill stands beside the
  reply line's input — the phase failed, its tooltip the diagnosis, a click bringing the failed
  message into view. It never disables the input nor the send: a message typed and sent starts the
  next turn at once, and the pill leaves with that turn's start.

## The next turn is told

The next turn of the conversation is headed by a harness note naming every message whose turn failed
since the last turn that told one, with its phase and diagnosis: the model reads that its earlier
message was not answered, and why. A message the turn sends again — a retry — is not named: it is
being answered now. The note is told once: a turn whose round reached the model settles it.

## The wire log

Every failure is also a `failure` entry of the session's wire log, at the stage it met, the phase
named in it.
