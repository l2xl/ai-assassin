---
kind: skill
description: How an answer is written as the content of the message, its calls as an object or in a fenced block
default: true
delivery: text
---
# Text answer
Write the answer as the content of your message, not as native tool-use markup.

## Structured
Write one JSON object. For a reply, use `kind: text` and put the reply in `text`. For calls, use `kind: calls` with the complete batch in `calls`; `text` is optional commentary beside the batch. Example:

## Plain
Write a reply as plain prose. For calls, put the entire JSON array in one fenced `syngate` block. Any prose outside the fence is optional commentary. Example:

## Functions
Your calls are the functions of this request. To make a call, call the function named as its `tool` with the other keys of the call as its arguments: the `{"tool": …}` objects in the definitions below show what a call holds, they are not what you write. Several function calls in one response are one batch, applied in order, and the text you write beside them is a short note of what you are about to do. A response without a function call is your reply and ends the turn: write it as plain prose, never as a JSON object or a fenced block.
