---
kind: tool
description: <What the call does and the main condition for choosing it>
calls:
  <call_name>:
    description: <What this one call does, in a sentence: the text of its function on an OpenAI connection>
    required: [<required_string_field>]
    describe:
      <field>: <What the field holds and its format: the text of its parameter, the schema's `description`>
---
# <Tool name>
Use `<call_name>` to <observable effect>. Prefer <dedicated alternative> when <overlapping case>.

- **Inputs:** Describe formats, units, meaningful defaults, and constraints that the schema does not explain. In `calls`, declare optional fields under `optional` with supported JSON Schema properties. Omit that key if there are none. Every call has a `description` and every field a `describe` text: an OpenAI connection declares the call as a function from them and the tool body is not read there as its schema.
- **Execution:** State what the harness reads or changes, where it runs, and which permission or prerequisite applies. Distinguish enforced restrictions from advice.
- **Result:** Say what comes back and when. Explain how to handle a refusal, empty result, partial result, or timeout where applicable. Specify when a retry is safe.
- **Example:** Show one small, valid call object with a realistic, low-impact input and explain what it returns. Leave carrier and batch syntax to the shared call instructions.
