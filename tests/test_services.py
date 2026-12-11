# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""ORCHESTRATOR-SERVICES: the model services' roles, the model ranking giving each its locators (ORCHESTRATOR-SERVICES-RANK, -RANK-CHECK),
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


class Ranker(Heard):
    """A chat connection whose rank agent answers `ranking`, every other agent plain text; it also serves an embedding model."""

    def __init__(self, ranking):
        super().__init__()
        self.ranking = ranking

    def settings(self):
        return {**super().settings(), "services": [{"id": "bge-m3", "name": "bge-m3", "serves": ["embedding"], "family": "bge"}]}

    def dispatch(self, context, text, *args, agent=None, **kwargs):
        if agent is not None and agent.name == services.RANK_AGENT:
            self.heard.append({"context": context, "text": text, "model": kwargs.get("model"), "agent": agent.name})
            return self.ranking, None
        return super().dispatch(context, text, *args, agent=agent, **kwargs)


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-SERVES")
def test_served_kinds_in_chat_settings_and_ranking():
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
def test_the_roles_are_embed_rerank_and_every_off_context_agent_but_the_rank_agent(app):
    from ai_scratcher import synthetic
    roles = services.roles_of(synthetic.load_agents())
    names = [role["role"] for role in roles]
    assert names[:2] == ["embed", "rerank"] and {"match", "scan", "prune", "commit", "explore"} <= set(names) and services.RANK_AGENT not in names
    assert {role["role"]: role["needs"] for role in roles}["embed"] == "embedding" and all(role["needs"] == "chat" for role in roles[2:])
    assert all(role.get("verdict") for role in roles if role["role"] in ("match", "scan", "prune"))


@pytest.mark.real_ranking
@pytest.mark.syngate("ORCHESTRATOR-SERVICES-RANK")
def test_the_rank_agent_ranks_on_the_chat_model_once_per_configuration(app):
    answer = {"roles": [{"role": "scan", "locators": [{"connection": "ranker", "model": "model-b", "effort": None}]},
                        {"role": "embed", "locators": [{"connection": "ranker", "model": "bge-m3", "effort": None}]}]}
    app.connectors = {"ranker": (ranker := Ranker(answer))}
    made = app.ranked({"connector": "ranker", "model": "model-a", "effort": "low"})
    assert [entry["agent"] for entry in ranker.heard] == [services.RANK_AGENT] and ranker.heard[0]["model"] == "model-a"
    told = json.loads(ranker.heard[0]["text"].split("\n", 1)[1].rsplit("\n", 1)[0])  # the fenced data: connections and roles
    assert told["connections"][0]["connection"] == "ranker" and {role["role"] for role in told["roles"]} >= {"embed", "scan"}
    assert made["roles"]["scan"][0] == {"connection": "ranker", "model": "model-b"} and made["roles"]["embed"] == [{"connection": "ranker", "model": "bge-m3"}]
    assert made["by"] == {"connection": "ranker", "model": "model-a", "effort": "low"}
    assert app.ranked() is made and len(ranker.heard) == 1  # kept: no second ranking
    app.write_settings("connections", {"new": {"base_url": "http://127.0.0.1:1/v1", "models": ["m"]}})  # the configuration changed
    app.ranked()
    assert len(ranker.heard) == 2 and ranker.heard[1]["model"] == "model-a"  # ranked anew, on the model that ranked last


