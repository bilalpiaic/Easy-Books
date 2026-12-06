"""#117 completion — SSE chat: event sequence, persistence, rate limit, pre-stream errors.

litellm.acompletion is mocked; no network calls."""
import json

from fastapi.testclient import TestClient


def _signup(client, email):
    client.post("/api/auth/signup", json={
        "email": email, "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    r = client.post("/api/auth/login", data={"username": email, "password": "password123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _install_ai(client, auth):
    r = client.post("/api/modules/ai_assistant/install", headers=auth)
    assert r.status_code in (200, 201), r.text


def _new_session(client, auth) -> int:
    return client.post("/api/ai/sessions", headers=auth, json={}).json()["id"]


def _setup(client, email, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, email)
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_openai": "sk-test"})
    return auth, _new_session(client, auth)


# ── litellm stream fakes (OpenAI chunk shape) ────────────────────────────────

class _Fn:
    def __init__(self, name=None, arguments=None):
        self.name = name
        self.arguments = arguments

class _ToolCallDelta:
    def __init__(self, index, id=None, name=None, arguments=None):
        self.index = index
        self.id = id
        self.function = _Fn(name, arguments)

class _Delta:
    def __init__(self, content=None, tool_calls=None):
        self.content = content
        self.tool_calls = tool_calls

class _Choice:
    def __init__(self, content=None, tool_calls=None, finish_reason=None):
        self.delta = _Delta(content, tool_calls)
        self.finish_reason = finish_reason

class _Chunk:
    def __init__(self, **kw):
        self.choices = [_Choice(**kw)]


def _stream_from(chunks):
    async def gen():
        for c in chunks:
            yield c
    return gen()


def _events(resp_text_lines):
    out = []
    for line in resp_text_lines:
        if line.startswith("data: "):
            out.append(json.loads(line[len("data: "):]))
    return out


# ── triage fake (plain non-streaming completion shape) ───────────────────────
# The pipeline now makes a cheap-tier, non-streaming (stream=False) triage
# call before the specialist's streaming tool loop. These fakes let each
# test's mock branch on kwargs["stream"] and return a plain completion object
# for triage without disturbing the streaming-call fixtures/assertions below,
# which is why "calls"/"captured"/"responses" in each test only ever track
# the specialist (streaming) call(s), exactly as before this pipeline existed.
class _TriageMessage:
    def __init__(self, content):
        self.content = content

class _TriageChoice:
    def __init__(self, content):
        self.message = _TriageMessage(content)

class _TriageCompletion:
    def __init__(self, content):
        self.choices = [_TriageChoice(content)]


def _triage_completion(agent_key="general"):
    return _TriageCompletion(agent_key)


def test_plain_text_stream_and_persistence(client: TestClient, monkeypatch):
    auth, sid = _setup(client, "st1@t.com", monkeypatch)

    calls = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            return _triage_completion("general")
        calls.append(kwargs)
        return _stream_from([
            _Chunk(content="Hel"),
            _Chunk(content="lo!"),
            _Chunk(finish_reason="stop"),
        ])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(list(r.iter_lines()))

    types = [e["type"] for e in events]
    # 3 stages: routing, "<agent> is looking into this", drafting.
    assert types == ["stage", "stage", "stage", "token", "token", "done"]
    assert "".join(e["text"] for e in events if e["type"] == "token") == "Hello!"
    assert calls[0]["model"] == "openai/gpt-4o-mini"   # tenant default = first configured
    assert calls[0]["api_key"] == "sk-test"

    msgs = client.get(f"/api/ai/sessions/{sid}/messages", headers=auth).json()
    assert [(m["role"], m["content"]) for m in msgs] == [("user", "hi"), ("assistant", "Hello!")]
    assert msgs[1]["model"] == "openai/gpt-4o-mini"
    # session title auto-set from first message
    assert client.get("/api/ai/sessions", headers=auth).json()[0]["title"] == "hi"


def test_tool_call_round_trip_events(client: TestClient, monkeypatch):
    auth, sid = _setup(client, "st2@t.com", monkeypatch)

    responses = [
        _stream_from([
            _Chunk(tool_calls=[_ToolCallDelta(0, id="call_1", name="get_ar_aging", arguments="")]),
            _Chunk(tool_calls=[_ToolCallDelta(0, arguments="{}")]),
            _Chunk(finish_reason="tool_calls"),
        ]),
        _stream_from([
            _Chunk(content="You are owed money."),          # specialist's raw finding (not user-facing)
            _Chunk(finish_reason="stop"),
        ]),
        _stream_from([
            _Chunk(content="## Receivables\n\nYou are owed money."),   # drafting's polished output
            _Chunk(finish_reason="stop"),
        ]),
    ]
    captured = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            # non-streaming calls are triage (max_tokens=30) and — because
            # this turn ran a tool — the reviewer (max_tokens=1500), which
            # here confirms the specialist's finding verbatim.
            if kwargs["max_tokens"] == 30:
                return _triage_completion("receivables")
            assert kwargs["max_tokens"] == 1500
            return _TriageCompletion("You are owed money.")
        captured.append(kwargs["messages"])
        return responses.pop(0)
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "who owes me?"}) as r:
        events = _events(list(r.iter_lines()))

    types = [e["type"] for e in events]
    # 4 stages: routing, "<agent> is looking into this", reviewing, drafting.
    assert types == ["stage", "stage", "tool_start", "tool_end", "stage", "stage", "token", "done"]
    assert "receivable" in events[1]["label"].lower()   # routed-agent stage label
    tool_start = next(e for e in events if e["type"] == "tool_start")
    assert "receivable" in tool_start["label"].lower() or "owe" in tool_start["label"].lower()
    # the specialist's raw finding never reaches the client as a "token" --
    # only drafting's polished rewrite does.
    token_text = "".join(e["text"] for e in events if e["type"] == "token")
    assert token_text == "## Receivables\n\nYou are owed money."
    # second call carried the tool result back in OpenAI format
    second_msgs = captured[1]
    assert second_msgs[-1]["role"] == "tool"
    assert second_msgs[-1]["tool_call_id"] == "call_1"
    assert second_msgs[-2]["role"] == "assistant"
    assert second_msgs[-2]["tool_calls"][0]["function"]["name"] == "get_ar_aging"


