# First setup

`assassin-setup` serves the local models a project starts with, so that the embedding and reranking
models are there before the first message. The server runs it by itself when the settings hold no
`orchestrator` section, the chats showing `setting up the model services…` with the step at hand
until it ends; it is also run by hand.

1. **Local models.** It serves the preset `local` — `assassin-models up local`, the first run
   downloading the image and the models — in its GPU variant where an NVIDIA card answers
   `nvidia-smi`, else in its CPU variant. No connection is written for it: the built-in `local`
   connection reaches it, configured by the preset alone.
2. **The section.** It writes an `orchestrator` section, empty where it holds nothing yet, so the
   server does not run it again.
3. **Nothing is overwritten.** A key the settings already hold stays; the command reports what it
   wrote and, where the preset did not come up, the embed and rerank roles left with no model —
   those the ranking then names unserved.

No model is routed by it: the off-context agents and the embedding and rerank roles take their models
from the model ranking, which reads the `local` connection beside the configured ones.
