# Claude Code gateway settings

To route the built-in Claude Code connector through an Anthropic-compatible gateway, add a
top-level `claude_code` block to the project's `assassin_settings.json`:

```json
{
  "claude_code": {
    "base_url": "https://gateway.example",
    "api_key_env": "CLAUDE_GATEWAY_KEY",
    "auth_type": "bearer",
    "model_aliases": {"haiku": "gateway-haiku-model-id"}
  }
}
```

Export `CLAUDE_GATEWAY_KEY` in the server's environment. Put only the variable name in JSON, not
the credential. Use a trusted gateway: it receives the prompts and the selected credential.
The server reads the block before each CLI launch, including calls that resume a session, so a
settings edit takes effect on the next call without restarting the server or changing a running
call. Exporting a variable in a separate shell does not change an already-running server's environment.

- `base_url` overrides the child's `ANTHROPIC_BASE_URL`. If omitted, the environment is left as it was.
- `api_key_env` names the server environment variable supplying the credential. An unset, empty,
  or whitespace-only value fails before launch, even when another credential is available.
- `api_key` gives the credential literally, for setups where an environment variable is impractical;
  it is stored in plain text in `assassin_settings.json`, so prefer `api_key_env`. A non-string or
  blank value fails before launch. If both are given, `api_key_env` is used.
- With either, `auth_type` selects `bearer` (the default, `ANTHROPIC_AUTH_TOKEN`) or `api_key`
  (`ANTHROPIC_API_KEY`, for `x-api-key`). The explicit credential replaces inherited values of both
  auth variables and `CLAUDE_CODE_OAUTH_TOKEN` in the child. Without either, authentication
  is unchanged.
- `model_aliases` replaces `--model` for matching aliases only. The model picker, chat setup, and
  effort selection still use the connector's regular aliases.

Without a block the connector behaves as before. Configuration isolation stays on; the connector
does not load user, project, or local Claude settings or import their `apiKeyHelper`. It supplies
the credential through the child's environment, not through argv, and redacts it from connector
diagnostics and the wire log, including CLI output that echoes it.

## Live native-library checks

The four live checks in `tests/test_synthetic_library.py` are off by default, even when the `claude`
CLI is installed. To run them, install the CLI, export any configured credential in the test
process's environment, and opt in explicitly:

```sh
ASSASSIN_TEST_LIVE_CLAUDE=1 python -m pytest -q tests/test_synthetic_library.py
```

The tests launch in scratch directories but use the checkout's `assassin_settings.json`, including
any `haiku` alias. Without a `claude_code` block they use the connector's normal environment and
login. A session-scoped preflight makes one minimal provider turn before the live checks. A launch,
credential, or provider failure there is a pytest setup error labeled `Claude Code connectivity
preflight failed`, not a skill or tool assertion failure.

Without opt-in (or without the CLI), pytest skips the live checks. Their Syngate bindings do not
pass: a setup skip produces no result for the binding. The offline gate and preflight coverage runs
without opt-in, the CLI, or credentials.
