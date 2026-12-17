# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ORCHESTRATOR-SERVICES: the model services' roles and compatible inventory locators (ORCHESTRATOR-SERVICES-RANK-CHECK),
the fallback of a call over them (ORCHESTRATOR-SERVICES-FALLBACK), the loaded-model locator, the embedding space of a measurement and the
diagnosis; nothing is probed ahead of a call."""

import io
import json
import os

import pytest

from ai_scratcher import api_connection, services
from conftest import ranked
from test_agents import Heard
from test_assassin_ui import app, server  # noqa: F401 -- the app and server fixtures of the page tests

EMBED, BACKUP = {"connection": "emb", "model": "bge-m3"}, {"connection": "cpu", "model": "small"}


class Mixed(Heard):
    def settings(self):
        return {**super().settings(), "services": [{"id": "bge-m3", "serves": "embedding"}]}


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-SERVES")
def test_served_kinds_in_chat_settings_and_inventory():
    kinds = ["chat", "embedding"]
    connector = api_connection.api_connection("mixed", config=lambda: {"serves": "reranking", "models": [
        {"id": "hybrid", "serves": kinds}, "ranker"]})
    settings = connector.settings()
    assert [(m["id"], m["serves"]) for m in settings["models"]] == [("hybrid", kinds)]
    assert [(m["id"], m["serves"]) for m in settings["services"]] == [("ranker", ["reranking"])]
    offered, = services.offered({"mixed": connector})
    assert {m["model"]: m["serves"] for m in offered["models"]} == {"hybrid": kinds, "ranker": ["reranking"]}

    assert services.serves_chat({}) and services.serves_chat({"serves": ["chat", "embedding"]})
    assert not services.serves_chat({"serves": "embedding"}) and not services.serves_chat({"serves": ["reranking"]})


@pytest.mark.syngate("ORCHESTRATOR-SERVICES")
def test_the_roles_are_embed_rerank_and_every_off_context_agent():
    import synthetic
    agents = synthetic.load_agents()
    assert not {"rank", "chat"} & agents.keys() and {"match", "scan", "commit", "general", "test"} <= agents.keys()
    assert services.roles_of(agents) == [
        {"role": "embed", "needs": "embedding"}, {"role": "rerank", "needs": "reranking"},
        {"role": "commit", "needs": "chat"}, {"role": "general", "needs": "chat"}, {"role": "test", "needs": "chat"},
    ]


@pytest.mark.inventory
def test_inventory_routes_reflect_configuration_changes_without_dispatch(app):
    app.connectors = {"first": (first := Heard())}
    initial = [{"connection": "first", "model": "model-a"}, {"connection": "first", "model": "model-b"}]
    assert app.role_locators("general") == app.role_locators("commit") == app.role_locators("test") == initial
    app.connectors = {"second": (second := Heard()), "first": first}
    assert app.role_locators("general") == app.role_locators("commit") == app.role_locators("test") == [
        {"connection": "second", "model": "model-a"}, {"connection": "second", "model": "model-b"}, *initial,
    ]
    assert app.role_locators("chat") == app.role_locators("match") == app.role_locators("scan") == []
    assert not first.heard and not second.heard


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-RANK-CHECK")
def test_inventory_routes_keep_only_models_of_the_required_kind_in_fallback_order():
    connections = [
        {"connection": "a", "models": [{"model": "chat-1", "serves": ["chat"]}, {"model": "emb", "serves": ["embedding"]}]},
        {"connection": "b", "models": [{"model": "hybrid", "serves": ["chat", "embedding"]}]},
    ]
    roles = [{"role": "embed", "needs": "embedding"}, {"role": "rerank", "needs": "reranking"}, {"role": "scan", "needs": "chat"}]
    made = services.routes(connections, roles)
    assert made["roles"] == {
        "embed": [{"connection": "a", "model": "emb"}, {"connection": "b", "model": "hybrid"}],
        "rerank": [],
        "scan": [{"connection": "a", "model": "chat-1"}, {"connection": "b", "model": "hybrid"}],
    }
    assert made["unserved"] == {"rerank": services.UNSERVED.format(kind="reranking")}


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-FALLBACK")
def test_every_call_is_served_by_the_first_answering_locator_and_fails_naming_each_locator_with_its_fault():
    down, served = {"emb"}, []

    def call(locator):
        served.append(locator["connection"])
        if locator["connection"] in down:
            raise services.service_error("connection refused")
        return "answer"
    assert services.serve("embed", [EMBED, BACKUP], call) == "answer" and served == ["emb", "cpu"]
    down.clear()
    served.clear()
    assert services.serve("embed", [EMBED, BACKUP], call) == "answer" and served == ["emb"]  # every call starts at the head again
    down.update({"emb", "cpu"})
    with pytest.raises(services.service_failure) as failed:
        services.serve("embed", [EMBED, BACKUP], call)
    assert str(failed.value) == "embed → emb/bge-m3: connection refused, → cpu/small: connection refused"
    with pytest.raises(services.service_failure, match="unserved: no configured connection serves embedding"):
        services.serve("embed", [], call)


@pytest.mark.parametrize('role', ['embed', 'rerank'])
def test_utility_call_falls_back_on_bad_ca_and_sends_the_selected_models_key(app, monkeypatch, role):
    ranked(app, {role: [EMBED, BACKUP]})
    config = {'base_url': 'https://offline.invalid/v1', 'api_key': 'shared',
              'models': [{'id': 'other', 'api_key': 'other-key'}, {'id': 'small', 'api_key': 'utility-key'}]}
    connections = {'emb': {**config, 'models': ['bge-m3'], 'ca': 'missing.pem'}, 'cpu': config}
    requests = []

    def respond(request, **kwargs):
        requests.append((request.full_url, json.loads(request.data)['model'], request.get_header('Authorization')))
        answer = {'data': [{'index': 0, 'embedding': [0.75]}]} if role == 'embed' else {'results': [{'index': 0, 'relevance_score': 0.75}]}
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr('urllib.request.urlopen', respond)

    def measure():
        assert app.write_settings('connections', connections)
        embed, rerank = app.rankers()
        return embed(['text']) if role == 'embed' else rerank('q', ['text'])

    assert measure() == ([[0.75]] if role == 'embed' else [0.75])
    config['models'][1].pop('api_key')
    app.vectors.clear()
    assert measure() == ([[0.75]] if role == 'embed' else [0.75])
    url = config['base_url'] + ('/embeddings' if role == 'embed' else '/rerank')
    assert requests == [(url, 'small', 'Bearer utility-key'), (url, 'small', 'Bearer shared')]


@pytest.mark.parametrize('indices', [[0], [1, 1], [-1, 0], [0, 2], [True, 0]])
def test_bad_rerank_indices_fall_back_without_losing_document_order(monkeypatch, indices):
    calls = []
    def post(connection, path, body, **kwargs):
        calls.append(body['model'])
        rows = indices if len(calls) == 1 else [1, 0]
        return {'results': [{'index': index, 'relevance_score': score} for index, score in zip(rows, [0.25, 0.75])]}
    monkeypatch.setattr(services, 'post', post)
    def attempt(locator):
        return services.reranker(None, locator['model'])('q', ['first', 'second'])
    assert services.serve('rerank', [EMBED, BACKUP], attempt, errors=()) == [0.75, 0.25]
    assert calls == ['bge-m3', 'small']


class Loaded:
    """A connection reporting `loaded` -- a model id or None -- as its loaded model, counting the times it was asked."""

    def __init__(self, loaded):
        self.loaded, self.asked = loaded, 0
        self.models = ("Qwen-A", "Qwen-B")

    def loaded_model(self):
        self.asked += 1
        return self.loaded


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-LOADED", "resolve")
def test_a_loaded_locator_is_resolved_at_every_call_and_fails_on_to_the_next_locator_while_nothing_is_loaded():
    gpu, other = Loaded("Qwen-A"), Loaded("Qwen-B")
    connectors = {"gpu": gpu, "other": other}
    resolve = lambda locator: services.resolve_locator(connectors, locator)
    listed = [{"connection": "gpu", "model": services.LOADED}, {"connection": "other", "model": "Qwen-B"}]
    served = lambda: services.serve("agents.default", listed, lambda locator: locator["model"], resolve, errors=())
    assert served() == "Qwen-A"
    gpu.loaded = "Qwen-B"  # the user switched the server to another model: the next call follows it
    assert served() == "Qwen-B" and gpu.asked == 2
    gpu.loaded = None  # nothing loaded: the locator fails and the call moves on
    assert served() == "Qwen-B" and other.asked == 0
    gpu.loaded = "Qwen-A"
    assert served() == "Qwen-A"  # the next call starts at the head again
    with pytest.raises(services.service_error, match="no connection 'gone'"):
        services.resolve_locator(connectors, {"connection": "gone", "model": services.LOADED})


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-SPACE")
def test_a_measurement_keeps_its_embedding_calls_on_the_model_its_first_answering_call_took(app):
    ranked(app, {"embed": [EMBED, BACKUP]})
    calls = []

    class Served:
        def read_config(self):
            return {}

    def embedder(connection, model):
        def embed(texts):
            calls.append(model)
            if model == "bge-m3" and len(calls) == 1:
                raise services.service_error("refused")
            return [[1.0] for _ in texts]
        return embed
    app.connectors = {"emb": Served(), "cpu": Served()}
    import ai_scratcher.services as module
    real, module.embedder = module.embedder, embedder
    try:
        embed, _ = app.rankers()
        embed(["one"])
        embed(["two"])  # bge-m3 answers again by now: the measurement stays on the model it took
    finally:
        module.embedder = real
    assert calls == ["bge-m3", "small", "small"]


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-DIAGNOSE")
@pytest.mark.inventory
def test_the_diagnosis_names_current_routes_and_every_chat_not_idle(app):
    from ai_scratcher import assassin_status
    app.connectors = {"emb": (mixed := Mixed())}
    app.chats["ROOT"] = chat = app._chat("ROOT")
    chat.queue.append({"text": "Meanwhile."})
    found = app.services_state()
    assert set(found) == {"roles", "unserved", "chats"}
    assert set(found["roles"]) == {"embed", "rerank", "commit", "general", "test"}
    assert found["roles"]["embed"] == [EMBED]
    assert set(found["unserved"]) == {"rerank"}
    assert found["chats"]["ROOT/1"]["queue"] == ["Meanwhile."]
    out = io.StringIO()
    assassin_status.report(found, out)
    text = out.getvalue()
    assert "model services:" in text and "✓ embed → emb/bge-m3" in text and "queued: Meanwhile." in text
    assert all(f"✓ {name} → emb/model-a, emb/model-b" in text for name in ("commit", "general", "test"))
    assert "✗ rerank: unserved" in text
    assert "match" not in text and "scan" not in text
    assert not mixed.heard


def test_the_status_tool_finds_the_server_record_above_and_tells_a_gone_server(tmp_path, capsys):
    from ai_scratcher import assassin_status
    (tmp_path / "sub").mkdir()
    assert assassin_status.main(["--root", str(tmp_path / "sub")]) == 2
    (tmp_path / assassin_status.SERVER_FILE).write_text(json.dumps({"pid": 2 ** 22 + 12345, "port": 1, "token": "t"}))
    assert assassin_status.find_record(tmp_path / "sub")[0] == tmp_path / assassin_status.SERVER_FILE
    assert assassin_status.main(["--root", str(tmp_path / "sub")]) == 1 and "is gone" in capsys.readouterr().err


def test_the_status_tool_reads_the_live_servers_services(server, capsys):
    from ai_scratcher import assassin_status
    base, app = server
    (app.root / assassin_status.SERVER_FILE).write_text(json.dumps({"pid": os.getpid(), "port": int(base.rsplit(":", 1)[1]), "token": app.token}))
    assert assassin_status.main(["--root", str(app.root), "--json"]) == 0
    told = json.loads(capsys.readouterr().out)
    assert set(told) == {"roles", "unserved", "chats", "server"} and told["server"]["pid"] == os.getpid()
    assert assassin_status.main(["--root", str(app.root)]) == 0
