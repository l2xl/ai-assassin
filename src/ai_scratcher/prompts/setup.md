---
kind: tool
description: Read the models a chat may run on and recommend one of them for the task at hand
calls:
  models:
    description: "List the models this chat may run on, with their connection, family, tier, strengths, efforts and media"
  setup:
    description: "Recommend one listed model for the task at hand; the harness applies it or asks the user"
    describe:
      connection: "The connection of the recommended model, as the models listing names it"
      model: "The recommended model, as the listing names it"
      reason: "Why this model suits the task"
      effort: "The effort to run it at; its own default without it"
      media: "The output MIME type a media request needs"
      prompt: "For a media request, the prompt the model is given"
    required: [connection, model, reason]
    optional:
      effort: {type: string}
      media: {type: string}
      prompt: {type: string}
---
# Setup
`{"tool": "models"}` reads the models this chat may run on: one JSON line each with its `connection` and `model`, its `family` and `tier` — a larger tier the stronger model of its family —, its `strengths`, `efforts` and declared `media.input` and `media.output` MIME types, the current model marked `"current": true`; what a connection does not state is left out.
`{"tool": "setup", "connection": "mixroute", "model": "claude-haiku-5-5", "effort": "low", "reason": "a rename needs no more"}` recommends one listed model for the task at hand, `effort` left out for the model's own; the harness answers with the recommendation as it stands.
- Send `setup` as the sole call in its answer. An approved ordinary recommendation hands the turn over to the selected model in a fresh connection session.
- For media use `{"tool":"setup","connection":"…","model":"…","reason":"…","media":"image/png","prompt":"…"}` with a listed pair supporting the requested output MIME type. The generation prompt defaults to the user's message. Approval runs a fresh child session on the selected model. The parent chat keeps its model.
- A connection, model, effort or media type the listing does not hold is refused, and so is a call without its reason.