def test_tool_only_reply_still_reaches_client_via_done_event(client: TestClient, monkeypatch):
    """A model can finish a turn having only ever emitted tool_calls, with
    zero content deltas at all (some providers do this when they consider
    the tool result self-explanatory). The backend falls back to a fixed
    "I wasn't able to..." string for the persisted message, but previously
    never sent that text to the client at all -- no "token" events fired
    (there was no content to stream), and the "done" event carried only
    session_id/message_id. The frontend committed messages purely from
    accumulated "token" text, so it rendered a blank assistant bubble even
    though a real message was persisted server-side. Fixed by putting the
    authoritative final text on the "done" event itself."""
    auth, sid = _setup(client, "st2b@t.com", monkeypatch)

    responses = [
        _stream_from([
            _Chunk(tool_calls=[_ToolCallDelta(0, id="call_1", name="get_ar_aging", arguments="")]),
            _Chunk(tool_calls=[_ToolCallDelta(0, arguments="{}")]),
            _Chunk(finish_reason="tool_calls"),
        ]),
        _stream_from([_Chunk(finish_reason="stop")]),   # no content at all
    ]
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            return _triage_completion("general")
        return responses.pop(0)
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "who owes me?"}) as r:
        events = _events(list(r.iter_lines()))

    types = [e["type"] for e in events]
    assert "token" not in types            # nothing was ever streamed as content
    assert types[-1] == "done"
    done = events[-1]
    assert done["reply"] == "I wasn't able to complete the analysis. Please try a more specific question."

    msgs = client.get(f"/api/ai/sessions/{sid}/messages", headers=auth).json()
    assert msgs[-1]["content"] == done["reply"]


def test_pre_stream_errors(client: TestClient, monkeypatch):
    auth, sid = _setup(client, "st3@t.com", monkeypatch)

    r = client.post("/api/ai/chat", headers=auth,
                    json={"session_id": sid, "message": "hi", "model": "openai/not-real"})
    assert r.status_code == 400

    r = client.post("/api/ai/chat", headers=auth,
                    json={"session_id": sid, "message": "hi", "model": "gemini/gemini-2.5-flash"})
    assert r.status_code == 400          # provider not configured

    r = client.post("/api/ai/chat", headers=auth,
                    json={"session_id": 999999, "message": "hi"})
    assert r.status_code == 404

    r = client.post("/api/ai/chat", headers=auth,
                    json={"session_id": sid, "message": "x" * 4001})
    assert r.status_code == 400


