# `local`

The preset of this machine: the orchestrator's embedding and rerank models, served by **one**
llama.cpp server in router mode — one container, one loopback port (18090), every model loaded
when the server starts and every request routed by the `model` it names. The router reads its
models from an INI preset of llama.cpp (`cpu.ini`, `gpu.ini`), one section per model id.

| model | serves | runs on | variant |
|---|---|---|---|
| `bge-m3` | embedding | the card | GPU |
| `bge-reranker-v2-m3` | reranking | the card | GPU |
| `embeddinggemma-300m` | embedding | the CPU | both |
| `jina-reranker-v2-multilingual` | reranking | the CPU | both |

All four are multilingual and at Q8. The CPU pair is about half the size of the bge pair and
ranks somewhat worse; it is what a machine without an NVIDIA card runs, and on a machine with one
it stands beside the bge pair as its fallback.

- **Two variants, one project.** `compose.yaml` is the CPU variant: the CPU image of llama.cpp
  and `cpu.ini`. `compose.gpu.yaml` is merged over it where an NVIDIA card answers `nvidia-smi`:
  the CUDA image, the card handed to the container, and `gpu.ini` — the bge models on the card
  beside the CPU ones. A machine without the card's container runtime never reads the GPU file,
  so the preset comes up anywhere docker runs. `assassin-models up local --cpu` serves the CPU
  variant on a machine with a card as well.
- **The connection is built in.** The `local` connection reaches the router at its port with no
  entry in the settings, as the Claude Code connector needs none: the preset's `x-assassin` block
  describes every model — what it serves, its family, tier and strengths — and the connection
  offers those the router lists now. While the router does not answer it offers nothing, and the
  model ranking passes it by. It serves no chat, so the chats' model menu never shows it.
- **Measured** on a GTX 1650: 1.6 GB of card memory for the bge pair; a query embedded in about
  40 ms, about 34 short statements embedded and 32 pairs reranked a second, the card at 98–99 %
  while it works. One CPU core runs at 100 % while the card works — the CUDA driver's thread
  waiting on it, not the model computed on the CPU. A model's first request after the server's
  start takes tens of seconds, which is why `up` ends with a real answer from every model.
