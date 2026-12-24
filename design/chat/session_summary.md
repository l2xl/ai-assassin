# Session summary

The session summary (`.session-summary`) stands above the reply editor, in the item block and in a chat
tab alike. It reads the displayed session only and shows values, no words: what a value means stays in
its title and its accessible name.

It is absent until the chat holds a message or a turn, so a fresh conversation shows nothing. Each
reading is left out while it is unavailable, and with neither the summary is gone.

- **Cost.** The USD amounts reported for the session's completed turns, summed. A turn that reported
  none leaves the total partial, which the title of the amount says.
- **Context usage.** A circular scale with the percentage of the model's context window measured last.

The cost stands left of the gauge, the pair aligned to the editor's right edge and, in a narrow panel,
kept together without clipping the gauge.