def test_mid_stream_error_surfaces_provider_detail(client: TestClient, monkeypatch, capsys):
    """A mid-stream provider failure (bad model, invalid key, rate limit from
    the provider itself, etc.) used to be discarded entirely -- only
    type(exc).__name__ reached the client and nothing was logged
    server-side, making every such failure undiagnosable. The provider's
    actual message must now reach both the client event and stdout."""
    auth, sid = _setup(client, "st8@t.com", monkeypatch)

    async def fake_acompletion(**kwargs):
        raise ValueError("model `openai/gpt-4o-mini` not found: no access")
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi"}) as r:
        assert r.status_code == 200
        events = _events(list(r.iter_lines()))

    # Triage's own acompletion call also raises, but _run_triage swallows
    # any failure internally and falls back to "general" -- so the two
    # "stage" progress frames still fire before the specialist's identical
    # failure surfaces as the terminal error event.
    assert [e["type"] for e in events] == ["stage", "stage", "error"]
    detail = events[-1]["detail"]
    assert "ValueError" in detail
    assert "not found: no access" in detail

    captured = capsys.readouterr()
    assert "[ai_chat]" in captured.out
    assert "not found: no access" in captured.out


_XAI_BAD_KEY = (
    "litellm.BadRequestError: XaiException - "
    '{"code":"invalid-argument","error":"Incorrect API key provided. '
    'You can obtain an API key from https://console.x.ai."}'
)


def test_friendly_provider_error_rewrites_xai_key_rejection():
    from routers.ai_chat import friendly_provider_error

    class BadRequestError(Exception):
        pass

    class AuthenticationError(Exception):
        pass

    bad_key = BadRequestError(_XAI_BAD_KEY)
    settings_msg = friendly_provider_error(bad_key, provider="xai", key_origin="settings")
    assert settings_msg is not None
    assert "saved for this company" in settings_msg
    assert "litellm.BadRequestError" not in settings_msg
    assert "console.x.ai" in settings_msg

    env_msg = friendly_provider_error(bad_key, provider="xai", key_origin="env")
    assert env_msg is not None
    assert "XAI_API_KEY" in env_msg
    assert "litellm.BadRequestError" not in env_msg

    # Auth-class failures for xAI get the same treatment even without that phrase.
    auth_msg = friendly_provider_error(
        AuthenticationError("invalid token"), provider="xai", key_origin="env",
    )
    assert auth_msg is not None and "XAI_API_KEY" in auth_msg

    # Unrelated failures stay on the truncated mid-response path.
    assert friendly_provider_error(
        ValueError("model `xai/grok-3-mini` not found"), provider="xai", key_origin="settings",
    ) is None
    assert friendly_provider_error(bad_key, provider="openai", key_origin="settings") is None


def test_non_xai_failure_does_not_query_key_origin(client: TestClient, monkeypatch):
    """A database error on the request session must still become an error
    event. Looking up the xAI key origin would query that same session and
    raise again, so non-xAI failures skip the lookup entirely."""
    auth, sid = _setup(client, "st-db-err@t.com", monkeypatch)
    called = []

    def boom(*_args, **_kwargs):
        called.append(1)
        raise RuntimeError("PendingRollbackError")

    monkeypatch.setattr("routers.ai_chat.key_origin", boom)

    async def fake_acompletion(**kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi"}) as r:
        events = _events(list(r.iter_lines()))

    assert events[-1]["type"] == "error"
    assert "database is locked" in events[-1]["detail"]
    assert "PendingRollbackError" not in events[-1]["detail"]
    assert called == []


def test_xai_origin_lookup_failure_still_emits_error(client: TestClient, monkeypatch):
    """If the key-origin query itself fails, the original xAI rejection is
    still delivered. The lookup error must not become the banner."""
    class BadRequestError(Exception):
        pass

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "st-xai-origin-fail@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_xai": "xai-rejected"})
    sid = _new_session(client, auth)

    def boom(*_args, **_kwargs):
        raise RuntimeError("PendingRollbackError")

    monkeypatch.setattr("routers.ai_chat.key_origin", boom)

    async def fake_acompletion(**kwargs):
        raise BadRequestError(_XAI_BAD_KEY)

    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream(
        "POST", "/api/ai/chat", headers=auth,
        json={"session_id": sid, "message": "hi", "model": "xai/grok-3-mini"},
    ) as r:
        events = _events(list(r.iter_lines()))

    detail = events[-1]["detail"]
    assert events[-1]["type"] == "error"
    assert "saved for this company" in detail
    assert "PendingRollbackError" not in detail
    assert "litellm.BadRequestError" not in detail


