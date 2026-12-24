# Reply line

The reply line (`.chat-input`) of a block at rest holds no room. While it is empty its hint tells the
line's state:

| State | Hint |
|---|---|
| no chat shown in the block (the line hidden with it) | `Type a message to start new chat` |
| open chat, a turn running or not | `Type message · Ctrl/⌘+Enter sends` |

The line shows no wait hint and no spinner of its own while a turn runs: the spinners of the chat
log tell the progress. A hidden chat whose turn runs tells it by the state mark on its outline row.

The clear mark (`.reply-clear`, `✕`, titled `clear the message`) shows while the line of the open chat
holds text. It stands at the block's right edge level with the line's first line, in the place and
round shape of the message's extraction marks, the mention hint opening under the field's left edge so
it never meets it. It leaves the focus in the line and closes an open mention hint; the log, the
session and the item are untouched.

Activating the block by its handle opens the chat, the focus in the reply line: the log and the
controls appear. When the new conversation is chosen the tab's view is `fresh`, and the previous
conversation is filed behind `▾` with its session only by the first send (the `synthetic` socket's
`send` with `fresh`), the setup kept — leaving with `▴ done` before anything is sent leaves the
conversations as they were. A chat whose turn is running is joined instead, and a chat shown in
another block of the item is simply shown here too. An empty send is refused (`type a message
first`). The editor's send, a retry and the extraction marks still wait for the turn's end, refused
with the notice `a turn of UID is running — wait for it or stop it`.
