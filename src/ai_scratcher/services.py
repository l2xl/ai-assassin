# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""Model services (ORCHESTRATOR-SERVICES): the roles the orchestrator needs a model for, the model ranking giving each its model locators
(ORCHESTRATOR-SERVICES-RANK, -RANK-CHECK), and every call of a role served by the first locator of its list that answers it
(ORCHESTRATOR-SERVICES-FALLBACK); nothing is probed ahead of a call."""

import json
import urllib.request

from . import wirelog

MODEL_ROLES = ("embed", "rerank")
# The kind of model a role needs, as a connection's `serves` names it; an agent role needs `chat`.
KINDS = {"embed": "embedding", "rerank": "reranking"}
CHAT = "chat"
# The model of a locator naming whichever model its connection reports loaded (ORCHESTRATOR-SERVICES-LOADED).
LOADED = "@loaded"
# The locators the ranking gives a role at most.
RANK_LIMIT = 3
SERVICE_TIMEOUT = 60
UNSERVED = "unserved: no configured connection serves {kind}"
NO_RANKING = "no model ranking yet"
# The verdict agent making the ranking, which runs on the model of the chat needing it and is itself no role.
RANK_AGENT = "rank"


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
    if locator["model"] != LOADED:
        return dict(locator)
    connection = connectors.get(locator["connection"])
    if connection is None:
        raise service_error(f"no connection '{locator['connection']}'")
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
    an empty list fails as `NO_RANKING` does."""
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
    raise service_failure(role, tried or [(None, NO_RANKING)])


def offered(connectors):
    """The models the ranking chooses from, per (name, connector) of `connectors` that tells its settings: its chat models and those it
    serves for no chat -- an embedding or reranking model -- each with the kinds it serves, its family, tier, strengths and efforts, `loaded`
    naming the model its listing reports loaded. A connector whose listing fails offers no model."""
    found = []
    for name, connector in connectors.items():
        if not hasattr(connector, "settings"):
            continue
        try:
            told = connector.settings()
        except Exception:  # a listing that does not answer: nothing of it to rank
            continue
        listed = [{**model, "serves": list(model.get("serves") or [CHAT])} for model in told.get("models") or () if isinstance(model, dict)]
        listed += [dict(model) for model in told.get("services") or () if isinstance(model, dict)]
        loaded = next((model["id"] for model in listed if model.get("state") == "loaded" and CHAT in model["serves"]), None)
        found.append({"connection": name, "models": [{"model": model["id"], "serves": model["serves"],
                                                      **{field: model[field] for field in ("family", "tier", "strengths") if field in model},
                                                      **({"efforts": list(model["efforts"])} if model.get("efforts") else {})}
                                                     for model in listed if model.get("id")],
                      **({"loaded": loaded} if loaded else {})})
    return found


def roles_of(agents):
    """The roles to rank: embed and rerank, then every off-context agent of `agents` -- name -> prompt -- but the rank agent, each with the
    kind of model it needs and, for an agent, what it does."""
    return ([{"role": role, "needs": KINDS[role]} for role in MODEL_ROLES]
            + [{"role": name, "needs": CHAT, "agent": agent.description, **({"verdict": True} if agent.schema is not None else {})}
               for name, agent in agents.items() if name != RANK_AGENT])



def rank_data(connections, roles):
    """The data the rank agent judges: the connections offered and the roles to rank, as JSON."""
    return json.dumps({**({"connections": connections} if connections is not None else {}), "roles": roles}, ensure_ascii=False, indent=1)


def checked(answer, connections, roles, ranker):
    """The ranking of the rank agent's `answer` -- {roles: [{role, locators: [{connection, model, effort}]}]} -- checked against the
    `connections` offered: a locator naming a connection not offered, a model it does not offer or one that does not serve the role's kind
    (`@loaded` only for a chat role of a connection reporting one loaded) is left out, a role keeps `RANK_LIMIT` locators at most, and the list of every agent role is closed with
    the `ranker`'s locator. -> {roles: {role: [locator]}, unserved: {role: why}}; a role no connection offered serves is unserved."""
    by_name = {entry["connection"]: entry for entry in connections}
    kinds = lambda entry, model: next((set(m["serves"]) for m in entry["models"] if m["model"] == model), set())
    told = {}
    for entry in (answer.get("roles") if isinstance(answer, dict) and isinstance(answer.get("roles"), list) else ()):
        if isinstance(entry, dict) and isinstance(entry.get("role"), str):
            told.setdefault(entry["role"], entry.get("locators") if isinstance(entry.get("locators"), list) else [])
    ranking, unserved = {}, {}
    for role in roles:
        name, kind = role["role"], role["needs"]
        if not any(kind in model["serves"] for entry in connections for model in entry["models"]):
            unserved[name] = UNSERVED.format(kind=kind)
            ranking[name] = []
            continue
        kept = []
        for locator in locators(told.get(name) or []):
            entry = by_name.get(locator["connection"])
            if entry is None or locator in kept:
                continue
            if locator["model"] == LOADED:
                if kind != CHAT or not entry.get("loaded"):
                    continue
            elif kind not in kinds(entry, locator["model"]):
                continue
            kept.append(locator)
        kept = kept[:RANK_LIMIT]
        if kind == CHAT:
            closing = single_locator(ranker)
            if closing and not any((locator["connection"], locator["model"]) == (closing["connection"], closing["model"]) for locator in kept):
                kept.append(closing)
        if not kept:
            unserved[name] = f"the ranking gave {name} no model of the configured connections"
        ranking[name] = kept
    return {"roles": ranking, "unserved": unserved}


# Texts one embeddings request carries: a model server bounds its batch.
EMBED_BATCH = 32


def service_target(role, connection, model):
    """The role with the locator a call of it went to, as the wire log names it: `embed → local/bge-m3`."""
    return f"{role} → {getattr(connection, 'name', None) or type(connection).__name__}/{model}"


def post(connection, path, body, timeout=SERVICE_TIMEOUT, role=None, model=None, request=None, result=None):
    """The JSON answer of the connection's server to a post of `body` to `path`; a server that does not answer raises `service_error`. With a
    `role` the exchange is recorded in the wire log of the bound turn: `request` -- the body by default -- as sent to the role's locator of
    `model`, then `result(answer)` -- the raw answer by default -- or the failure."""
    config = connection.read_config()
    url = connection.base_url(config) + path
    asked = wirelog.record("request", f"service {role}", service_target(role, connection, model),
                           {"url": f"POST {url}", "body": body if request is None else request}) if role else None
    request_ = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                      headers={"Content-Type": "application/json", **connection.auth(connection.api_key(config))})
    try:
        with connection.open(request_, timeout, config) as response:
            answer = json.loads(response.read())
    except (OSError, ValueError) as err:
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
        scores = [0.0] * len(texts)
        try:
            for row in answer["results"]:
                scores[row["index"]] = float(row["relevance_score"])
        except (KeyError, TypeError, IndexError, ValueError):
            raise service_error("no scores in the answer of /rerank") from None
        return scores
    return rerank