@pytest.mark.syngate("ORCHESTRATOR-SERVICES-RANK-CHECK")
def test_the_ranking_keeps_offered_models_of_the_kind_closes_agents_with_the_ranker_and_names_unserved_roles():
    connections = [{"connection": "a", "models": [{"model": "chat-1", "serves": ["chat"]}, {"model": "emb", "serves": ["embedding"]}], "loaded": "chat-1"},
                   {"connection": "b", "models": [{"model": "chat-2", "serves": ["chat"]}]}]
    roles = [{"role": "embed", "needs": "embedding"}, {"role": "rerank", "needs": "reranking"}, {"role": "scan", "needs": "chat"}]
    answer = {"roles": [{"role": "embed", "locators": [{"connection": "a", "model": "chat-1"}, {"connection": "a", "model": "emb"}]},
                        {"role": "scan", "locators": [{"connection": "gone", "model": "x"}, {"connection": "b", "model": "nope"},
                                                      {"connection": "a", "model": services.LOADED}, {"connection": "b", "model": "chat-2"},
                                                      {"connection": "a", "model": "chat-1"}, {"connection": "b", "model": "chat-2", "effort": "low"}]}]}
    made = services.checked(answer, connections, roles, {"connection": "b", "model": "chat-2"})
    assert made["roles"]["embed"] == [{"connection": "a", "model": "emb"}]  # a chat model serves no embedding
    assert made["roles"]["scan"][:3] == [{"connection": "a", "model": services.LOADED}, {"connection": "b", "model": "chat-2"}, {"connection": "a", "model": "chat-1"}]
    assert len(made["roles"]["scan"]) == 3  # at most three, the ranker already among them
    assert made["roles"]["rerank"] == [] and "reranking" in made["unserved"]["rerank"]
    alone = services.checked({"roles": []}, connections, roles, {"connection": "b", "model": "chat-2"})
    assert alone["roles"]["scan"] == [{"connection": "b", "model": "chat-2"}]  # the ranker closes every agent role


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
    with pytest.raises(services.service_failure, match=services.NO_RANKING):
        services.serve("embed", [], call)


@pytest.mark.parametrize('role', ['embed', 'rerank'])
def test_utility_call_falls_back_on_bad_ca_and_sends_the_selected_models_key(app, tmp_path, monkeypatch, role):
    from ai_scratcher.api_connection import api_connection
    ranked(app, {role: [EMBED, BACKUP]})
    config = {'base_url': 'https://offline.invalid/v1', 'api_key': 'shared',
              'models': [{'id': 'other', 'api_key': 'other-key'}, {'id': 'small', 'api_key': 'utility-key'}]}
    bad = api_connection('emb', cwd=tmp_path, config=lambda: {**config, 'ca': 'missing.pem'})
    good = api_connection('cpu', config=lambda: config)
    app.connectors = {'emb': bad, 'cpu': good}
    app.ranked({'connector': 'emb', 'model': 'any'})
    requests = []

    def respond(request, **kwargs):
        requests.append((request.full_url, json.loads(request.data)['model'], request.get_header('Authorization')))
        answer = {'data': [{'index': 0, 'embedding': [0.75]}]} if role == 'embed' else {'results': [{'index': 0, 'relevance_score': 0.75}]}
        return io.BytesIO(json.dumps(answer).encode())

    monkeypatch.setattr('urllib.request.urlopen', respond)
    def measure():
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
    app.ranked({"connector": "emb", "model": "any"})  # a stub ranker: the fixed ranking above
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
def test_the_diagnosis_names_the_ranking_its_failure_and_every_chat_not_idle(app):
    from ai_scratcher import assassin_status
    app.connectors = {"heard": Heard()}
    assert app.services_state()["ranking"] is None
    ranked(app, {"embed": EMBED, "default": {"connection": "heard", "model": "model-a"}})
    app.ranked({"connector": "heard", "model": "model-a"})
    app.chats["ROOT"] = chat = app._chat("ROOT")
    chat.queue.append({"text": "Meanwhile."})
    found = app.services_state()
    assert found["ranking"]["roles"]["embed"] == [EMBED] and found["ranking"]["by"] == {"connection": "heard", "model": "model-a"}
    assert found["failure"] is None and found["chats"]["ROOT/1"]["queue"] == ["Meanwhile."]
    out = io.StringIO()
    assassin_status.report(found, out)
    text = out.getvalue()
    assert "model ranking: by heard/model-a" in text and "✓ embed → emb/bge-m3" in text and "queued: Meanwhile." in text
    app.ranking, app.ranking_failure = None, {"by": {}, "error": "heard/model-a: refused", "at": 0}
    out = io.StringIO()
    assassin_status.report(app.services_state(), out)
    assert "none yet" in out.getvalue() and "last ranking FAILED — heard/model-a: refused" in out.getvalue()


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
    assert told["ranking"] is None and "version" not in told and told["server"]["pid"] == os.getpid()
    app.ranking_failure = {"by": {}, "error": "refused", "at": 0}
    assert assassin_status.main(["--root", str(app.root)]) == 3  # the last ranking failed