def test_xai_incorrect_key_stream_uses_settings_or_env_sentence(client: TestClient, monkeypatch):
    """The chat banner must not dump the raw LiteLLM exception when xAI
    rejects the credential. Origin follows the company key vs XAI_API_KEY."""
    class BadRequestError(Exception):
        pass

    async def fake_acompletion(**kwargs):
        raise BadRequestError(_XAI_BAD_KEY)

    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "st-xai-settings@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_xai": "xai-rejected"})
    sid = _new_session(client, auth)
    with client.stream(
        "POST", "/api/ai/chat", headers=auth,
        json={"session_id": sid, "message": "hi", "model": "xai/grok-3-mini"},
    ) as r:
        assert r.status_code == 200
        events = _events(list(r.iter_lines()))
    detail = events[-1]["detail"]
    assert events[-1]["type"] == "error"
    assert "saved for this company" in detail
    assert "litellm.BadRequestError" not in detail

    monkeypatch.setenv("XAI_API_KEY", "xai-env-rejected")
    auth_env = _signup(client, "st-xai-env@t.com")
    _install_ai(client, auth_env)
    sid_env = _new_session(client, auth_env)
    with client.stream(
        "POST", "/api/ai/chat", headers=auth_env,
        json={"session_id": sid_env, "message": "hi", "model": "xai/grok-3-mini"},
    ) as r:
        events = _events(list(r.iter_lines()))
    detail = events[-1]["detail"]
    assert "XAI_API_KEY" in detail
    assert "litellm.BadRequestError" not in detail


def test_ollama_call_translates_prefix_and_passes_api_base(client: TestClient, monkeypatch):
    """Ollama is stored/displayed everywhere as "ollama/<tag>" (matches the
    model dropdown and every other provider's own-name-as-prefix convention),
    but litellm needs "ollama_chat/<tag>" + an explicit api_base to actually
    reach the tenant's self-hosted server -- that translation must happen
    only at the litellm.acompletion call, not leak into what gets persisted."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "st9@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={
        "ai_ollama_models": "llama3.1:8b",
        "ai_ollama_base_url": "http://gpu-box.local:11434",
    })
    sid = _new_session(client, auth)

    calls = []
    async def fake_acompletion(**kwargs):
        calls.append(kwargs)
        return _stream_from([_Chunk(content="hi"), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi", "model": "ollama/llama3.1:8b"}) as r:
        assert r.status_code == 200
        list(r.iter_lines())

    assert calls[0]["model"] == "ollama_chat/llama3.1:8b"
    assert calls[0]["api_base"] == "http://gpu-box.local:11434"
    assert calls[0]["api_key"] is None
    assert "thinking" not in calls[0]

    msgs = client.get(f"/api/ai/sessions/{sid}/messages", headers=auth).json()
    assert msgs[1]["model"] == "ollama/llama3.1:8b"   # persisted form, not ollama_chat/


def test_opencode_tool_shim_runs_books_tool_not_a_session(client: TestClient, monkeypatch):
    """OpenCode stays on generate/text. A tool-call JSON reply runs one
    accounting tool inside this app; the persisted model id stays opencode/…;
    LiteLLM is not called."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "oc-stream@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={
        "ai_opencode_models": "ollama/qwen3.5",
        "ai_opencode_base_url": "http://127.0.0.1:4096",
        "ai_opencode_username": "local-user",
    })
    client.patch("/api/settings", headers=auth, json={"ai_opencode_password": "password123"})
    sid = _new_session(client, auth)

    prompts = []

    async def fake_generate_text(*, base_url, username, password, model, prompt, timeout=60):
        prompts.append(prompt)
        assert base_url == "http://127.0.0.1:4096"
        assert username == "local-user"
        assert password == "password123"
        assert model == "opencode/ollama/qwen3.5"
        assert "/api/session" not in prompt
        if "You are a routing classifier" in prompt:
            return "general"
        if "You are a silent fact-checker" in prompt:
            return "Sources are available."
        if "You are the presentation layer" in prompt:
            return "Report sources are available."
        if "Tool result:" in prompt:
            return "Sources are available."
        return '{"tool_calls":[{"name":"list_report_sources","arguments":{}}]}'

    async def fail_litellm(**kwargs):
        raise AssertionError(f"LiteLLM should not be called for OpenCode: {kwargs.get('model')}")

    def fail_http(*args, **kwargs):
        raise AssertionError("OpenCode HTTP client must not be opened from the chat path")

    monkeypatch.setattr("services.opencode_llm.generate_text", fake_generate_text)
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fail_litellm)
    monkeypatch.setattr("services.opencode_llm.httpx.AsyncClient", fail_http)
    monkeypatch.setattr("services.opencode_llm.httpx.Client", fail_http)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "what data can I query?", "model": "opencode/ollama/qwen3.5"}) as r:
        assert r.status_code == 200
        events = _events(list(r.iter_lines()))

    assert any(e["type"] == "tool_start" and "data sources" in e["label"] for e in events)
    done = events[-1]
    assert done["type"] == "done"
    assert "Report sources are available." in done["reply"]
    assert len(prompts) == 5  # triage, tool call, tool follow-up, reviewer, drafting
    msgs = client.get(f"/api/ai/sessions/{sid}/messages", headers=auth).json()
    assert msgs[1]["model"] == "opencode/ollama/qwen3.5"


