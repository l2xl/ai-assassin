# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Model services (ORCHESTRATOR-SERVICES): compatible locators in inventory order (ORCHESTRATOR-SERVICES-RANK, -RANK-CHECK),
with each call served by the first locator that answers (ORCHESTRATOR-SERVICES-FALLBACK)."""

import json
import urllib.request

from . import wirelog
from .synthetic import connection_error

MODEL_ROLES = ("embed", "rerank")
# The kind of model a role needs, as a connection's `serves` names it; an agent role needs `chat`.
KINDS = {"embed": "embedding", "rerank": "reranking"}
CHAT = "chat"
# The model of a locator naming whichever model its connection reports loaded (ORCHESTRATOR-SERVICES-LOADED).
LOADED = "@loaded"
SERVICE_TIMEOUT = 60
UNSERVED = "unserved: no configured connection serves {kind}"


class service_error(Exception):
    """A locator that does not answer: the fault a call of a role met on it."""


class service_failure(Exception):
    """A call of `role` that every locator of its list failed, `tried` holding (locator, fault) of each."""

    def __init__(self, role, tried):
        self.role, self.tried = role, list(tried)
        super().__init__(failure_line(role, self.tried))


def served_kinds(entry):
    """The kinds the connection settings `entry` serve: those its `serves` names -- a kind or a list of them -- else `chat` alone."""
    serves = entry.get("serves") if isinstance(entry, dict) else None
    if serves is None:
        return {CHAT}
    return set([serves] if isinstance(serves, str) else [kind for kind in serves if isinstance(kind, str)] if isinstance(serves, list) else [])


def serves_chat(entry):
    """Whether the connection settings `entry` serve chat: one naming `serves` -- a kind or a list of them -- without `chat` is offered to no chat."""
    return CHAT in served_kinds(entry)


def single_locator(entry):
    if isinstance(entry, dict) and all(isinstance(entry.get(key), str) and entry[key].strip() for key in ("connection", "model")):
        return {"connection": entry["connection"], "model": entry["model"],
                **({"effort": entry["effort"]} if isinstance(entry.get("effort"), str) and entry["effort"].strip() else {})}
    return None


def locators(entry):
    """The model locators of an entry, best first: one locator, or every entry of a list naming a connection and a model -- the others
    skipped -- each as {connection, model} with its `effort` where it names one; [] while it names none."""
    return [locator for item in (entry if isinstance(entry, list) else [entry]) if (locator := single_locator(item))]


def resolve_locator(connectors, locator):
    """The locator with the model it names now: a `LOADED` one takes the model its connection of `connectors` reports loaded, asked anew at this
    call, any other is itself; no such connection or no model loaded raises `service_error`."""
    connection = connectors.get(locator["connection"])
    if connection is None:
        raise service_error(f"no connection '{locator['connection']}'")
    if locator["model"] != LOADED:
        return dict(locator)
    model = getattr(connection, "loaded_model", lambda: None)()
    if not model:
        raise service_error(f"no model loaded on '{locator['connection']}'")
    return {**locator, "model": model}


def locator_name(locator):
    return f"{locator['connection']}/{locator['model']}" if locator else "?"


def failure_line(role, tried):
    """The role and every model locator its call was tried on with the fault met there: `rerank → a/m: refused, → b/n: no model 'x'`; a
    role with no locator is `role: <fault>`."""
    return role + ",".join(f" → {locator_name(locator)}: {error}" if locator else f": {error}" for locator, error in tried)


def serve(role, listed, call, resolve=dict, errors=(Exception,), on_served=None):
    """The answer of `call(locator)` on the first locator of `listed` that answers it, each resolved at the call (`resolve`): a call failing
    with one of `errors` -- or a locator not resolved -- is made again on the next one, every failure recorded in the wire log of the bound
    turn; `on_served(locator)` is told the one that answered. With every locator failed raises `service_failure` naming each with its fault;
    an empty list names the missing kind."""
    tried = []
    for locator in listed:
        try:
            resolved = resolve(locator)
            answer = call(resolved)
        except (service_error, *errors) as err:
            fault = str(err) or type(err).__name__
            tried.append((locator, fault))
            following = listed[len(tried)] if len(tried) < len(listed) else None
            wirelog.failure(f"service {role}", fault, locator=locator, moved_to=following)
            continue
        if on_served:
            on_served(resolved)
        return answer
    raise service_failure(role, tried or [(None, UNSERVED.format(kind=KINDS.get(role, CHAT)))])


def offered(connectors):
    """The current chat and utility model inventory, in listing order; a failed listing contributes no candidates."""
    found = []
    for name, connector in connectors.items():
        if not hasattr(connector, "settings"):
            continue
        try:
            told = connector.settings()
        except Exception:
            continue
        if not isinstance(told, dict):
            continue
        models = []
        for section in ("models", "services"):
            for model in told.get(section) or ():
                if not isinstance(model, dict) or not isinstance(model.get("id"), str) or not model["id"].strip():
                    continue
                kinds = served_kinds(model if model.get("serves") is not None else told)
                if section == "services":  # this listing is for models serving no chat
                    kinds.discard(CHAT)
                models.append({"model": model["id"], "serves": sorted(kinds)})
        found.append({"connection": name, "models": models})
    return found


def roles_of(agents):
    """List model requirements for utilities and off-context agents. Orchestrator agents use the originating chat's model."""
    return ([{"role": role, "needs": KINDS[role]} for role in MODEL_ROLES]
            + [{"role": name, "needs": CHAT} for name, agent in agents.items() if not getattr(agent, "schema", None)])


