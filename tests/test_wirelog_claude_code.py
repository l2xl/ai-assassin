# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""SYNTHETIC-WIRE-CLAUDE-CODE: the wire log of a call of the `claude` CLI -- argv, prompt, stdin message, raw output lines, exit status and stderr tail."""

import json
import sys

import pytest

import synthetic
import wirelog

STUB = r'''
import json, sys
message = json.loads(sys.stdin.readline())
text = message["message"]["content"]
print("not json noise")
print(json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": "thinking aloud"}]}}))
for n in range(50):
    print(f"warning {n}", file=sys.stderr)
if text == "crash":
    sys.exit(3)
print(json.dumps({"type": "result", "result": "done", "session_id": "s-1"}))
'''


@pytest.mark.syngate("SYNTHETIC-WIRE-CLAUDE-CODE")
def test_a_claude_call_is_recorded_with_its_argv_prompt_stdin_raw_output_lines_exit_status_and_stderr_tail(tmp_path):
    stub = tmp_path / "claude_stub.py"
    stub.write_text(STUB)
    connector = synthetic.claude_code_connector(cli=(sys.executable, str(stub)), cwd=tmp_path, transcripts_dir=tmp_path)
    log = wirelog.store(tmp_path / "wire", limit=1 << 20)
    with wirelog.bind(log, "ITEM/1", "ITEM/1:1"):
        answer, session = connector.dispatch("The seed.\n", "Hello", model="sonnet")
    assert (answer, session) == ("thinking aloud", "s-1")  # the exchange itself is unchanged by its recording
    entries = log.entries("ITEM/1")
    assert [entry["kind"] for entry in entries][0] == "request" and entries[-1]["kind"] == "response"
    request = entries[0]
    assert (request["origin"], request["target"]) == ("connection claude_code", "cli claude")
    sent = log.payload(request)
    assert sent["argv"][:3] == [sys.executable, str(stub), "-p"] and sent["argv"][sent["argv"].index("--model") + 1] == "sonnet"
    assert sent["system_prompt"] == "The seed.\n"
    assert sent["stdin"] == {"type": "user", "message": {"role": "user", "content": "Hello"}}
    chunks = [entry for entry in entries if entry["kind"] == "chunk"]
    lines = [line for entry in chunks for line in log.payload(entry)]
    assert lines[0] == "not json noise" and json.loads(lines[1])["type"] == "assistant" and json.loads(lines[-1])["type"] == "result"
    assert len(lines) == 3 and all(entry["answers"] == request["n"] for entry in chunks)
    response = log.payload(entries[-1])
    assert entries[-1]["answers"] == request["n"] and response["exit"] == 0
    assert response["stderr"] == [f"warning {n}" for n in range(10, 50)]  # the last 40 lines
    assert not [entry for entry in entries if entry["kind"] == "failure"]

    with wirelog.bind(log, "ITEM/1", "ITEM/1:2"), pytest.raises(synthetic.connection_error):
        connector.dispatch("", "crash")
    crashed = log.entries("ITEM/1", after=entries[-1]["n"])
    assert [entry["kind"] for entry in crashed if entry["kind"] != "chunk"] == ["request", "response", "failure"]
    assert log.payload(crashed[-2])["exit"] == 3 and crashed[-1]["stage"] == "cli claude" and crashed[-1]["answers"] == crashed[0]["n"]
    assert log.payload(crashed[-1])["received"]["stderr"][-1] == "warning 49" and all(entry["turn"] == "ITEM/1:2" for entry in crashed)

    assert connector.dispatch("", "unbound")[0] == "thinking aloud"  # no binding, nothing recorded
    assert log.last("ITEM/1") == crashed[-1]["n"]
