# File measuring

**The seed keeps the full selection in two forms.** The focus and its ancestors enter as complete
query views; every descendant enters only as one `@UID — title` outline line. The selection's order
is unchanged. Only the complete seed views contribute linked design files and key sources.

Files named by the focus or any direct parent enter **whole** without spending the budget, even if
a farther ancestor also names them. Files named only by farther ancestors are measured: a file
enters whole if it fits, or as a **heavy** reference giving its path and line count.

- **What to do with a heavy file is the AI's decision, not the Orchestrator's.** The model of the
  chat reads the task and the items and decides by itself: read the file in full, read a part of
  it, search it, or leave it. The Orchestrator prepares nothing in between — no outline, no
  summary, no excerpt.
- **The reference is enough because of the files tool**, which lists a
  folder and reads a file whole or by a range of lines, on every connection and in every mode.
- **A file is counted once.** A budgeted file named by several complete seed views is weighed at
  the importance of the highest-ranked one. Whole content appears once; each complete seed view
  naming a heavy file carries its reference.
- **Scores are ranks.** On this tree the cosine of a message to all items spans 0.25–0.64 around a
  median of 0.42, and the reranker's sigmoid stays under 0.25 for the right item: both order the
  items well and neither value means anything as a threshold. Nothing cuts by a raw score.
- **Estimation** orders the items, and through them their files:
  1. *Signals*, each a ranking of the items: dense similarity of the message to the statement
     embedded with its ancestors' subjects; lexical matches of file names and identifiers; the
     reranker over the dense shortlist; the chat's own activity (items it read, edited, named).
  2. *Fusion* by reciprocal rank, each signal under a weight of the settings (1 by default).
  3. *Propagation* over the DAG — personalised PageRank seeded with the fused scores, along
     parent and shared-source edges — so an item important by position rises without matching.
  4. *Pinned first.* The focus and the complete seed items explicitly named by `@UID` stand ahead
     of the propagated order, whatever their scores.
  5. *Budget*: files eligible for measuring are tried in item rank order. A file that fits what
     remains enters whole; one that does not enters as a heavy reference, and later files are still
     tried. The prompt, item views, outline, and exempt files enter outside the budget. A token
     counts as four characters.
- **Explicit `@UID` references.** A message can name an item outside the complete seed selection,
  including an outlined descendant. Each such item is supplied as a complete view once per
  message, without bringing in its files or expanding the selection used for measuring. On
  resume these views travel in the context update.
- **A large message is measured in segments.** A message is not a statement: a pasted test run or log
  reaches tens of thousands of characters — one of 26.8k measured 10.4k tokens, at 2.6 characters to
  a token, over the 8192 of the embedding model's window — and sent whole it is refused, every
  locator of the role failing on it and every retry failing the same way, the same text being
  sent again. The dense and rerank signals therefore take the message in segments:
  1. *Cut along the structure.* Blank lines first, then lines, sentences and words, a fixed length
     only where no boundary is left; a segment is bounded in **characters** (2000), never in the
     estimated tokens, which that log shows to be off by half. A message that fits is one segment,
     unchanged.
  2. *Overlap by whole units.* A segment opens with the last whole units of the one before it, up to
     300 characters, so any run of whole units that long — an instruction among them — stands
     unsplit in at least one segment, wherever it falls.
  3. *The ends.* A message of more segments than a signal takes keeps its first and its last ones —
     the dense signal sixteen, the reranker six — where the ask stands; the middle of a paste is
     left out of the model signals alone.
  4. *The best segment.* An item scores the greatest cosine of any segment to it, and the greatest
     reranker score of any end segment: a long message ranks an item by its best-matching part, not
     by the average of everything pasted. Whether a mean of the best two would rank better is a
     question for a benchmark on the user's own messages; the maximum is the MaxP of document
     ranking, which was found to beat the first part and the sum.
  5. *One voice.* The segments of a signal become one ranking before the fusion, so a paste of forty
     segments weighs as one message, never forty signals. The lexical signal and the pinning read
     the whole message: the names in a pasted log count there at no model's cost.
- **Kept with the session.** The system prompt is composed when a session starts and stored with
  it: every round and every turn of the session sends the stored text, byte for byte, whatever
  changed on disk meanwhile. On resume, a **context update** heads the next prompt and appears as
  an expandable step of that turn. It gives the whole statement for new or edited focus or
  ancestor statements. Newly selected and retitled descendants appear only as `@UID — title`
  lines; an outline item's body-only edit adds no outline delta. The update can also bring in new
  or formerly heavy files, report new heavy references, and name externally changed files already
  supplied whole so the model can read them again. No file is taken back while the session lives;
  a new session estimates anew.
- **`for`.** A `context` call may name in `for` what the item is read for — the text its files
  are measured against; without it the turn's message stands in. The `syngate context` CLI uses
  the same selection and outline, with eligible files whole and no model service.
- **Misses.** A heavy file the session then reads is noted in the server's memory with the message
  it was measured for. The notes feed the activity signal of later measurements during the same
  run of the server and are never written to disk: a new run estimates from scratch.
