"""OpenCode local gateway client: generate/text only, JSON tool shim, no session route."""
import asyncio

import pytest

from services.opencode_llm import (
    GENERATE_PATH,
    MODELS_PATH,
    OpenCodeError,
    collect_model_tags,
    complete,
    generate_text,
    list_chat_models,
    parse_tool_calls,
)


def test_paths_are_stateless():
    assert GENERATE_PATH == "/api/experimental/generate/text"
    assert MODELS_PATH == "/api/model"
    assert "session" not in GENERATE_PATH
    assert "session" not in MODELS_PATH


def test_parse_tool_calls_accepts_only_the_json_object():
    assert parse_tool_calls(
        '{"tool_calls":[{"name":"list_report_sources","arguments":{}}]}'
    ) == [{"name": "list_report_sources", "arguments": {}}]
    fenced = '```json\n{"tool_calls":[{"name":"get_ar_aging","arguments":{"as_of":"2026-01-01"}}]}\n```'
    parsed = parse_tool_calls(fenced)
    assert parsed[0]["name"] == "get_ar_aging"
    assert parsed[0]["arguments"]["as_of"] == "2026-01-01"
    # Prose around JSON is the assistant's text, not a tool call.
    assert parse_tool_calls('Sure. {"tool_calls":[{"name":"get_ar_aging","arguments":{}}]}') is None
    assert parse_tool_calls("Cash on hand is 10.") is None
    assert parse_tool_calls('{"tool_calls":[],"note":"none"}') is None
    assert parse_tool_calls('{"tool_calls":[{"arguments":{}}]}') is None


def test_collect_model_tags_skips_non_chat():
    payload = {
        "data": [
            {"providerID": "ollama", "modelID": "qwen3.5", "type": "chat", "name": "Qwen", "capabilities": {}},
            {"providerID": "ollama", "modelID": "embed", "type": "embedding", "name": "E", "capabilities": {}},
        ]
    }
    assert collect_model_tags(payload) == ["ollama/qwen3.5"]
    mapped = {"ollama": {"qwen3.5": {"name": "Qwen", "capabilities": {"tools": False}}}}
    assert collect_model_tags(mapped) == ["ollama/qwen3.5"]


def test_generate_text_posts_stateless_endpoint(monkeypatch):
    posts = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"data": {"text": "hello"}}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            assert kwargs.get("follow_redirects") is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            posts.append((url, kwargs))
            return FakeResp()

    monkeypatch.setattr("services.opencode_llm.httpx.AsyncClient", FakeClient)
    text = asyncio.run(generate_text(
        base_url="http://127.0.0.1:4096/",
        username="local-user",
        password="password123",
        model="opencode/ollama/qwen3.5",
        prompt="hi",
    ))
    assert text == "hello"
    url, kwargs = posts[0]
    assert url == "http://127.0.0.1:4096/api/experimental/generate/text"
    assert "session" not in url
    assert kwargs["json"]["model"] == {"providerID": "ollama", "id": "qwen3.5"}
    assert kwargs["auth"] == ("local-user", "password123")


def test_generate_text_omits_auth_without_password(monkeypatch):
    posts = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"text": "ok"}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, **kwargs):
            posts.append(kwargs)
            return FakeResp()

    monkeypatch.setattr("services.opencode_llm.httpx.AsyncClient", FakeClient)
    text = asyncio.run(generate_text(
        base_url="http://localhost:4096",
        username="opencode",
        password=None,
        model="opencode/opencode/big-pickle",
        prompt="hi",
    ))
    assert text == "ok"
    assert posts[0]["auth"] is None
    assert posts[0]["json"]["model"] == {"providerID": "opencode", "id": "big-pickle"}


def test_generate_text_rejects_metadata_address():
    with pytest.raises(OpenCodeError, match="metadata|private"):
        asyncio.run(generate_text(
            base_url="http://169.254.169.254",
            username="opencode",
            password=None,
            model="opencode/ollama/qwen3.5",
            prompt="hi",
        ))


def test_list_chat_models_gets_model_route(monkeypatch):
    gets = []

    class FakeResp:
        status_code = 200

        def json(self):
            return {"data": [{"providerID": "ollama", "modelID": "qwen3.5", "type": "chat", "name": "Q"}]}

    class FakeClient:
        def __init__(self, *args, **kwargs):
            assert kwargs.get("follow_redirects") is False

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, **kwargs):
            gets.append((url, kwargs))
            return FakeResp()

    monkeypatch.setattr("services.opencode_llm.httpx.Client", FakeClient)
    tags = list_chat_models(
        base_url="http://127.0.0.1:4096",
        username="opencode",
        password=None,
    )
    assert tags == ["ollama/qwen3.5"]
    assert gets[0][0] == "http://127.0.0.1:4096/api/model"
    assert "session" not in gets[0][0]


def test_complete_turns_tool_json_into_a_tool_call_chunk(monkeypatch):
    async def fake_generate_text(**kwargs):
        assert "/api/session" not in kwargs["prompt"]
        return '{"tool_calls":[{"name":"list_report_sources","arguments":{}}]}'

    monkeypatch.setattr("services.opencode_llm.generate_text", fake_generate_text)

    async def run():
        stream = await complete(
            model="opencode/ollama/qwen3.5",
            base_url="http://127.0.0.1:4096",
            username="opencode",
            password=None,
            messages=[{"role": "user", "content": "what can I query?"}],
            tools=[{"type": "function", "function": {"name": "list_report_sources", "description": "sources", "parameters": {}}}],
            stream=True,
        )
        return [chunk async for chunk in stream]

    chunks = asyncio.run(run())
    delta = chunks[0].choices[0].delta
    assert chunks[0].choices[0].finish_reason == "tool_calls"
    assert delta.tool_calls[0].function.name == "list_report_sources"
    assert delta.content is None


def test_complete_keeps_chatty_text_as_text(monkeypatch):
    async def fake_generate_text(**kwargs):
        return 'Here is the figure. {"tool_calls":[{"name":"list_report_sources","arguments":{}}]}'

    monkeypatch.setattr("services.opencode_llm.generate_text", fake_generate_text)

    async def run():
        stream = await complete(
            model="opencode/ollama/qwen3.5",
            base_url="http://127.0.0.1:4096",
            username="opencode",
            password=None,
            messages=[{"role": "user", "content": "balance?"}],
            tools=[{"type": "function", "function": {"name": "list_report_sources", "description": "sources", "parameters": {}}}],
            stream=True,
        )
        return [chunk async for chunk in stream]

    chunks = asyncio.run(run())
    assert chunks[0].choices[0].finish_reason == "stop"
    assert "Here is the figure" in chunks[0].choices[0].delta.content
    assert chunks[0].choices[0].delta.tool_calls is None
