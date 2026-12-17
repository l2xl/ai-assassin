# AI Assassin
# Copyright (c) 2026 l2xl (l2xl/at/proton.me)
# Distributed under the Intellectual Property Reserve License, v2 (IPRL)

"""The library as the functions of an OpenAI chat completion -- [SYNTHETIC-PROMPTS-FUNCTIONS], [OPEN-AI-API-TOOLS] and
[OPEN-AI-API-TOOLS-FALLBACK].

Every dispatch goes to the fake OpenAI-compatible server of the API connection tests, which streams the tool calls of a response the
way the chat completions API does: the name once, the arguments in pieces."""

import json

import pytest

import api_connection
import synthetic
from test_api_connection import chunk, connection, fake  # noqa: F401 -- the fake server and the connection fixtures


def tool_chunk(index, call_id=None, name=None, arguments=None):
    """One `data:` payload of the stream: a delta of the tool call at `index`, its id and name opening it, its arguments in pieces."""
    function = {**({"name": name} if name is not None else {}), **({"arguments": arguments} if arguments is not None else {})}
    piece = {"index": index, **({"id": call_id, "type": "function"} if call_id else {}), "function": function}
    return {"id": "chatcmpl-1", "object": "chat.completion.chunk", "choices": [{"index": 0, "delta": {"tool_calls": [piece]}}]}


@pytest.mark.syngate("SYNTHETIC-PROMPTS-FUNCTIONS")
def test_function_declarations_give_every_call_of_the_library_its_own_function_with_described_fields():
    library = synthetic.load_prompts()
    functions = {tool["function"]["name"]: tool["function"] for tool in synthetic.function_tools(library)}
    assert all(tool["type"] == "function" for tool in synthetic.function_tools(library))
    assert sorted(functions) == sorted(synthetic.library_calls(library))  # one function per call, named as the call
    declared = set()
    for entry in library.values():
        for name, spec in (entry.calls or {}).items() if entry.kind == "tool" else ():
            assert spec.get("description")  # each call states what it does itself, the alternatives of one grep too
            if name in declared:
                continue  # the first of the alternatives sharing a call name declares it
            declared.add(name)
            function = functions[name]
            assert function["description"] == spec["description"]
            parameters = function["parameters"]
            assert parameters["type"] == "object" and parameters["additionalProperties"] is False and "tool" not in parameters["properties"]
            assert parameters["required"] == list(spec.get("required") or ())
            assert all(field in parameters["properties"] for field in parameters["required"])
    git = functions["git"]["parameters"]
    assert git["required"] == ["command"] and git["properties"]["command"]["type"] == "string"
    assert git["properties"]["command"]["description"] and git["properties"]["path"]["description"]  # the fields are told apart by their texts
    assert functions["websurf"]["parameters"]["properties"]["action"]["enum"] == ["open", "close", "status", "query", "screenshot", "fill", "mouse", "wait"]
    skills = [entry for entry in library.values() if entry.kind == "skill" and not entry.default]
    name = functions["skill"]["parameters"]["properties"]["name"]
    assert name["enum"] == [entry.name for entry in skills] and all(entry.description in name["description"] for entry in skills)
    agents = [entry for entry in library.values() if entry.kind == "agent" and entry.schema is None and not entry.user_only]
    offered = functions["agent"]["parameters"]["properties"]["name"]["description"]
    assert agents and all(f"{entry.name}: " in offered for entry in agents)
    assert library["chat"].user_only
    assert not any(f"{entry.name}: " in json.dumps(functions["agent"]) for entry in library.values() if entry.kind == "agent" and entry not in agents)
    native = next(shape for shape in synthetic.claude_call_shapes(library) if shape["properties"]["tool"]["const"] == "agent")
    assert set(native["properties"]["name"]["enum"]) == {entry.name for entry in agents}
    commit = synthetic.agent_library(library["commit"], library)
    assert sorted(tool["function"]["name"] for tool in synthetic.function_tools(commit)) == sorted(synthetic.library_calls(commit))


