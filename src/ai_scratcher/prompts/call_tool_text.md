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