def routes(connections, roles):
    """Resolve each role from the inventory in connection and model listing order, without calling a model."""
    by_kind = {}
    for entry in connections:
        for model in entry["models"]:
            locator = {"connection": entry["connection"], "model": model["model"]}
            for kind in served_kinds(model):
                listed = by_kind.setdefault(kind, [])
                if locator not in listed:
                    listed.append(locator)
    listed = {role["role"]: list(by_kind.get(role["needs"], ())) for role in roles}
    unserved = {role["role"]: UNSERVED.format(kind=role["needs"]) for role in roles if not listed[role["role"]]}
    return {"roles": listed, "unserved": unserved}


# Texts one embeddings request carries: a model server bounds its batch.
EMBED_BATCH = 32


def service_target(role, connection, model):
    """The role with the locator a call of it went to, as the wire log names it: `embed → local/bge-m3`."""
    return f"{role} → {getattr(connection, 'name', None) or type(connection).__name__}/{model}"


def post(connection, path, body, timeout=SERVICE_TIMEOUT, role=None, model=None, request=None, result=None):
    """The JSON answer of the connection's server to a post of `body` to `path`; a server that does not answer raises `service_error`. With a
    `role` the exchange is recorded in the wire log of the bound turn: `request` -- the body by default -- as sent to the role's locator of
    `model`, then `result(answer)` -- the raw answer by default -- or the failure."""
    if hasattr(connection, "setup") and hasattr(connection, "model_key"):
        config, models = connection.setup()
        key = connection.model_key(config, models.get(model))
    else:
        config = connection.read_config()
        key = connection.api_key(config)
    url = connection.base_url(config) + path
    asked = wirelog.record("request", f"service {role}", service_target(role, connection, model),
                           {"url": f"POST {url}", "body": body if request is None else request}) if role else None
    request_ = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                      headers={"Content-Type": "application/json", **connection.auth(key)})
    try:
        with connection.open(request_, timeout, config) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError, connection_error) as err:
        message = str(getattr(err, "reason", None) or err)
        if role:
            wirelog.failure(f"service {role}", message, answers=asked)
        raise service_error(message) from None
    if role:
        try:
            told = answer if result is None else result(answer)
        except Exception:
            told = answer
        wirelog.record("response", service_target(role, connection, model), f"service {role}", told, answers=asked)
    return answer


def vector_summary(answer):
    """What the wire log keeps of an embeddings answer: the count and dimension of its vectors, never the vectors."""
    rows = answer.get("data") if isinstance(answer, dict) and isinstance(answer.get("data"), list) else []
    first = rows[0].get("embedding") if rows and isinstance(rows[0], dict) else None
    return {"count": len(rows), "dimension": len(first) if isinstance(first, list) else None}


def embedder(connection, model):
    """The `embed(texts)` of the dense signal over the embeddings of `model` on the connection: one vector per text, in the texts' order."""
    def embed(texts):
        texts, vectors = list(texts), []
        for start in range(0, len(texts), EMBED_BATCH):
            batch = texts[start:start + EMBED_BATCH]
            answer = post(connection, "/embeddings", {"model": model, "input": batch}, role="embed", model=model,
                          request={"model": model, "count": len(batch), "input": batch}, result=vector_summary)
            try:
                vectors += [row["embedding"] for row in sorted(answer["data"], key=lambda row: row.get("index", 0))]
            except (KeyError, TypeError, AttributeError):
                raise service_error("no embeddings in the answer of /embeddings") from None
        return vectors
    return embed


def cached(embed, cache):
    """`embed` keeping every vector it computes in `cache` -- text -> vector -- so that a text it has seen is never embedded again."""
    def embed_cached(texts):
        texts = list(texts)
        missing = list(dict.fromkeys(text for text in texts if text not in cache))
        if missing:
            vectors = embed(missing)
            if len(vectors) != len(missing):
                raise ValueError(f"the embedding returned {len(vectors)} vectors for {len(missing)} texts")
            cache.update(zip(missing, vectors))
        return [cache[text] for text in texts]
    return embed_cached


def reranker(connection, model):
    """The `rerank(message, statements)` of the rerank signal over the reranker `model` on the connection: one score per statement, in order."""
    def rerank(message, texts):
        texts = list(texts)
        answer = post(connection, "/rerank", {"model": model, "query": message, "documents": texts}, role="rerank", model=model)
        scores = [None] * len(texts)
        try:
            rows = answer["results"]
            if not isinstance(rows, list) or len(rows) != len(texts):
                raise service_error("expected one result per document in the answer of /rerank")
            for row in rows:
                index = row["index"]
                if type(index) is not int or not 0 <= index < len(scores) or scores[index] is not None:
                    raise service_error("invalid or duplicate document index in the answer of /rerank")
                scores[index] = float(row["relevance_score"])
        except (KeyError, TypeError, IndexError, ValueError):
            raise service_error("no scores in the answer of /rerank") from None
        return scores
    return rerank