@pytest.mark.syngate("OPEN-AI-API-TOOLS")
def test_the_offered_library_goes_as_the_tools_of_the_request_and_its_tool_calls_are_the_answers_batch(connection):
    fake, connector, _ = connection
    library = synthetic.load_prompts()
    seed = synthetic.default_prompt(library)
    fake.answer = [chunk(content="Checking."), tool_chunk(0, "call_1", "git", ""), tool_chunk(0, arguments='{"command":'), tool_chunk(0, arguments='"status"}'),
                   tool_chunk(1, "call_2", "list", '{"path": "src", "depth": null}'), chunk(usage={"prompt_tokens": 9, "completion_tokens": 3})]
    answer, session = connector.dispatch(seed, "Look.", model="gpt-5.5", library=library)
    assert answer == {"kind": "calls", "text": "Checking.", "calls": [{"tool": "git", "command": "status"}, {"tool": "list", "path": "src"}]}
    body = fake.chats()[-1]["body"]
    assert body["tools"] == synthetic.function_tools(library) and "response_format" not in body  # the library is declared, no answer envelope asked for
    system = body["messages"][0]["content"]
    section = system.split("# Text answer\n")[1].split("\n# ")[0]
    assert "functions of this request" in section and "```syngate" not in section and '{"kind"' not in section
    assert synthetic.parse_reply(answer, synthetic.library_calls(library)) == ("calls", answer["calls"])
    # the history keeps the response's text alone: two messages to a round, no tool messages, no written form of a call
    fake.answer = [chunk(content="Done.")]
    assert connector.dispatch(seed, "Results.", model="gpt-5.5", session=session, library=library)[0] == "Done."  # no tool call is the reply
    sent = fake.chats()[-1]["body"]["messages"]
    assert [message["role"] for message in sent] == ["system", "user", "assistant", "user"] and not any("tool_calls" in message for message in sent)
    assert sent[2]["content"] == "Checking."
    # a response of calls alone leaves a neutral line naming no call
    fake.answer = [tool_chunk(0, "call_7", "git", '{"command": "status"}')]
    _, bare = connector.dispatch(seed, "Silent.", model="gpt-5.5", library=library)
    line = connector.read_session(bare)[1]["content"]
    assert line.strip() and not any(word in line for word in ("Called", "git", "status", "{"))
    # the broken-arguments answer keeps no call either
    assert str(api_connection.function_answer("Hm.", [("git", "{bad")])) == "Hm."
    assert "Called" not in str(api_connection.function_answer("", [("git", "[1]")]))
    # a response made of tool calls alone is an answer, not an empty one
    fake.answer = [tool_chunk(0, "call_3", "query", '{"uid": "ROOT"}')]
    assert connector.dispatch(seed, "Again.", model="gpt-5.5", library=library)[0] == {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}
    # arguments that are no JSON object refuse the answer with the reason, the calls of the batch unrun
    for arguments in ('{"command": "stat', '["status"]'):
        fake.answer = [tool_chunk(0, "call_4", "git", arguments)]
        broken = connector.dispatch(seed, "Again.", model="gpt-5.5", library=library)[0]
        with pytest.raises(synthetic.protocol_error, match="arguments of the git function"):
            synthetic.split_reply(broken)
    # a model leaking its call as content still has the fenced block read, and an unknown function is refused by the call check
    fake.answer = [chunk(content='```syngate\n[{"tool": "query", "uid": "ROOT"}]\n```')]
    assert synthetic.parse_reply(connector.dispatch(seed, "Again.", model="gpt-5.5", library=library)[0]) == ("calls", [{"tool": "query", "uid": "ROOT"}])
    fake.answer = [tool_chunk(0, "call_5", "StructuredOutput", '{"kind": "text"}')]
    with pytest.raises(synthetic.protocol_error, match="unknown tree call .StructuredOutput."):
        synthetic.parse_reply(connector.dispatch(seed, "Again.", model="gpt-5.5", library=library)[0], synthetic.library_calls(library))
    # an off-context agent declares the functions of its own tools alone
    commit = library["commit"]
    fake.answer = [tool_chunk(0, "call_6", "git", '{"command": "status"}')]
    connector.dispatch(synthetic.agent_prompt(commit, library), "Commit.", model="gpt-5.5", agent=commit, library=library)
    assert fake.chats()[-1]["body"]["tools"] == synthetic.function_tools(synthetic.agent_library(commit, library, "text"))
    # The orchestrator receives the agent's JSON through the response format, without functions.
    verdict = library["match"]
    fake.answer = [chunk(content="{}")]
    connector.dispatch("system", "Judge.", model="gpt-5.5", agent=verdict, library=library)
    assert "tools" not in fake.chats()[-1]["body"] and "response_format" in fake.chats()[-1]["body"]


@pytest.mark.syngate("OPEN-AI-API-TOOLS-FALLBACK")
def test_refused_tools_send_the_request_again_in_the_schema_forms_and_the_model_keeps_the_form_that_served(connection):
    fake, connector, entry = connection
    entry["models"] = ["gpt-5.5", "local", "other"]
    library = synthetic.load_prompts()
    seed = synthetic.default_prompt(library)
    calls = {"kind": "calls", "calls": [{"tool": "query", "uid": "ROOT"}]}
    jinja = (500, json.dumps({"error": {"message": "tools param requires --jinja flag", "type": "server_error"}}))
    fake.answers = [jinja, [chunk(content=json.dumps(calls))]]
    assert connector.dispatch(seed, "Hi.", model="local", library=library)[0] == calls
    first, second = fake.chats()
    assert "tools" in first["body"] and "response_format" not in first["body"]
    assert "tools" not in second["body"] and second["body"]["response_format"]["json_schema"]["name"] == "answer"
    assert "functions of this request" not in second["body"]["messages"][0]["content"] and '{"kind": "calls"' in second["body"]["messages"][0]["content"]
    connector.dispatch(seed, "Again.", model="local", library=library)
    assert len(fake.chats()) == 3 and "tools" not in fake.chats()[-1]["body"]  # the schema form kept for the model
    refused = (400, json.dumps({"error": {"message": "Invalid parameter: 'tools[3].function.parameters' is not valid under any of the given schemas"}}))
    event = json.dumps({"error": {"message": "unsupported parameter: tools", "type": "invalid_request_error"}})
    fake.answers = [refused, ["event: error\ndata: " + event + "\n\n"], [chunk(content="Plain.")]]
    assert connector.dispatch(seed, "Hi.", model="gpt-5.5", library=library)[0] == "Plain."  # a refused one form after the other
    assert [("tools" in request["body"], "response_format" in request["body"]) for request in fake.chats()[3:]] == [(True, False), (False, True), (False, True)]
    fake.answers = [(400, json.dumps({"error": {"message": "max_tokens is too large"}}))]
    with pytest.raises(synthetic.connection_error, match="max_tokens is too large"):
        connector.dispatch(seed, "Hi.", model="other", library=library)
    assert len(fake.chats()) == 7  # any other refusal fails the turn at once
    entry["tools"] = False
    fake.answer = [chunk(content="Plain.")]
    connector.dispatch(seed, "Hi.", model="other", library=library)
    assert len(fake.chats()) == 8 and "tools" not in fake.chats()[-1]["body"] and "response_format" in fake.chats()[-1]["body"]  # off: the schema forms from the start