def test_no_providers_returns_503(client: TestClient, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "st4@t.com")
    _install_ai(client, auth)
    sid = _new_session(client, auth)
    r = client.post("/api/ai/chat", headers=auth, json={"session_id": sid, "message": "hi"})
    assert r.status_code == 503


def test_rate_limit_429(client: TestClient, monkeypatch):
    auth, sid = _setup(client, "st5@t.com", monkeypatch)
    client.patch("/api/settings", headers=auth, json={"ai_rate_limit_per_hour": "2"})

    async def fake_acompletion(**kwargs):
        return _stream_from([_Chunk(content="ok"), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    for _ in range(2):
        with client.stream("POST", "/api/ai/chat", headers=auth,
                           json={"session_id": sid, "message": "hi"}) as r:
            assert r.status_code == 200
            list(r.iter_lines())
    r = client.post("/api/ai/chat", headers=auth, json={"session_id": sid, "message": "hi"})
    assert r.status_code == 429


def test_anthropic_default_model_and_thinking_disabled(client: TestClient, monkeypatch):
    """Anthropic default bumped to Claude Sonnet 5 (#117 deferred follow-up).
    Sonnet 5 runs adaptive thinking ON when the request omits `thinking` at
    all — a silent behavior change from 4.6 — and thinking output shares the
    same max_tokens ceiling as the reply text, so an unmodified call risks
    the 2048-token budget being consumed by reasoning instead of the answer.
    Explicitly disable thinking on anthropic calls to preserve today's
    behavior; leave non-anthropic providers (no `thinking` support) alone."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    auth = _signup(client, "st6@t.com")
    _install_ai(client, auth)
    sid = _new_session(client, auth)

    calls = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            return _triage_completion("general")
        calls.append(kwargs)
        return _stream_from([_Chunk(content="hi"), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi"}) as r:
        assert r.status_code == 200
        list(r.iter_lines())

    assert calls[0]["model"] == "anthropic/claude-sonnet-5"
    assert calls[0]["thinking"] == {"type": "disabled"}


def test_non_anthropic_call_has_no_thinking_kwarg(client: TestClient, monkeypatch):
    """openai/gemini reject an unknown `thinking` kwarg — must not be sent."""
    auth, sid = _setup(client, "st7@t.com", monkeypatch)

    calls = []
    async def fake_acompletion(**kwargs):
        calls.append(kwargs)
        return _stream_from([_Chunk(content="hi"), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "hi"}) as r:
        assert r.status_code == 200
        list(r.iter_lines())

    assert calls[0]["model"] == "openai/gpt-4o-mini"
    assert "thinking" not in calls[0]
