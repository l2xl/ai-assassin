# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""CLAUDE_CODE-GATEWAY: gateway configuration against an offline stand-in for Claude."""

import json
import os
import sys

import pytest

import assassin_ui
import synthetic
import wirelog

STUB = r'''
import json, os, sys
from pathlib import Path

message = json.loads(sys.stdin.readline())["message"]["content"]
argv = sys.argv[1:]
names = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN")
Path("observed.json").write_text(json.dumps({"argv": argv, "env": [os.environ.get(name) for name in names]}))
if message == "reject":
    key = os.environ.get("ANTHROPIC_API_KEY") or os.environ["ANTHROPIC_AUTH_TOKEN"]
    print(json.dumps({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "read-1", "name": "Read", "input": {}}]}}))
    print(json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "read-1", "content": "echo " + key}]}}))
    print("credential " + key, file=sys.stderr)
    print(json.dumps({"type": "result", "is_error": True, "result": "rejected " + key}))
    sys.exit(1)
print(json.dumps({"type": "result", "result": "done"}))
'''


@pytest.mark.syngate("CLAUDE_CODE-GATEWAY", "hot_reload")
def test_gateway_hot_reloads_with_exclusive_auth_and_redacts_credentials(syngate_tree, monkeypatch):
    folder, make_item = syngate_tree
    root = folder.parent
    make_item(folder, "ROOT", "Root")
    app = assassin_ui.AssassinApp(root=root)
    connector = app.connectors["claude_code"]
    stub, observed = root / "claude_stub.py", root / "observed.json"
    stub.write_text(STUB)
    connector.cli = [sys.executable, str(stub)]
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://ambient.example")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "ambient-bearer")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ambient-key")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "ambient-oauth")
    monkeypatch.setenv("GATEWAY_TOKEN", "test-gateway-bearer")
    secret = 'test-"gateway"-kéy'
    monkeypatch.setenv("OTHER_GATEWAY_KEY", secret)
    log = wirelog.store(root)

    def check(model, env, message="check"):
        with wirelog.bind(log, "ROOT/1", "ROOT/1:1"):
            if message == "reject":
                steps = []
                with pytest.raises(synthetic.connection_error, match="rejected redacted"):
                    connector.dispatch("seed", message, model="haiku", on_step=steps.append)
                assert len(steps) == 2 and steps[0] is steps[1] and steps[1]["result"] == "echo redacted"
            else:
                assert connector.dispatch("seed", message, model="haiku")[0] == "done"
        found = json.loads(observed.read_text())
        assert found["env"] == env
        argv = found["argv"]
        assert argv[argv.index("--model") + 1] == model
        assert argv[argv.index("--setting-sources") + 1] == "" and "--strict-mcp-config" in argv
        assert all(key not in arg for key in (secret, "test-gateway-bearer") for arg in argv)

    ambient = ["https://ambient.example", "ambient-bearer", "ambient-key", "ambient-oauth"]
    check("haiku", ambient)
    assert app.write_settings("claude_code", {"base_url": "https://first.example", "api_key_env": "GATEWAY_TOKEN",
                                              "auth_type": "bearer", "model_aliases": {"haiku": "gateway-haiku"}})
    check("gateway-haiku", ["https://first.example", "test-gateway-bearer", None, None])
    assert "test-gateway-bearer" in app.wire_secrets()
    assert app.write_settings("claude_code", {"base_url": "https://second.example", "api_key_env": "OTHER_GATEWAY_KEY",
                                              "auth_type": "api_key", "model_aliases": {"sonnet": "gateway-sonnet"}})
    check("haiku", ["https://second.example", None, secret, None], "reject")
    assert secret in app.wire_secrets() and "test-gateway-bearer" not in app.wire_secrets()
    payloads = [log.payload(entry) for entry in log.entries("ROOT/1")]
    assert any("rejected redacted" in line for payload in payloads if isinstance(payload, list) for line in payload)
    assert any(payload.get("stderr") == ["credential redacted"] for payload in payloads if isinstance(payload, dict))
    for key in (secret, "test-gateway-bearer"):
        assert key not in repr(payloads) and json.dumps(key)[1:-1] not in repr(payloads)
        assert key not in app.settings_file.read_text()
    assert os.environ["ANTHROPIC_AUTH_TOKEN"] == ambient[1] and os.environ["ANTHROPIC_API_KEY"] == ambient[2]

    observed.unlink()
    monkeypatch.delenv("OTHER_GATEWAY_KEY")
    with pytest.raises(synthetic.connection_error, match="OTHER_GATEWAY_KEY"):
        connector.dispatch("seed", "check", model="haiku")
    assert not observed.exists()
    app.settings_file.unlink()
    check("haiku", ambient)


@pytest.mark.syngate("CLAUDE_CODE-GATEWAY", "literal_key")
def test_gateway_literal_api_key_is_exclusive_redacted_and_validated(syngate_tree, monkeypatch):
    folder, make_item = syngate_tree
    root = folder.parent
    make_item(folder, "ROOT", "Root")
    app = assassin_ui.AssassinApp(root=root)
    connector = app.connectors["claude_code"]
    stub, observed = root / "claude_stub.py", root / "observed.json"
    stub.write_text(STUB)
    connector.cli = [sys.executable, str(stub)]
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "ambient-bearer")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "ambient-key")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "ambient-oauth")
    monkeypatch.setenv("ENV_WINS_KEY", "env-wins")
    literal = 'literal-"key"-kéy'
    log = wirelog.store(root)
    assert app.write_settings("claude_code", {"api_key": literal, "auth_type": "api_key"})
    assert literal in app.wire_secrets()
    with wirelog.bind(log, "ROOT/1", "ROOT/1:1"):
        with pytest.raises(synthetic.connection_error, match="rejected redacted"):
            connector.dispatch("seed", "reject", model="haiku")
    assert json.loads(observed.read_text())["env"] == [None, None, literal, None]
    payloads = [log.payload(entry) for entry in log.entries("ROOT/1")]
    assert literal not in repr(payloads) and json.dumps(literal)[1:-1] not in repr(payloads)
    assert app.write_settings("claude_code", {"api_key": literal, "api_key_env": "ENV_WINS_KEY", "auth_type": "api_key"})
    assert connector.dispatch("seed", "check", model="haiku")[0] == "done"
    assert json.loads(observed.read_text())["env"] == [None, None, "env-wins", None]
    for bad in ("", "   ", 5, ["x"]):
        observed.unlink(missing_ok=True)
        assert app.write_settings("claude_code", {"api_key": bad})
        with pytest.raises(synthetic.connection_error, match="api_key"):
            connector.dispatch("seed", "check", model="haiku")
        assert not observed.exists()
