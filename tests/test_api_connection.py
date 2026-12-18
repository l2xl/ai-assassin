# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The OpenAI-compatible API connections: settings, offer, trust, models queried and loaded, request, session, answer schema,
streaming, stop and errors -- [OPEN-AI-API].

Every dispatch goes to a fake OpenAI-compatible server on loopback, speaking the chat completions stream and, for the queried models,
the model listing and load endpoint of a llama.cpp router."""

import http.server
import json
import select
import shutil
import socket
import ssl
import subprocess
import threading
import time

import pytest

import api_connection
import syngatelib
import synthetic
import wirelog
from test_assassin_ui import app, call, server  # noqa: F401 -- the server fixtures of the page tests


# The media a model declaring none reports: the image types as input, no output.
IMAGE_MEDIA = {"input": ["image/png", "image/jpeg", "image/gif", "image/webp"], "output": []}
# The efforts a model offers where nothing declares its own.
EFFORTS = ["low", "medium", "high", "xhigh", "max"]


def chunk(content=None, reasoning=None, usage=None):
    """One `data:` payload of the stream: a delta of content and/or reasoning, or the closing usage chunk."""
    delta = {**({"content": content} if content is not None else {}), **({"reasoning_content": reasoning} if reasoning is not None else {})}
    return {"id": "chatcmpl-1", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": delta}] if delta else [],
            **({"usage": usage} if usage else {})}


class fake_api:
    """A loopback OpenAI-compatible server: every request is recorded with its method, path, headers and body. A chat POST is answered
    by the next of `answers`, else by `answer` -- a list of chunks streamed as server-sent events closed by `[DONE]`, or (status, body)
    for an error -- after `delay` seconds; `stall` holds it unanswered, as a llama.cpp server reading a prompt does, until it is set or
    the client closes the connection, and `hold` keeps the stream open until it is set; `closed` tells a client gone. `GET …/models`
    answers `listing` (404 while it is None), `POST /models/load` succeeds. With `context`, an `ssl.SSLContext`, it speaks HTTPS."""

    def __init__(self, context=None):
        self.requests, self.answer, self.answers, self.hold, self.closed = [], [chunk(content="Hello.")], [], None, threading.Event()
        self.listing, self.delay, self.stall = None, 0, None
        fake = self

        class handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, text, kind="application/json"):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(text.encode())))
                self.end_headers()
                self.wfile.write(text.encode())

            def do_GET(self):
                fake.requests.append({"method": "GET", "path": self.path, "authorization": self.headers.get("Authorization"), "body": None})
                if self.path.endswith("/models") and fake.listing is not None:
                    return self.reply(200, json.dumps(fake.listing))
                self.reply(404, '{"error": {"message": "File Not Found"}}')

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.requests.append({"method": "POST", "path": self.path, "authorization": self.headers.get("Authorization"), "body": body})
                if self.path == "/models/load":
                    return self.reply(200, '{"success": true}')
                answer = fake.answers.pop(0) if fake.answers else fake.answer
                time.sleep(fake.delay)
                while fake.stall is not None and not fake.stall.wait(0.05):
                    if select.select([self.connection], [], [], 0)[0]:
                        try:  # the request is read whole: anything readable now is the client going away
                            left = self.connection.recv(1) if isinstance(self.connection, ssl.SSLSocket) else self.connection.recv(1, socket.MSG_PEEK)
                        except (OSError, ValueError):
                            left = b""
                        if not left:
                            fake.closed.set()
                            return
                if isinstance(answer, tuple):
                    return self.reply(*answer)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    for event in answer:
                        self.wfile.write((event if isinstance(event, str) else f"data: {json.dumps(event)}\n\n").encode())
                        self.wfile.flush()
                    while fake.hold is not None and not fake.hold.wait(0.05):
                        self.wfile.write(b": keep-alive\n\n")
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                except (BrokenPipeError, ConnectionResetError):
                    fake.closed.set()

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        if context is not None:
            self.httpd.socket = context.wrap_socket(self.httpd.socket, server_side=True)
        self.url = f"{'https' if context else 'http'}://127.0.0.1:{self.httpd.server_address[1]}/v1"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def chats(self):
        return [request for request in self.requests if request["path"].endswith("/chat/completions")]


@pytest.fixture
def fake():
    """A fake OpenAI-compatible server on loopback."""
    server = fake_api()
    yield server
    server.httpd.shutdown()


@pytest.fixture
def connection(fake, tmp_path, monkeypatch):
    """(fake server, connection `gpt` set up against it with its sessions under tmp_path, the settings entry it reads)."""
    monkeypatch.delenv("TEST_API_KEY", raising=False)
    entry = {"label": "MixRoute", "api_key": "sk-test", "base_url": fake.url, "models": ["gpt-5.5"]}
    return fake, api_connection.api_connection("gpt", cwd=tmp_path, config=lambda: entry, sessions_dir=tmp_path / "sessions"), entry


def write_settings(app, connections):
    (app.root / "assassin_settings.json").write_text(json.dumps({"connections": connections}))


def offered(base, app):
    return call(base, app, "/api/tree")[1]["connectors"]


def until(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


@pytest.mark.syngate("OPEN-AI-API-SETTINGS")
def test_the_connections_section_of_the_server_settings_sets_up_each_connection_by_its_id_at_every_use(server, fake, monkeypatch, tmp_path):
    base, app = server
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("TEST_API_KEY", "sk-env")
    write_settings(app, {"mix": {"label": "MixRoute", "api_key": "sk-file", "base_url": fake.url, "default_model": "glm-5.3", "default_effort": "high",
                                 "models": ["gpt-5.5", {"id": "glm-5.3", "name": "GLM 5.3", "efforts": []}, {"id": "kimi-k3", "efforts": ["high"]}]},
                         "from_env": {"base_url": fake.url, "api_key_env": "TEST_API_KEY", "efforts": ["low"], "models": ["qwen"]}})
    connectors = offered(base, app)
    assert connectors["mix"]["models"] == [{"id": "gpt-5.5", "name": "gpt-5.5", "efforts": EFFORTS, "media": IMAGE_MEDIA},
                                           {"id": "glm-5.3", "name": "GLM 5.3", "efforts": [], "media": IMAGE_MEDIA},
                                           {"id": "kimi-k3", "name": "kimi-k3", "efforts": ["high"], "media": IMAGE_MEDIA}]
    assert connectors["mix"]["default"] == {"model": "glm-5.3", "effort": None} and connectors["mix"]["label"] == "MixRoute"
    assert connectors["from_env"]["models"] == [{"id": "qwen", "name": "qwen", "efforts": ["low"], "media": IMAGE_MEDIA}] and connectors["from_env"]["label"] == "from_env"
    assert connectors["from_env"]["default"] == {"model": "qwen", "effort": "low"}
    app.connectors["mix"].dispatch("seed", "Hi.", model="gpt-5.5")
    assert fake.requests[-1]["authorization"] == "Bearer sk-file" and fake.requests[-1]["path"] == "/v1/chat/completions"
    app.connectors["from_env"].dispatch("seed", "Hi.", model="qwen")
    assert fake.requests[-1]["authorization"] == "Bearer sk-env" and fake.requests[-1]["body"]["model"] == "qwen"
    assert len(list((tmp_path / "state" / "ai-assassin" / "mix").glob("*.json"))) == 1
    assert len(list((tmp_path / "state" / "ai-assassin" / "from_env").glob("*.json"))) == 1
    write_settings(app, {"mix": {"api_key": "sk-other", "base_url": fake.url, "models": ["gpt-5.5", "o5"], "default_model": "o5"}})
    assert app.connectors["mix"].settings()["default"] == {"model": "o5", "effort": "medium"}
    app.connectors["mix"].dispatch("seed", "Hi.", model="o5")
    assert fake.requests[-1]["authorization"] == "Bearer sk-other"


@pytest.mark.syngate("OPEN-AI-API-OFFER")
def test_the_page_offers_every_configured_connection_with_a_model_and_its_declared_key(server, fake, monkeypatch):
    base, app = server
    monkeypatch.delenv("TEST_API_KEY", raising=False)
    assert list(offered(base, app)) == ["claude_code"]
    write_settings(app, {"keyless": {"base_url": fake.url, "models": ["m"]},
                         "unset": {"base_url": fake.url, "api_key": "", "models": ["m"]},
                         "from_env": {"base_url": fake.url, "api_key_env": "TEST_API_KEY", "models": ["m"]},
                         "modelless": {"base_url": fake.url, "models": []},
                         "nowhere": {"models": ["m"]},
                         "keyed": {"base_url": fake.url, "api_key": "sk-file", "models": ["m"]}})
    connectors = offered(base, app)
    assert list(connectors) == ["claude_code", "keyless", "keyed"]
    assert [mode["id"] for mode in connectors["keyed"]["modes"]] == ["tree", "patch", "bash"] and connectors["keyed"]["library"] == "text"
    monkeypatch.setenv("TEST_API_KEY", "sk-env")
    assert list(offered(base, app)) == ["claude_code", "keyless", "from_env", "keyed"]
    fake.listing = {"object": "list", "data": []}
    write_settings(app, {"queried": {"base_url": fake.url, "models": "query"}})
    assert list(offered(base, app)) == ["claude_code"]
    write_settings(app, {})
    assert list(offered(base, app)) == ["claude_code"]


@pytest.mark.syngate("OPEN-AI-API-TRUST")
def test_the_certificates_named_by_ca_are_trusted_besides_the_systems_so_a_self_signed_server_is_reached(tmp_path):
    if shutil.which("openssl") is None:
        pytest.skip("no openssl to make a certificate")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj", "/CN=127.0.0.1",
                    "-addext", "subjectAltName=IP:127.0.0.1", "-keyout", str(tmp_path / "key.pem"), "-out", str(tmp_path / "cert.pem")],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    fake = fake_api(context)
    try:
        entry = {"base_url": fake.url, "models": ["m"]}
        connection = api_connection.api_connection("tls", cwd=tmp_path, config=lambda: entry, sessions_dir=tmp_path / "sessions")
        with pytest.raises(synthetic.connection_error, match="CERTIFICATE_VERIFY_FAILED|certificate verify failed"):
            connection.dispatch("seed", "Hi.", model="m")
        entry["ca"] = "cert.pem"
        assert connection.dispatch("seed", "Hi.", model="m")[0] == "Hello."
        entry["ca"] = [str(tmp_path / "cert.pem")]
        assert connection.dispatch("seed", "Hi.", model="m")[0] == "Hello."
        fake.listing = {"data": [{"id": "q"}]}
        entry["models"] = "query"
        assert [model["id"] for model in connection.settings()["models"]] == ["q"]
    finally:
        fake.httpd.shutdown()


@pytest.mark.syngate("OPEN-AI-API-MODELS")
def test_the_model_id_goes_unchanged_and_the_effort_only_with_a_model_listing_it(connection, syngate_tree):
    fake, connector, entry = connection
    entry["models"] = ["claude-opus-5-5", {"id": "deepseek-v4-pro", "efforts": []}]
    connector.dispatch("seed", "Hi.", model="claude-opus-5-5", effort="high")
    assert fake.requests[-1]["body"]["model"] == "claude-opus-5-5" and fake.requests[-1]["body"]["reasoning_effort"] == "high"
    connector.dispatch("seed", "Hi.", model="deepseek-v4-pro", effort="high")
    assert fake.requests[-1]["body"]["model"] == "deepseek-v4-pro" and "reasoning_effort" not in fake.requests[-1]["body"]
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    synthetic.query({"gpt": connector}, items, "ROOT", "Hi.", "gpt", "deepseek-v4-pro", None)
    assert "reasoning_effort" not in fake.requests[-1]["body"]
    with pytest.raises(synthetic.query_error):
        synthetic.query({"gpt": connector}, items, "ROOT", "Hi.", "gpt", "gpt-5.5", "low")


@pytest.mark.syngate("OPEN-AI-API-EFFORTS")
def test_a_configured_model_offers_its_own_efforts_else_the_connections_else_the_five_and_none_for_a_null_declaration(connection):
    fake, connector, entry = connection
    entry["models"] = ["bare", {"id": "own", "efforts": ["high"]}, {"id": "off", "efforts": None}, {"id": "odd", "efforts": "high"}]

    def offered():
        return {model["id"]: model["efforts"] for model in connector.settings()["models"]}

    def sent(model, effort):
        connector.dispatch("seed", "Hi.", model=model, effort=effort)
        return fake.chats()[-1]["body"]
    assert offered() == {"bare": EFFORTS, "own": ["high"], "off": [], "odd": EFFORTS}
    assert connector.settings()["default"] == {"model": "bare", "effort": "medium"}
    for effort in EFFORTS:
        assert sent("bare", effort)["reasoning_effort"] == effort
    assert "reasoning_effort" not in sent("off", "high")
    entry["efforts"] = None
    assert offered() == {"bare": [], "own": ["high"], "off": [], "odd": []} and connector.settings()["efforts"] == ["high"]
    assert connector.settings()["default"] == {"model": "bare", "effort": None}
    assert "reasoning_effort" not in sent("bare", "high") and sent("own", "high")["reasoning_effort"] == "high"
    entry["efforts"] = ["low", "max"]
    assert offered() == {"bare": ["low", "max"], "own": ["high"], "off": [], "odd": ["low", "max"]}
    assert sent("bare", "max")["reasoning_effort"] == "max"


@pytest.mark.syngate("OPEN-AI-API-BUDGET")
def test_the_budget_the_table_gives_the_chosen_effort_goes_as_reasoning_budget_tokens_beside_it_and_none_for_an_effort_it_does_not_name(connection):
    fake, connector, entry = connection
    efforts = ["low", "medium", "high", "xhigh", "max"]
    entry["models"] = [{"id": "thinker", "efforts": efforts}, {"id": "plain", "efforts": []}, "bare"]

    def sent(model, effort):
        connector.dispatch("seed", "Hi.", model=model, effort=effort)
        return fake.chats()[-1]["body"]
    assert "reasoning_budget_tokens" not in sent("thinker", "high")
    reported = connector.settings()
    entry["reasoning_budgets"] = {"low": 1024, "medium": 2048, "high": 4096}
    assert connector.settings() == reported
    body = sent("thinker", "high")
    assert body["reasoning_effort"] == "high" and body["reasoning_budget_tokens"] == 4096
    assert sent("thinker", "low")["reasoning_budget_tokens"] == 1024 and sent("bare", "medium")["reasoning_budget_tokens"] == 2048
    body = sent("thinker", "xhigh")
    assert body["reasoning_effort"] == "xhigh" and "reasoning_budget_tokens" not in body
    body = sent("thinker", None)
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    body = sent("plain", "high")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    entry["reasoning_budgets"] = {"low": 0, "medium": -5, "high": "4096", "xhigh": True, "max": 1.5}
    for effort in efforts:
        body = sent("thinker", effort)
        assert body["reasoning_effort"] == effort and "reasoning_budget_tokens" not in body
    entry["reasoning_budgets"] = {"low": 512, "medium": 0}
    assert sent("thinker", "low")["reasoning_budget_tokens"] == 512 and "reasoning_budget_tokens" not in sent("thinker", "medium")
    entry["reasoning_budgets"] = [1024, 2048]
    assert "reasoning_budget_tokens" not in sent("thinker", "low")
    entry.update(models="query", reasoning_budgets={"high": 4096})
    fake.listing = {"data": [{"id": "Qwen-A"}]}
    body = sent("Qwen-A", "high")
    assert body["reasoning_effort"] == "high" and body["reasoning_budget_tokens"] == 4096
    body = sent("Qwen-A", "low")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body


@pytest.mark.syngate("OPEN-AI-API-BUDGET-QUERY")
def test_queried_models_offer_advertised_efforts_in_order_and_use_fallbacks_only_without_a_declaration(connection, syngate_tree):
    fake, connector, entry = connection
    router = [{"id": "Qwen-A", "object": "model", "owned_by": "llamacpp", "status": {"value": "loaded"}},
              {"id": "Qwen-B", "object": "model", "status": {"value": "unloaded"}}]
    default = EFFORTS
    budgets = {"low": 1024, "medium": 2048, "high": 4096, "xhigh": 8192, "max": 16384}

    def serve(listing, table=None):
        fake.listing = {"data": listing}
        connector.forget_listing()
        entry.pop("reasoning_budgets", None)
        entry.pop("efforts", None)
        entry.update(models="query", **({"reasoning_budgets": table} if table is not None else {}))

    def offered():
        return {model["id"]: model["efforts"] for model in connector.settings()["models"]}

    def sent(model, effort):
        connector.dispatch("seed", "Hi.", model=model, effort=effort)
        return fake.chats()[-1]["body"]
    serve(router)
    assert offered() == {"Qwen-A": default, "Qwen-B": default} and connector.settings()["efforts"] == default
    assert connector.settings()["default"] == {"model": "Qwen-A", "effort": "medium"}
    for effort, tokens in budgets.items():
        body = sent("Qwen-B", effort)
        assert body["reasoning_effort"] == effort and body["reasoning_budget_tokens"] == tokens
    entry["efforts"] = ["high"]
    assert offered() == {"Qwen-A": ["high"], "Qwen-B": ["high"]} and sent("Qwen-A", "high")["reasoning_budget_tokens"] == 4096
    body = sent("Qwen-A", "max")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    serve([{"id": "qwen", "object": "model", "owned_by": "llamacpp"}])
    assert offered() == {"qwen": default} and "state" not in connector.settings()["models"][0]
    assert sent("qwen", "high")["reasoning_budget_tokens"] == 4096
    serve(router, {"high": 8192, "max": 16384, "low": 0})
    assert offered() == {"Qwen-A": ["high", "max"], "Qwen-B": ["high", "max"]}
    body = sent("Qwen-A", "high")
    assert body["reasoning_effort"] == "high" and body["reasoning_budget_tokens"] == 8192
    assert sent("Qwen-B", "max")["reasoning_budget_tokens"] == 16384
    body = sent("Qwen-A", "low")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    entry["reasoning_budgets"] = {}
    assert offered() == {"Qwen-A": [], "Qwen-B": []}
    body = sent("Qwen-A", "high")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    entry["reasoning_budgets"] = [1024, 2048]
    assert offered() == {"Qwen-A": default, "Qwen-B": default}
    serve([{"id": "gpt-5.5", "object": "model", "owned_by": "openai"}])
    assert offered() == {"gpt-5.5": default}
    body = sent("gpt-5.5", "max")
    assert body["reasoning_effort"] == "max" and "reasoning_budget_tokens" not in body
    entry["efforts"] = ["low", "high"]
    assert offered() == {"gpt-5.5": ["low", "high"]} and "reasoning_budget_tokens" not in sent("gpt-5.5", "high")
    entry["efforts"] = None
    assert offered() == {"gpt-5.5": []}
    body = sent("gpt-5.5", "high")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    del entry["efforts"]
    entry["reasoning_budgets"] = {"high": 4096, "low": 1024, "medium": 0}
    assert offered() == {"gpt-5.5": ["high", "low"]} and connector.settings()["efforts"] == ["high", "low"]
    body = sent("gpt-5.5", "high")
    assert body["reasoning_effort"] == "high" and body["reasoning_budget_tokens"] == 4096
    assert sent("gpt-5.5", "low")["reasoning_budget_tokens"] == 1024
    body = sent("gpt-5.5", "medium")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body

    plusvibe = [{"id": "native", "reasoning_effort": {"mode": "native", "values": ["high", "low", "medium", "xhigh"]}},
                {"id": "binary", "reasoning_effort": {"mode": "binary", "values": ["none", "high"]}},
                {"id": "ignored", "reasoning_effort": {"mode": "ignored", "values": ["high"]}},
                {"id": "empty", "reasoning_effort": {"mode": "native", "values": []}}, {"id": "undeclared"}]
    expected = {"native": ["high", "low", "medium", "xhigh"], "binary": ["none", "high"], "ignored": [], "empty": []}
    serve(plusvibe)
    assert offered() == {**expected, "undeclared": default}
    syngate_dir, make_item = syngate_tree
    make_item(syngate_dir, "ROOT", "Root.\n", parents=())
    items, _ = syngatelib.load_tree(syngate_dir)
    synthetic.query({"gpt": connector}, items, "ROOT", "Hi.", "gpt", "binary", "none")
    body = fake.chats()[-1]["body"]
    assert body["reasoning_effort"] == "none" and "reasoning_budget_tokens" not in body
    body = sent("binary", None)
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    assert sent("native", "xhigh")["reasoning_effort"] == "xhigh"
    entry["efforts"] = None
    assert offered() == {model: [] for model in [*expected, "undeclared"]}
    body = sent("native", "xhigh")
    assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body
    del entry["efforts"]

    entry["reasoning_budgets"] = {"high": 8192, "max": 16384}
    assert offered() == {**expected, "undeclared": ["high", "max"]}
    body = sent("native", "high")
    assert body["reasoning_effort"] == "high" and body["reasoning_budget_tokens"] == 8192
    for model, effort in (("ignored", "high"), ("empty", "high"), ("binary", "max")):
        body = sent(model, effort)
        assert "reasoning_effort" not in body and "reasoning_budget_tokens" not in body

    serve([{**plusvibe[0], "owned_by": "llamacpp"}, plusvibe[2], plusvibe[-1]])
    assert offered() == {"native": expected["native"], "ignored": [], "undeclared": default}
    assert "reasoning_budget_tokens" not in sent("native", "high")
    assert sent("undeclared", "high")["reasoning_budget_tokens"] == 4096


@pytest.mark.syngate("OPEN-AI-API-QUERY")
def test_the_query_setting_offers_the_servers_model_listing_with_its_load_states_and_a_routers_models_their_default_efforts(connection):
    fake, connector, entry = connection
    entry.update(models="query")
    fake.listing = {"object": "list", "data": [{"id": "Qwen-A", "object": "model", "status": {"value": "loaded"}},
                                               {"id": "Qwen-B", "object": "model", "status": {"value": "unloaded", "args": []}}]}
    settings = connector.settings()
    assert settings["models"] == [{"id": "Qwen-A", "name": "Qwen-A", "efforts": EFFORTS, "state": "loaded", "media": IMAGE_MEDIA},
                                  {"id": "Qwen-B", "name": "Qwen-B", "efforts": EFFORTS, "state": "unloaded", "media": IMAGE_MEDIA}]
    assert settings["default"] == {"model": "Qwen-A", "effort": "medium"} and connector.available()
    listed = [request for request in fake.requests if request["method"] == "GET"]
    assert listed[-1]["path"] == "/v1/models" and listed[-1]["authorization"] == "Bearer sk-test"
    connector.dispatch("seed", "Hi.", model="Qwen-B", effort="high")
    assert fake.chats()[-1]["body"]["model"] == "Qwen-B" and fake.chats()[-1]["body"]["reasoning_effort"] == "high"
    gone = api_connection.api_connection("gone", config=lambda: {"base_url": fake.url, "models": "query"})
    fake.listing = None
    assert gone.settings()["models"] == [] and not gone.available()
    fake.listing = {"data": [{"id": "gpt-5.5", "object": "model", "owned_by": "openai"}]}
    plain = api_connection.api_connection("plain", config=lambda: {"base_url": fake.url, "models": "query"})
    assert plain.settings()["models"] == [{"id": "gpt-5.5", "name": "gpt-5.5", "efforts": EFFORTS, "media": IMAGE_MEDIA}]


@pytest.mark.syngate("OPEN-AI-API-QUERY-OUTPUT")
def test_queried_output_budget_uses_the_connection_override_then_the_selected_models_limit_then_the_default(connection, monkeypatch):
    fake, connector, entry = connection
    entry["models"] = "query"
    invalid = (None, 0, -1, True, 4096.0, "4096")
    fake.listing = {"data": [{"id": "binary", "max_output_tokens": 4096, "reasoning_effort": {"mode": "binary", "values": ["none", "high"]}},
                             {"id": "larger", "max_output_tokens": 8192}, {"id": "missing"},
                             *({"id": f"invalid-{index}", "max_output_tokens": limit} for index, limit in enumerate(invalid))]}
    monkeypatch.setattr(api_connection, "LISTING_TTL", float("inf"))

    def sent(model, effort=None):
        connector.dispatch("seed", "Hi.", model=model, effort=effort)
        return fake.chats()[-1]["body"]

    settings = connector.settings()
    assert settings["default"]["model"] == "binary"
    assert sent("binary")["max_tokens"] == 4096
    assert sent("larger")["max_tokens"] == 8192
    assert sent("missing")["max_tokens"] == 32000
    for index, limit in enumerate(invalid):
        entry["max_tokens"] = limit
        assert sent("binary")["max_tokens"] == 4096
        assert sent(f"invalid-{index}")["max_tokens"] == 32000
    entry["max_tokens"] = 16384
    assert sent("binary")["max_tokens"] == sent("missing")["max_tokens"] == 16384
    del entry["max_tokens"]
    assert sum(request["path"] == "/v1/models" for request in fake.requests) == 1

    fake.listing = None
    monkeypatch.setattr(api_connection, "LISTING_TTL", 0.0)
    body = sent("binary", "none")
    assert body["max_tokens"] == 4096 and body["reasoning_effort"] == "none"
    fake.listing = {"data": [{"id": "binary", "max_output_tokens": 2048, "reasoning_effort": {"mode": "ignored", "values": ["none"]}}]}
    body = sent("binary", "none")
    assert body["max_tokens"] == 2048 and "reasoning_effort" not in body


@pytest.mark.syngate("OPEN-AI-API-QUERY-KEPT")
def test_a_failing_listing_keeps_offering_the_last_one_and_asks_again_at_the_next_call(connection, monkeypatch):
    fake, connector, entry = connection
    entry.update(models="query")
    fake.listing = {"data": [{"id": "gpt-6.2-sol", "object": "model", "owned_by": "openai"}]}
    assert connector.models == ("gpt-6.2-sol",)
    monkeypatch.setattr(api_connection, "LISTING_TTL", 0.0)  # every call asks the server
    fake.listing = None  # the listing now fails
    asked = len([request for request in fake.requests if request["method"] == "GET"])
    assert connector.models == ("gpt-6.2-sol",) and connector.available()  # the model a turn chose stays known
    assert connector.models == ("gpt-6.2-sol",)
    assert len([request for request in fake.requests if request["method"] == "GET"]) == asked + 3  # the failure is not kept: each of the three calls asked again
    fake.listing = {"data": [{"id": "gpt-6.2-astra", "object": "model"}]}
    assert connector.models == ("gpt-6.2-astra",)  # a listing given replaces the kept one
    fresh = api_connection.api_connection("fresh", config=lambda: {"base_url": fake.url, "models": "query"})
    fake.listing = None
    assert fresh.models == () and not fresh.available()  # no listing given yet: no model


@pytest.mark.syngate("AI_CONNECTION-MODEL-STRENGTHS")
def test_the_settings_report_the_strengths_line_of_each_model_configured_with_one(connection):
    fake, connector, entry = connection
    entry["models"] = ["gpt-5.5", {"id": "deep", "name": "Deep", "strengths": "  hard design,\n long refactors  "}, {"id": "blank", "strengths": " "},
                       {"id": "odd", "strengths": 7}]
    models = {model["id"]: model for model in connector.settings()["models"]}
    assert models["deep"] == {"id": "deep", "name": "Deep", "efforts": EFFORTS, "strengths": "hard design, long refactors",
                              "media": IMAGE_MEDIA}
    assert all("strengths" not in models[model] for model in ("gpt-5.5", "blank", "odd"))
    fake.listing = {"data": [{"id": "Qwen-A"}]}
    entry["models"] = "query"
    queried = connector.settings()["models"]
    assert queried and all("strengths" not in model for model in queried)


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-LOADED", "router")
def test_a_router_reports_the_first_model_its_listing_tells_loaded_read_anew_at_every_call(connection):
    from ai_scratcher import services
    fake, connector, entry = connection
    entry["models"] = "query"
    fake.listing = {"data": [{"id": "Qwen-A", "status": {"value": "unloaded"}}, {"id": "Qwen-B", "status": {"value": "loaded"}},
                             {"id": "Qwen-C", "status": {"value": "loaded"}}]}
    assert connector.loaded_model() == "Qwen-B"
    locator = {"connection": "gpu", "model": services.LOADED}
    assert services.resolve_locator({"gpu": connector}, locator) == {"connection": "gpu", "model": "Qwen-B"}
    fake.listing = {"data": [{"id": "Qwen-A", "status": {"value": "loaded"}}, {"id": "Qwen-B", "status": {"value": "unloaded"}}]}
    assert services.resolve_locator({"gpu": connector}, locator) == {"connection": "gpu", "model": "Qwen-A"}  # no listing kept in between
    fake.listing = {"data": [{"id": "Qwen-A", "status": {"value": "loading"}}, {"id": "Qwen-B", "status": {"value": "unloaded"}}]}
    with pytest.raises(services.service_error, match="no model loaded"):
        services.resolve_locator({"gpu": connector}, locator)
    fake.listing = {"data": [{"id": "gpt-5.5", "owned_by": "openai"}]}  # no load states told
    with pytest.raises(services.service_error, match="no model loaded"):
        services.resolve_locator({"gpu": connector}, locator)


@pytest.mark.syngate("OPEN-AI-API-LOAD")
def test_choosing_a_model_of_a_router_asks_it_to_load_the_model_at_once(server, fake):
    base, app = server
    fake.listing = {"data": [{"id": "Qwen-A", "status": {"value": "loaded"}}, {"id": "Qwen-B", "status": {"value": "unloaded"}},
                             {"id": "Qwen-C", "status": {"value": "loading"}}]}
    write_settings(app, {"gpu": {"base_url": fake.url, "models": "query"}, "plain": {"base_url": fake.url, "models": ["m", "n"]}})
    assert "gpu" in offered(base, app)
    loads = lambda: [request["body"] for request in fake.requests if request["path"] == "/models/load"]
    call(base, app, "/api/chat/LEAF-001", {"connector": "gpu", "model": "Qwen-B"})
    assert until(lambda: loads() == [{"model": "Qwen-B"}])
    call(base, app, "/api/chat/LEAF-001", {"model": "Qwen-A"})
    call(base, app, "/api/chat/LEAF-001", {"model": "Qwen-C"})
    call(base, app, "/api/chat/LEAF-001", {"connector": "plain", "model": "n"})
    time.sleep(0.5)
    assert loads() == [{"model": "Qwen-B"}] and fake.chats() == []


@pytest.mark.syngate("OPEN-AI-API-LOADING")
def test_a_turn_waits_for_a_loading_model_and_goes_again_after_a_load_the_server_reports_failed(connection):
    fake, connector, entry = connection
    entry.update(timeout=5, models=["Qwen-B"])
    fake.delay = 1.5
    assert connector.dispatch("seed", "Hi.", model="Qwen-B")[0] == "Hello."
    fake.delay = 0
    failed = (500, '{"error": {"code": 500, "message": "model name=Qwen-B failed to load", "type": "server_error"}}')
    unloaded = (400, '{"error": {"code": 400, "message": "model is not loaded", "type": "invalid_request_error"}}')
    fake.requests.clear()
    fake.answers = [failed, unloaded]
    assert connector.dispatch("seed", "Hi.", model="Qwen-B")[0] == "Hello."
    assert [request["path"] for request in fake.requests] == ["/v1/chat/completions", "/models/load", "/v1/chat/completions",
                                                              "/models/load", "/v1/chat/completions"]
    assert all(request["body"] == {"model": "Qwen-B"} for request in fake.requests if request["path"] == "/models/load")
    fake.requests.clear()
    fake.answer, entry["load_retries"] = failed, 1
    with pytest.raises(synthetic.connection_error, match="failed to load"):
        connector.dispatch("seed", "Hi.", model="Qwen-B")
    assert len(fake.chats()) == 2
    fake.requests.clear()
    fake.answer = (500, '{"error": {"message": "upstream down"}}')
    with pytest.raises(synthetic.connection_error, match="upstream down"):
        connector.dispatch("seed", "Hi.", model="Qwen-B")
    assert len(fake.requests) == 1


@pytest.mark.syngate("OPEN-AI-API-REQUEST")
def test_the_request_carries_the_bearer_key_the_seed_as_system_message_and_the_text_with_its_images(connection):
    fake, connector, entry = connection
    image = {"media_type": "image/png", "data": "iVBORw0KGgo="}
    connector.dispatch("The seed context.", "Look at this.", model="gpt-5.5", images=[image])
    request = fake.requests[-1]
    assert request["authorization"] == "Bearer sk-test"
    assert request["body"]["messages"] == [
        {"role": "system", "content": "The seed context."},
        {"role": "user", "content": [{"type": "text", "text": "Look at this."},
                                     {"type": "image_url", "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]}]
    assert request["body"]["stream"] is True
    assert request["body"]["max_tokens"] == api_connection.MAX_TOKENS
    entry["max_tokens"] = 4000
    connector.dispatch("seed", "Hi.", model="gpt-5.5")
    assert fake.requests[-1]["body"]["max_tokens"] == 4000
    del entry["api_key"]
    connector.dispatch("seed", "Hi.", model="gpt-5.5")
    assert fake.requests[-1]["authorization"] is None


@pytest.mark.syngate("OPEN-AI-API-SESSION")
def test_a_session_is_opened_resent_on_resume_written_only_once_answered_and_a_missing_one_fails(connection, tmp_path):
    fake, connector, _ = connection
    fake.answer = [chunk(content="First answer.")]
    reply, session = connector.dispatch("seed one", "First question.", model="gpt-5.5")
    assert reply == "First answer." and (tmp_path / "sessions" / f"{session}.json").is_file()
    fake.answer = [chunk(content="Second answer.")]
    assert connector.dispatch("seed two", "Second question.", model="gpt-5.5", session=session) == ("Second answer.", session)
    assert fake.requests[-1]["body"]["messages"] == [{"role": "system", "content": "seed two"}, {"role": "user", "content": "First question."},
                                                     {"role": "assistant", "content": "First answer."}, {"role": "user", "content": "Second question."}]
    kept = (tmp_path / "sessions" / f"{session}.json").read_text()
    fake.answer = (500, '{"error": {"message": "upstream down"}}')
    with pytest.raises(synthetic.connection_error):
        connector.dispatch("seed", "Third question.", model="gpt-5.5", session=session)
    assert (tmp_path / "sessions" / f"{session}.json").read_text() == kept
    fake.answer = [chunk(content="Other answer.")]
    assert connector.dispatch("seed", "Other.", model="gpt-5.5")[1] != session
    for gone in ("0123456789abcdef", "../escape"):
        with pytest.raises(synthetic.connection_error, match="new session"):
            connector.dispatch("seed", "Hi.", model="gpt-5.5", session=gone)


@pytest.mark.syngate("OPEN-AI-API-ANSWER", "schema")
def test_the_answer_schema_goes_as_response_format_and_a_json_object_answered_is_the_structured_answer(connection):
    fake, connector, entry = connection
    entry["tools"] = False  # the schema forms are under test
    calls = {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}
    fake.answer = [chunk(content=json.dumps(calls)[:20]), chunk(content=json.dumps(calls)[20:])]
    library = synthetic.load_prompts()
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5", library=library)[0] == calls
    response_format = fake.requests[-1]["body"]["response_format"]
    schema = {name: value for name, value in synthetic.answer_schema(library).items() if name != "description"}
    assert response_format["json_schema"]["name"] == "answer" and response_format["type"] == "json_schema"
    assert {**response_format["json_schema"]["schema"], "properties": {**schema["properties"], "text": synthetic.STRING}} == {
        **schema, "properties": {**schema["properties"], "text": synthetic.STRING}} and "calls" in response_format["json_schema"]["schema"]["properties"]
    mixed, steps = {"kind": "calls", "text": "Let me look.", "calls": calls["calls"]}, []
    fake.answer = [chunk(content=json.dumps(mixed))]
    answer = connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=steps.append)[0]
    assert answer == mixed and synthetic.parse_reply(answer) == ("calls", calls["calls"]) and synthetic.split_reply(answer) == ("Let me look.", calls["calls"])
    assert [step for step in steps if step["kind"] != "usage"] == []  # the text beside the calls becomes a message in `query`, not here
    fake.answer = [chunk(content=json.dumps({"kind": "text", "text": "Said.", "calls": calls["calls"]}))]
    assert synthetic.parse_reply(connector.dispatch("seed", "Hi.", model="gpt-5.5")[0]) == ("calls", calls["calls"])
    fake.answer = [chunk(content="```json\n" + json.dumps({"kind": "text", "text": "Fenced."}) + "\n```")]
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == {"kind": "text", "text": "Fenced."}
    inside = "Here.\n```syngate\n" + json.dumps(calls["calls"]) + "\n```"
    fake.answer = [chunk(content=json.dumps({"kind": "text", "text": inside}))]
    assert synthetic.split_reply(connector.dispatch("seed", "Hi.", model="gpt-5.5")[0]) == (inside, None)  # a fenced example inside explicit text is not a second carrier
    fake.answer = [chunk(content="Just prose.")]
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == "Just prose."
    block = '```syngate\n[{"tool": "query", "uid": "ROOT"}]\n```'
    for content, remark in (('\n<invoke name="query">\n</invoke>\n' + block, ""), ("Let me look first.\n" + block, "Let me look first.")):
        fake.answer = [chunk(content=content)]
        reply = connector.dispatch("seed", "Hi.", model="gpt-5.5")[0]
        assert synthetic.split_reply(reply) == (remark, calls["calls"]) and synthetic.parse_reply(reply) == ("calls", calls["calls"])
    fake.answer = [chunk(content=block + "\n" + block)]
    assert synthetic.parse_reply(connector.dispatch("seed", "Hi.", model="gpt-5.5")[0]) == ("calls", calls["calls"] * 2)
    entry["structured"] = False
    fake.answer = [chunk(content=json.dumps(calls))]
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == json.dumps(calls)
    assert "response_format" not in fake.requests[-1]["body"]
    assert api_connection.api_connection.library_delivery == "text"


def open_objects(schema):
    """Every object schema of `schema` that admits properties beyond those it lists -- [] for a strict schema."""
    if isinstance(schema, list):
        return [found for value in schema for found in open_objects(value)]
    if not isinstance(schema, dict):
        return []
    kinds = schema.get("type") if isinstance(schema.get("type"), list) else [schema.get("type")]
    found = [schema] if "object" in kinds and schema.get("additionalProperties") is not False else []
    return found + [problem for key, value in schema.items() if key not in ("enum", "const") for problem in open_objects(value)]


def strict_objects(schema):
    """Every object schema of `schema` lacking the strict form: a property left out of `required`, extra properties allowed, or a
    property schema with no `type` (an `anyOf` aside) -- [] for a strict schema."""
    if isinstance(schema, list):
        return [found for value in schema for found in strict_objects(value)]
    if not isinstance(schema, dict):
        return []
    found = [found for key, value in schema.items() if key not in ("const", "enum") for found in strict_objects(value)]
    if "properties" in schema and (schema.get("required") != list(schema["properties"]) or schema.get("additionalProperties") is not False
                                   or any("type" not in prop and "anyOf" not in prop for prop in schema["properties"].values())):
        found.append(schema)
    return found


@pytest.mark.syngate("OPEN-AI-API-FORMAT")
def test_a_refused_response_format_goes_again_strict_then_without_a_schema_and_the_model_keeps_the_form_that_served(connection):
    fake, connector, entry = connection
    entry["tools"] = False  # the schema forms are under test
    entry["models"] = ["gpt-5.5", "deepseek-flash"]
    library = synthetic.load_prompts()
    invalid = (400, json.dumps({"error": {"message": "Invalid schema for response_format 'answer': In context=('properties', 'tool'), schema must have a 'type' key."}}))
    calls = {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}
    fake.answers = [invalid, [chunk(content=json.dumps({"kind": "calls", "text": None, "calls": [{"tool": "query", "uid": "ROOT", "name": None}]}))]]
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5", library=library)[0] == calls  # the nulls the strict form asks for are dropped
    full, strict = (request["body"]["response_format"]["json_schema"]["schema"] for request in fake.chats())
    assert strict_objects(full) and strict_objects(strict) == []
    assert strict["properties"]["text"]["type"] == ["string", "null"] and strict["properties"]["calls"]["type"] == ["array", "null"]
    call = strict["properties"]["calls"]["items"]  # one call object: a strict decoder cannot tell shapes apart by a `tool` it writes last
    assert call["properties"]["tool"] == {"type": "string", "enum": list(synthetic.library_calls(library))} and "anyOf" not in call
    assert {"uid", "command", "diff", "url"} <= set(call["properties"]) and call["properties"]["diff"]["type"] == ["string", "null"]
    fake.answer = [chunk(content=json.dumps(calls))]
    connector.dispatch("seed", "Again.", model="gpt-5.5", library=library)
    assert len(fake.chats()) == 3 and strict_objects(fake.chats()[-1]["body"]["response_format"]["json_schema"]["schema"]) == []  # kept strict
    unavailable = (400, json.dumps({"error": {"message": "This response_format type is unavailable now"}}))
    block = '```syngate\n[{"tool": "query", "uid": "ROOT"}]\n```'
    fake.answers = [unavailable, unavailable, [chunk(content=block)]]
    reply = connector.dispatch("seed", "Hi.", model="deepseek-flash", library=library)[0]
    assert synthetic.parse_reply(reply) == ("calls", calls["calls"])
    assert ["response_format" in request["body"] for request in fake.chats()[3:]] == [True, True, False]
    fake.answer = [chunk(content="Plain.")]
    assert connector.dispatch("seed", "Hi.", model="deepseek-flash", library=library)[0] == "Plain."
    assert len(fake.chats()) == 7 and "response_format" not in fake.chats()[-1]["body"]  # kept without a schema
    fake.answers = [(400, json.dumps({"error": {"message": "max_tokens is too large"}}))]
    with pytest.raises(synthetic.connection_error, match="max_tokens is too large"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5", library=library)
    assert len(fake.chats()) == 8  # any other refusal fails the turn at once
    # the strict form closes every object and carries the test setup's environment map as a JSON string
    assert open_objects(strict) == []
    setup = next(variant for variant in strict["properties"]["calls"]["items"]["properties"]["setup"]["anyOf"] if variant.get("type") == "object")
    assert setup["properties"]["env"]["type"] == ["string", "null"]
    # a channel's own validator calls the schema a generic invalid request: the format's refusal too, in an HTTP reply and in a stream error event
    entry["models"] = [*entry["models"], "gpt-6.2-sol", "gpt-6.3-astra"]
    generic = (400, json.dumps({"error": {"message": "invalid_request: Некорректный запрос: проверьте параметры и формат запроса"}}))
    fake.answers = [generic, [chunk(content=json.dumps({"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT", "name": None}]}))]]
    assert connector.dispatch("seed", "Hi.", model="gpt-6.2-sol", library=library)[0] == calls
    assert len(fake.chats()) == 10 and "anyOf" not in fake.chats()[-1]["body"]["response_format"]["json_schema"]["schema"]["properties"]["calls"]["items"]
    event = json.dumps({"error": {"message": "invalid_request: Некорректный запрос", "type": "invalid_request_error", "code": "invalid_request", "status": 400}})
    fake.answers = [["event: error\ndata: " + event + "\n\n"], [chunk(content=json.dumps(calls))]]
    assert connector.dispatch("seed", "Hi.", model="gpt-6.3-astra", library=library)[0] == calls
    assert len(fake.chats()) == 12  # each a refusal, then the strict request that served


@pytest.mark.syngate("OPEN-AI-API-STREAM")
def test_the_reasoning_grows_as_a_step_and_the_usage_chunk_closes_the_turn(connection):
    fake, connector, _ = connection
    fake.answer = [chunk(reasoning="Thinking "), chunk(reasoning="it over."), chunk(content="Done."),
                   chunk(usage={"prompt_tokens": 120, "prompt_tokens_details": {"cached_tokens": 32}, "completion_tokens": 7, "total_tokens": 127})]
    steps = []
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=lambda step: steps.append(json.loads(json.dumps(step))))[0] == "Done."
    reasoning = [step for step in steps if step["kind"] == "reasoning"]
    assert reasoning[-1]["text"] == "Thinking it over."
    assert steps[-1]["kind"] == "usage" and (steps[-1]["input_tokens"], steps[-1]["cached_tokens"], steps[-1]["output_tokens"], steps[-1]["cost_usd"]) == (120, 32, 7, None)
    assert fake.requests[-1]["body"]["stream_options"] == {"include_usage": True}
    fake.answer = [chunk(content="Plain.")]
    steps.clear()
    connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=steps.append)
    assert [step["kind"] for step in steps] == ["usage"] and steps[0]["input_tokens"] is None


def test_api_context_usage_requires_prompt_usage_and_a_configured_window(connection):
    fake, connector, settings = connection
    settings.update(max_tokens=1000, models=[{"id": "gpt-5.5", "context_window": 8000}])

    def measure(prompt_tokens):
        fake.answer = [chunk(content="Done."), chunk(usage={"prompt_tokens": prompt_tokens, "completion_tokens": 7,
                                                            "prompt_tokens_details": {"cached_tokens": 500}})]
        steps = []
        connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=steps.append)
        return {key: value for key, value in steps[-1].items() if key.startswith("context_")}

    assert measure(2000) == {"context_tokens": 2000, "context_window": 8000}
    assert measure(None) == measure(True) == {}
    settings["models"][0]["context_window"] = True
    assert measure(2000) == {}
    settings["context_window"] = 16000
    assert measure(2000) == {"context_tokens": 2000, "context_window": 16000}


@pytest.mark.syngate("OPEN-AI-API-STOP")
def test_a_stop_ends_the_dispatch_at_once_closes_the_response_and_leaves_the_session(connection, tmp_path):
    fake, connector, _ = connection
    reply, session = connector.dispatch("seed", "First.", model="gpt-5.5")
    kept = (tmp_path / "sessions" / f"{session}.json").read_text()
    fake.answer, fake.hold = [chunk(content="Partial")], threading.Event()
    failure, threads = [], []

    def dispatch():
        threads.append(threading.get_ident())
        try:
            connector.dispatch("seed", "Second.", model="gpt-5.5", session=session)
        except synthetic.connection_error as err:
            failure.append(str(err))

    worker = threading.Thread(target=dispatch)
    worker.start()
    assert until(lambda: len(fake.requests) >= 2)
    stopped_at = time.monotonic()
    connector.interrupt(threads[0])
    worker.join(5)
    assert failure == ["turn stopped"] and time.monotonic() - stopped_at < 1
    assert fake.closed.wait(5)
    fake.hold.set()
    assert (tmp_path / "sessions" / f"{session}.json").read_text() == kept
    sent = len(fake.requests)
    with pytest.raises(synthetic.connection_error, match="turn stopped"):
        connector.dispatch("seed", "Third.", model="gpt-5.5", stopped=lambda: True)
    assert len(fake.requests) == sent
    fake.hold, fake.stall, fake.closed = None, threading.Event(), threading.Event()
    failure.clear()
    worker = threading.Thread(target=dispatch)
    worker.start()
    assert until(lambda: len(fake.requests) > sent)
    stopped_at = time.monotonic()
    connector.interrupt(threads[-1])
    worker.join(5)
    assert failure == ["turn stopped"] and fake.closed.wait(2) and time.monotonic() - stopped_at < 2  # no answer begun, the connection shut all the same
    fake.stall.set()
    assert (tmp_path / "sessions" / f"{session}.json").read_text() == kept


@pytest.mark.syngate("OPEN-AI-API-PROGRESS")
def test_a_turn_on_a_router_asks_for_the_prompt_progress_and_records_it_as_a_growing_prompt_step(connection):
    fake, connector, entry = connection
    progress = lambda processed: {"choices": [{"index": 0, "delta": {"role": "assistant", "content": None}}], "object": "chat.completion.chunk",
                                  "prompt_progress": {"total": 5022, "cache": 1024, "processed": processed, "time_ms": processed * 3}}
    fake.answer = [progress(0), progress(2048), progress(5022), chunk(content="Read.")]
    steps = []
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5", on_step=lambda step: steps.append(json.loads(json.dumps(step))))[0] == "Read."
    assert "return_progress" not in fake.chats()[-1]["body"]  # a gateway is never sent llama.cpp's own field
    entry["models"] = "query"
    fake.listing = {"data": [{"id": "Qwen-B", "status": {"value": "loaded"}}]}
    steps.clear()
    assert connector.dispatch("seed", "Hi.", model="Qwen-B", on_step=lambda step: steps.append(json.loads(json.dumps(step))))[0] == "Read."
    assert fake.chats()[-1]["body"]["return_progress"] is True
    prompt = [step for step in steps if step["kind"] == "prompt"]
    assert [step["processed"] for step in prompt] == [0, 2048, 5022]
    assert {key: prompt[-1][key] for key in ("total", "cached", "seconds")} == {"total": 5022, "cached": 1024, "seconds": 15.07}
    assert [step["kind"] for step in steps][-1] == "usage"


@pytest.mark.syngate("OPEN-AI-API-ERROR")
def test_an_http_error_a_stream_error_and_a_missing_key_fail_as_connection_errors_naming_the_cause(connection):
    fake, connector, entry = connection
    fake.answer = (401, '{"error": {"message": "Invalid Token", "type": "invalid_request_error"}}')
    with pytest.raises(synthetic.connection_error, match="MixRoute 401: Invalid Token"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    fake.answer = (503, "Model Unavailable")
    with pytest.raises(synthetic.connection_error, match="MixRoute 503: Model Unavailable"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    fake.answer = [chunk(content="Part"), {"error": {"message": "rate limit exceeded"}}]
    with pytest.raises(synthetic.connection_error, match="rate limit exceeded"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    partial = json.dumps(chunk(content='{"kind":"calls","calls":[{"tool":"list"}]}'))
    fake.answer = (200, f'data: {partial}\n\nevent: error\r\ndata: {{"code":"quota",\r\ndata: "message":"try again\\nsk-test ' + 'x' * 2000 + '"}\r\n\r\n', 'text/event-stream')
    with pytest.raises(synthetic.connection_error, match=r'MixRoute.*200.*quota.*try again') as failed:
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    assert len(str(failed.value).split(': ', 1)[1]) <= 1024 and 'sk-test' not in str(failed.value) and '\n' not in str(failed.value)
    assert not list(connector.sessions_dir.glob('*.json'))
    fake.answer = (200, 'data: {"choices":\ndata: [{"delta":{"content":"OK"}}]}\n\n', 'text/event-stream')
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == 'OK'
    fake.answer = []
    with pytest.raises(synthetic.connection_error, match='MixRoute answered without content'):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    entry.update(api_key="", api_key_env="TEST_API_KEY")
    sent = len(fake.requests)
    with pytest.raises(synthetic.connection_error, match=r"connections\.gpt\.api_key.*TEST_API_KEY"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    assert len(fake.requests) == sent
    entry.update(api_key="sk-test", base_url="http://127.0.0.1:9/v1")
    with pytest.raises(synthetic.connection_error, match="MixRoute is unreachable"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    entry.update(base_url=fake.url)
    fake.answer = [chunk(content="The answer goes on and"), {"id": "chatcmpl-1", "choices": [{"index": 0, "delta": {}, "finish_reason": "length"}]}]
    with pytest.raises(synthetic.connection_error, match="output limit of 32000 tokens"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")
    del entry["label"]
    fake.answer = (401, '{"error": {"message": "Invalid Token"}}')
    with pytest.raises(synthetic.connection_error, match="gpt 401: Invalid Token"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5")


@pytest.mark.syngate("OPEN-AI-API-MODEL-KEY")
def test_a_model_listed_with_its_own_key_goes_with_that_key_and_the_page_never_sees_it(connection):
    fake, connector, entry = connection
    entry["models"] = [{"id": "auto", "efforts": [], "api_key": "sk-route"}, "gpt-5.5", {"id": "fallback", "api_key": ""}]
    assert connector.settings()["models"][0] == {"id": "auto", "name": "auto", "efforts": [], "media": IMAGE_MEDIA}
    assert "sk-route" not in json.dumps(connector.settings())
    connector.dispatch("seed", "Hi.", model="auto", effort="high")
    assert fake.requests[-1]["authorization"] == "Bearer sk-route" and fake.requests[-1]["body"]["model"] == "auto"
    assert "reasoning_effort" not in fake.requests[-1]["body"]
    connector.dispatch("seed", "Hi.", model="gpt-5.5")
    assert fake.requests[-1]["authorization"] == "Bearer sk-test"
    connector.dispatch("seed", "Hi.", model="fallback")
    assert fake.requests[-1]["authorization"] == "Bearer sk-test"


@pytest.mark.syngate("AI_CONNECTION-MODEL-FAMILY")
def test_the_settings_report_the_family_and_tier_a_configured_model_declares_and_none_for_a_model_declaring_no_family(connection):
    fake, connector, entry = connection
    entry["models"] = [{"id": "big", "family": "deepseek", "tier": 3}, {"id": "small", "name": "Small", "family": " deepseek ", "tier": 1.5},
                       {"id": "alone", "family": "gpt"}, {"id": "flag", "family": "gpt", "tier": True}, {"id": "orphan", "tier": 2},
                       {"id": "bad", "family": 7, "tier": "high"}, {"id": "plain"}, "bare"]
    models = {model["id"]: model for model in connector.settings()["models"]}
    assert models["big"] == {"id": "big", "name": "big", "efforts": EFFORTS, "family": "deepseek", "tier": 3, "media": IMAGE_MEDIA}
    assert (models["small"]["family"], models["small"]["tier"]) == ("deepseek", 1.5) and models["big"]["tier"] > models["small"]["tier"]
    assert models["alone"]["family"] == "gpt" and "tier" not in models["alone"] and "tier" not in models["flag"]  # a tier is a number, not a flag
    for none in ("orphan", "bad", "plain", "bare"):
        assert "family" not in models[none] and "tier" not in models[none]  # a tier is placed within a family, so none without one
    entry.update(models="query")
    fake.listing = {"data": [{"id": "Qwen-A", "object": "model"}]}
    assert connector.settings()["models"] == [{"id": "Qwen-A", "name": "Qwen-A", "efforts": EFFORTS, "media": IMAGE_MEDIA}]


@pytest.mark.syngate("OPEN-AI-API-PREAMBLE")
def test_prose_a_gateway_joins_ahead_of_the_json_answer_is_its_text_and_the_object_ending_the_content_is_the_answer(connection, server, monkeypatch, tmp_path):
    fake, connector, entry = connection
    calls = [{"tool": "query", "uid": "ROOT"}]
    notes = "I’ll check the item first.The token repository isn’t in the tree yet, so I’ll look."
    fake.answer = [chunk(content=notes), chunk(content=json.dumps({"calls": [{**calls[0], "diff": None}], "kind": "calls", "text": None}))]
    answer = connector.dispatch("seed", "Hi.", model="gpt-5.5")[0]
    assert answer == {"calls": calls, "kind": "calls", "text": notes} and synthetic.split_reply(answer) == (notes, calls)
    fake.answer = [chunk(content="Said first. " + json.dumps({"kind": "text", "text": "Then this."}))]
    assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == {"kind": "text", "text": "Said first. Then this."}
    for prose in ("A set {a, b} is fine.", "Ends with {not json}", 'Quotes {"kind": "text"} mid-sentence, then goes on.',
                  '{"example": true} is a JSON object.', '[1, 2] is an array.'):
        fake.answer = [chunk(content=prose)]
        assert connector.dispatch("seed", "Hi.", model="gpt-5.5")[0] == prose  # an object must end the content and hold `kind`
    base, app = server
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    write_settings(app, {"gpt": entry})
    envelopes = [json.dumps({"kind": "calls", "calls": [{"tool": "add", "uid": uid, "description": uid}]}) for uid in ("FIRST", "SECOND")]
    fake.answers = [[chunk(content=notes + envelopes[0]), chunk(content=envelopes[1])], [chunk(content='{"kind":"text","text":"Corrected."}')]]
    outcome = call(base, app, "/api/chat", {"uid": "ROOT", "connector": "gpt", "model": "gpt-5.5", "modes": ["tree"], "text": "Check."})[1]
    assert outcome["reply"] == "Corrected." and not {"FIRST", "SECOND"}.intersection(app._load())
    corrective = fake.chats()[-1]["body"]["messages"][-1]["content"]
    assert "No calls ran" in corrective and "competing" in corrective
    block = '```syngate\n[{"tool":"query","uid":"ROOT"}]\n```'
    for mixed in (block + "\n" + envelopes[0], envelopes[0] + "\n" + block):
        fake.answer = [chunk(content=mixed)]
        with pytest.raises(synthetic.protocol_error, match="competing"):
            synthetic.parse_reply(connector.dispatch("seed", "Check.", model="gpt-5.5")[0])
    verdict = synthetic.prompt("judge", "agent", "", False, "", schema={"type": "object"})
    raw = {"kind": "finding", "text": '```syngate\n[]\n```'}
    fake.answer = [chunk(content=json.dumps(raw))]
    assert connector.dispatch("seed", "Judge.", model="gpt-5.5", agent=verdict)[0] == raw


@pytest.mark.syngate("OPEN-AI-API-ANSWER-SEQUENCE")
def test_consecutive_api_answers_share_one_validated_round(connection, server, monkeypatch, tmp_path):
    fake, connector, entry = connection
    base, app = server
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    write_settings(app, {"gpt": entry})
    request = {"uid": "ROOT", "connector": "gpt", "model": "gpt-5.5", "modes": ["tree"], "text": "Check."}
    add = {"tool": "add", "uid": "FIRST", "description": "First item"}
    read_back = {"tool": "query", "uid": "FIRST"}
    envelopes = [json.dumps(answer) for answer in (
        {"kind": "calls", "calls": [{**add, "diff": None}], "text": "First note."},
        {"kind": "calls", "calls": [read_back], "text": None},
        {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]},
        {"kind": "text", "text": "Last note."},
    )]
    done = chunk(content='{"kind":"text","text":"Finished after results."}')
    fake.answers = [[chunk(content=envelopes[0] + envelopes[1][:10]), chunk(content=envelopes[1][10:] + "\r\n" + "".join(envelopes[2:]))], [done]]
    before = len(fake.chats())
    outcome = call(base, app, "/api/chat", request)[1]
    _, second = fake.chats()[before:]
    assert outcome["reply"] == "Finished after results." and "FIRST" in app._load()
    results = second["body"]["messages"][-1]["content"]
    assert results.index("- added FIRST under ROOT") < results.index("- FIRST:") < results.index("- ROOT:")

    fake.answer = [chunk(content="".join(envelopes))]
    answer = connector.dispatch("seed", "Check.", model="gpt-5.5")[0]
    commentary, calls = synthetic.split_reply(answer)
    assert commentary.split() == "First note. Last note.".split()
    assert calls == [add, read_back, {"tool": "query", "uid": "ROOT"}]
    empty_calls = {"kind": "text", "text": "A", "calls": []}
    text_with_calls = {"kind": "text", "text": "B", "calls": [read_back]}
    assert synthetic.parse_reply(text_with_calls) == ("calls", [read_back])
    fake.answer = [chunk(content=json.dumps(empty_calls) + json.dumps(text_with_calls) + envelopes[-1])]
    answer = connector.dispatch("seed", "Check.", model="gpt-5.5")[0]
    commentary, calls = synthetic.split_reply(answer)
    assert commentary.split() == "A B Last note.".split() and calls == [read_back]
    fake.answer = [chunk(content=json.dumps(empty_calls) + ' {"kind":"text","text":"B"}')]
    kind, text = synthetic.parse_reply(connector.dispatch("seed", "Check.", model="gpt-5.5")[0])
    assert kind == "chat" and text.split() == ["A", "B"]

    untouched = json.dumps({"kind": "calls", "calls": [{**add, "uid": "UNTOUCHED"}]})
    invalid_call = json.dumps({"kind": "text", "calls": [{**read_back, "max_chars": 1}]})
    fake.answers = [[chunk(content=untouched + invalid_call)], [done]]
    outcome = call(base, app, "/api/chat", request)[1]
    assert outcome["reply"] == "Finished after results." and "UNTOUCHED" not in app._load()
    refusal = fake.chats()[-1]["body"]["messages"][-1]["content"]
    assert "No calls ran" in refusal and "query.max_chars" in refusal

    block = '```syngate\n[{"tool":"query","uid":"ROOT"}]\n```'
    for tail in ('{"kind":', '{}', '[]', ' trailing prose', block,
                 '{"kind":"text","text":"Invalid calls","calls":{}}',
                 '{"kind":"calls","calls":[]}', '{"kind":"text","text":42}'):
        fake.answer = [chunk(content=untouched + tail)]
        with pytest.raises(synthetic.protocol_error):
            synthetic.parse_reply(connector.dispatch("seed", "Check.", model="gpt-5.5")[0])


@pytest.mark.syngate("SYNTHETIC-WIRE-API-CONNECTION")
def test_every_request_of_a_dispatch_is_recorded_with_its_body_as_sent_and_its_streamed_lines_or_its_refusal_each_retry_and_fallback_a_request_of_its_own(connection, tmp_path):
    fake, connector, entry = connection
    entry["tools"] = False  # the schema forms are under test
    log = wirelog.store(tmp_path / "project")
    url = f"POST {fake.url}/chat/completions"
    invalid = (400, json.dumps({"error": {"message": "Invalid schema for response_format 'answer'"}}))
    streamed = [chunk(content=json.dumps({"kind": "text", "text": "Hi."})), chunk(usage={"prompt_tokens": 3, "completion_tokens": 1})]
    fake.answers = [invalid, streamed]
    with wirelog.bind(log, "ITEM/1", "ITEM/1:1"):
        connector.dispatch("seed", "Hi.", model="gpt-5.5", library=synthetic.load_prompts())
    entries = log.entries("ITEM/1")
    assert [entry["kind"] for entry in entries] == ["request", "response", "failure", "request", "chunk", "response"]
    first, refused, failed, second, lines, closed = entries
    assert all(item["turn"] == "ITEM/1:1" for item in entries) and first["origin"] == "connection gpt" and first["target"] == url
    sent = [log.payload(first), log.payload(second)]
    assert [payload["body"] for payload in sent] == [request["body"] for request in fake.chats()]  # the body as sent, each fallback its own
    assert [(payload["format"], payload["attempt"]) for payload in sent] == [("schema", 0), ("strict", 0)]
    assert sent[0]["headers"]["Authorization"] == "redacted" and sent[0]["headers"]["Accept"] == "text/event-stream"
    assert refused["answers"] == failed["answers"] == first["n"] and refused["origin"] == url
    assert log.payload(refused) == {"status": 400, "body": invalid[1]}
    assert failed["stage"] == "connection gpt" and "Invalid schema" in log.payload(failed)["message"]
    assert lines["answers"] == closed["answers"] == second["n"]
    assert log.payload(lines) == [f"data: {json.dumps(event)}" for event in streamed] + ["data: [DONE]"]  # flushed once, the stream being short
    assert log.payload(closed) == {"status": 200, "finish": None, "usage": {"prompt_tokens": 3, "completion_tokens": 1}}

    entry.update(models=["Qwen-B"])
    failed_load = (500, '{"error": {"message": "model name=Qwen-B failed to load"}}')
    fake.answers = [failed_load]
    with wirelog.bind(log, "ITEM/1", "ITEM/1:2"):
        connector.dispatch("seed", "Hi.", model="Qwen-B")
    retried = log.entries("ITEM/1", after=closed["n"])
    assert [(item["kind"], item["target"] if item["kind"] == "request" else item["origin"]) for item in retried] == [
        ("request", url), ("response", url), ("failure", "connection gpt"),
        ("request", f"POST {fake.url[:-3]}/models/load"), ("response", f"POST {fake.url[:-3]}/models/load"),
        ("request", url), ("chunk", url), ("response", url)]
    assert [log.payload(item)["attempt"] for item in retried if item["target"] == url] == [0, 1]
    assert log.payload(retried[3]) == {"body": {"model": "Qwen-B"}} and log.payload(retried[4]) == {"status": 200}

    entry.update(base_url="http://127.0.0.1:9/v1")
    with wirelog.bind(log, "ITEM/1", "ITEM/1:3"), pytest.raises(synthetic.connection_error):
        connector.dispatch("seed", "Hi.", model="Qwen-B")
    unreachable = log.entries("ITEM/1", after=retried[-1]["n"])
    assert [item["kind"] for item in unreachable] == ["request", "failure"] and "unreachable" in log.payload(unreachable[1])["message"]
    on_disk = b"".join(path.read_bytes() for path in (tmp_path / "project").rglob("*") if path.is_file())
    assert b"sk-test" not in on_disk
    entry.update(base_url=fake.url)
    fake.answers = []
    connector.dispatch("seed", "Hi.", model="Qwen-B")  # unbound: a dispatch records nothing
    assert log.last("ITEM/1") == unreachable[-1]["n"]
