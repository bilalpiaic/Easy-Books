"""#117 completion — provider registry: key resolution, masking, model validation."""
import pytest
from sqlmodel import Session

import db as _db
from models import Settings, Tenant


def _tenant(monkeypatch) -> int:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with Session(_db.engine) as s:
        t = Tenant(name="ProvCo")
        s.add(t); s.commit(); s.refresh(t)
        return t.id


def _set_key(tenant_id: int, key: str, value: str) -> None:
    with Session(_db.engine) as s:
        s.add(Settings(tenant_id=tenant_id, key=key, value=value))
        s.commit()


def test_no_keys_no_env_means_no_providers(client, monkeypatch):
    from services.ai_providers import configured_providers
    tid = _tenant(monkeypatch)
    with Session(_db.engine) as s:
        assert configured_providers(s, tid) == []


def test_env_fallback_applies_to_anthropic_and_xai(client, monkeypatch):
    from services.ai_providers import configured_providers, resolve_api_key
    tid = _tenant(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    monkeypatch.setenv("XAI_API_KEY", "xai-env-key")
    with Session(_db.engine) as s:
        provs = configured_providers(s, tid)
        assert [p["provider"] for p in provs] == ["anthropic", "xai"]
        assert resolve_api_key(s, tid, "anthropic") == "sk-ant-env"
        assert resolve_api_key(s, tid, "xai") == "xai-env-key"
        assert resolve_api_key(s, tid, "openai") is None
        assert resolve_api_key(s, tid, "gemini") is None


def test_xai_cursor_grok_provider_models_and_cheap_tier(client, monkeypatch):
    """xAI / Cursor Grok is a first-class cloud provider alongside Claude/GPT/Gemini."""
    from services.ai_providers import (
        CHEAP_TIER, PROVIDERS, configured_providers, resolve_cheap_tier, validate_model,
    )
    assert "xai" in PROVIDERS
    assert "grok-4.5" in PROVIDERS["xai"]["models"]
    assert CHEAP_TIER["xai"] == "grok-4-1-fast-non-reasoning"

    tid = _tenant(monkeypatch)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    _set_key(tid, "ai_api_key_xai", "xai-tenant-key-abc1")
    with Session(_db.engine) as s:
        litellm_model, key, api_base = validate_model(s, tid, "xai/grok-4.5")
        assert litellm_model == "xai/grok-4.5"
        assert key == "xai-tenant-key-abc1"
        assert api_base is None

        cheap_model, cheap_key, _ = resolve_cheap_tier(
            s, tid, litellm_model, key, api_base,
        )
        assert cheap_model == "xai/grok-4-1-fast-non-reasoning"
        assert cheap_key == "xai-tenant-key-abc1"

        provs = configured_providers(s, tid)
        assert any(p["provider"] == "xai" for p in provs)
        xai = next(p for p in provs if p["provider"] == "xai")
        assert xai["label"] == "xAI / Cursor Grok"
        assert "xai/grok-4.5" in xai["models"]
        assert "xai/grok-code-fast" in xai["models"]


def test_tenant_key_wins_over_env(client, monkeypatch):
    from services.ai_providers import resolve_api_key
    tid = _tenant(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-env")
    monkeypatch.setenv("XAI_API_KEY", "xai-env")
    _set_key(tid, "ai_api_key_anthropic", "sk-ant-tenant")
    _set_key(tid, "ai_api_key_xai", "xai-tenant")
    with Session(_db.engine) as s:
        assert resolve_api_key(s, tid, "anthropic") == "sk-ant-tenant"
        assert resolve_api_key(s, tid, "xai") == "xai-tenant"


def test_pasted_api_key_noise_is_stripped_and_origin_reported(client, monkeypatch):
    """A key pasted with a Bearer prefix and quotes must still be the secret
    that is sent. A company key wins over XAI_API_KEY; origin names the
    source without returning the secret."""
    from services.ai_providers import key_origin, resolve_api_key
    monkeypatch.setenv("XAI_API_KEY", "  Bearer 'xai-env-key'  ")
    tid = _tenant(monkeypatch)
    _set_key(tid, "ai_api_key_xai", "  Bearer 'xai-tenant-key-abc1'  ")
    with Session(_db.engine) as s:
        assert resolve_api_key(s, tid, "xai") == "xai-tenant-key-abc1"
        assert key_origin(s, tid, "xai") == "settings"

    tid_env = _tenant(monkeypatch)
    with Session(_db.engine) as s:
        assert resolve_api_key(s, tid_env, "xai") == "xai-env-key"
        assert key_origin(s, tid_env, "xai") == "env"
        assert key_origin(s, tid_env, "openai") == "none"


def test_validate_model_happy_and_sad_paths(client, monkeypatch):
    from services.ai_providers import validate_model
    tid = _tenant(monkeypatch)
    _set_key(tid, "ai_api_key_gemini", "AIza-test")
    with Session(_db.engine) as s:
        litellm_model, key, api_base = validate_model(s, tid, "gemini/gemini-2.5-flash")
        assert litellm_model == "gemini/gemini-2.5-flash"
        assert key == "AIza-test"
        assert api_base is None
        with pytest.raises(ValueError):
            validate_model(s, tid, "openai/gpt-4o-mini")     # provider not configured
        with pytest.raises(ValueError):
            validate_model(s, tid, "gemini/not-a-model")     # unknown model id
        with pytest.raises(ValueError):
            validate_model(s, tid, "made-up-string")         # bad format


def test_ollama_models_are_tenant_tagged_not_a_fixed_catalog(client, monkeypatch):
    """Ollama has no cloud key and no fixed model list -- it's configured once
    the tenant tags at least one locally-pulled model name, and validate_model
    must check against that tenant-specific tag list, not PROVIDERS[...]["models"]
    (which is deliberately empty for ollama)."""
    from services.ai_providers import (
        configured_providers, ollama_base_url, ollama_models, validate_model,
    )
    tid = _tenant(monkeypatch)
    with Session(_db.engine) as s:
        assert ollama_models(s, tid) == []
        assert ollama_base_url(s, tid) == "http://localhost:11434"
        assert configured_providers(s, tid) == []   # no tags yet -> not configured
        with pytest.raises(ValueError):
            validate_model(s, tid, "ollama/llama3.1")

    _set_key(tid, "ai_ollama_models", "llama3.1:8b, mistral,, llama3.1:8b")  # dupes/blank collapse
    _set_key(tid, "ai_ollama_base_url", "http://gpu-box.local:11434")
    with Session(_db.engine) as s:
        assert ollama_models(s, tid) == ["llama3.1:8b", "mistral"]
        assert ollama_base_url(s, tid) == "http://gpu-box.local:11434"

        provs = configured_providers(s, tid)
        assert [p["provider"] for p in provs] == ["ollama"]
        assert provs[0]["models"] == ["ollama/llama3.1:8b", "ollama/mistral"]
        assert provs[0]["default"] == "ollama/llama3.1:8b"

        litellm_model, key, api_base = validate_model(s, tid, "ollama/mistral")
        assert litellm_model == "ollama/mistral"
        assert key is None
        assert api_base == "http://gpu-box.local:11434"

        with pytest.raises(ValueError):
            validate_model(s, tid, "ollama/not-tagged")


def test_opencode_models_are_provider_tags_and_password_is_optional(client, monkeypatch):
    """OpenCode is a second local provider: tagged provider/model ids, no
    catalog, and a missing password must not hide it. validate_model returns
    the password (or None) plus the server URL."""
    from services.ai_providers import (
        configured_providers, opencode_base_url, opencode_models,
        opencode_password, opencode_username, validate_model,
    )
    tid = _tenant(monkeypatch)
    with Session(_db.engine) as s:
        assert opencode_models(s, tid) == []
        assert opencode_base_url(s, tid) == "http://127.0.0.1:4096"
        assert opencode_username(s, tid) == "opencode"
        assert opencode_password(s, tid) is None
        assert configured_providers(s, tid) == []
        with pytest.raises(ValueError):
            validate_model(s, tid, "opencode/ollama/qwen3.5")

    _set_key(tid, "ai_opencode_models", "ollama/qwen3.5, , ollama/qwen3.5, opencode/big-pickle")
    _set_key(tid, "ai_opencode_base_url", "http://gpu-box.local:4096")
    _set_key(tid, "ai_opencode_username", "mill")
    with Session(_db.engine) as s:
        assert opencode_models(s, tid) == ["ollama/qwen3.5", "opencode/big-pickle"]
        assert opencode_username(s, tid) == "mill"
        assert opencode_password(s, tid) is None
        provs = configured_providers(s, tid)
        assert [p["provider"] for p in provs] == ["opencode"]
        assert provs[0]["models"] == [
            "opencode/ollama/qwen3.5",
            "opencode/opencode/big-pickle",
        ]
        litellm_model, key, api_base = validate_model(s, tid, "opencode/ollama/qwen3.5")
        assert litellm_model == "opencode/ollama/qwen3.5"
        assert key is None
        assert api_base == "http://gpu-box.local:4096"
        with pytest.raises(ValueError):
            validate_model(s, tid, "opencode/not/tagged")
        with pytest.raises(ValueError):
            validate_model(s, tid, "opencode/qwen3.5")  # tag has no provider slash, dropped

    _set_key(tid, "ai_opencode_password", "password123")
    with Session(_db.engine) as s:
        _, key, _ = validate_model(s, tid, "opencode/ollama/qwen3.5")
        assert key == "password123"


def test_opencode_settings_redact_password_and_reject_bad_tags(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "oc-settings@t.com")
    _install_ai(client, auth)
    bad = client.patch("/api/settings", headers=auth, json={"ai_opencode_models": "qwen3.5"})
    assert bad.status_code == 400, bad.text

    meta = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://169.254.169.254/",
    })
    assert meta.status_code == 400, meta.text

    ok = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://127.0.0.1:4096",
        "ai_opencode_username": "local-user",
        "ai_opencode_models": "ollama/qwen3.5",
        "ai_default_model": "opencode/ollama/qwen3.5",
    })
    assert ok.status_code == 200, ok.text
    saved_pw = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_password": "password1234",
    })
    assert saved_pw.status_code == 200, saved_pw.text
    settings = client.get("/api/settings", headers=auth).json()
    assert "ai_opencode_password" not in settings
    assert "password1234" not in str(settings)
    assert settings["ai_opencode_base_url"] == "http://127.0.0.1:4096"
    assert settings["ai_opencode_username"] == "local-user"
    assert settings["ai_opencode_models"] == "ollama/qwen3.5"

    status = client.get("/api/ai/key-status", headers=auth).json()
    assert status["opencode_password"] == "••••1234"
    data = client.get("/api/ai/models", headers=auth).json()
    oc = next(p for p in data["providers"] if p["provider"] == "opencode")
    assert oc["models"] == ["opencode/ollama/qwen3.5"]
    assert data["default_model"] == "opencode/ollama/qwen3.5"


def test_opencode_destination_change_cannot_forward_the_password(client, monkeypatch):
    """Accountants cannot retarget the server. A URL or username change drops
    the saved password unless this same request sets a new one."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "oc-dest@t.com")
    _install_ai(client, auth)
    client.post("/api/users", headers=auth, json={
        "email": "oc-dest-a@t.com", "password": "password123",
        "full_name": "A", "role": "accountant",
    })
    login = client.post("/api/auth/login", data={"username": "oc-dest-a@t.com", "password": "password123"})
    accountant = {"Authorization": f"Bearer {login.json()['access_token']}"}

    saved = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://127.0.0.1:4096",
        "ai_opencode_password": "password1234",
    })
    assert saved.status_code == 200, saved.text
    assert client.get("/api/ai/key-status", headers=auth).json()["opencode_password"] == "••••1234"

    moved = client.patch("/api/settings", headers=accountant, json={
        "ai_opencode_base_url": "https://books.example.com",
    })
    assert moved.status_code == 403, moved.text
    renamed = client.patch("/api/settings", headers=accountant, json={
        "ai_opencode_username": "other-user",
    })
    assert renamed.status_code == 403, renamed.text
    assert client.get("/api/ai/key-status", headers=auth).json()["opencode_password"] == "••••1234"

    cleared = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://127.0.0.1:4097",
    })
    assert cleared.status_code == 200, cleared.text
    assert client.get("/api/ai/key-status", headers=auth).json()["opencode_password"] is None

    kept = client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://127.0.0.1:4098",
        "ai_opencode_password": "password1234",
    })
    assert kept.status_code == 200, kept.text
    assert client.get("/api/ai/key-status", headers=auth).json()["opencode_password"] == "••••1234"

    # Unset already means the default host and username. Writing those
    # placeholders, including a trailing slash, is the same destination.
    fresh = _signup(client, "oc-dest-default@t.com")
    _install_ai(client, fresh)
    only_pw = client.patch("/api/settings", headers=fresh, json={
        "ai_opencode_password": "password1234",
    })
    assert only_pw.status_code == 200, only_pw.text
    same_host = client.patch("/api/settings", headers=fresh, json={
        "ai_opencode_base_url": "http://127.0.0.1:4096/",
        "ai_opencode_username": "opencode",
    })
    assert same_host.status_code == 200, same_host.text
    assert client.get("/api/ai/key-status", headers=fresh).json()["opencode_password"] == "••••1234"


def test_opencode_model_fetch_uses_saved_server(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "oc-fetch@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={
        "ai_opencode_base_url": "http://127.0.0.1:4096",
        "ai_opencode_username": "local-user",
    })
    client.patch("/api/settings", headers=auth, json={"ai_opencode_password": "password123"})
    seen = {}

    def fake_list(**kwargs):
        seen.update(kwargs)
        return ["ollama/qwen3.5"]

    monkeypatch.setattr("routers.ai_chat.list_chat_models", fake_list)
    r = client.get("/api/ai/opencode/models", headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["models"] == ["ollama/qwen3.5"]
    assert seen["base_url"] == "http://127.0.0.1:4096"
    assert seen["username"] == "local-user"
    assert seen["password"] == "password123"

    from services.opencode_llm import OpenCodeError
    monkeypatch.setattr(
        "routers.ai_chat.list_chat_models",
        lambda **kwargs: (_ for _ in ()).throw(OpenCodeError("OpenCode server is unreachable: ConnectError")),
    )
    down = client.get("/api/ai/opencode/models", headers=auth)
    assert down.status_code == 502, down.text

    client.post("/api/users", headers=auth, json={
        "email": "oc-fetch-v@t.com", "password": "password123",
        "full_name": "V", "role": "viewer",
    })
    login = client.post("/api/auth/login", data={"username": "oc-fetch-v@t.com", "password": "password123"})
    viewer = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/api/ai/opencode/models", headers=viewer).status_code == 403


def test_mask_key_shows_tail_only(client):
    from services.ai_providers import mask_key
    assert mask_key("sk-ant-abcdefgx4Kb") == "••••x4Kb"
    assert mask_key("abc") == "••••"  # too short to expose a tail
    assert mask_key("") is None
    assert mask_key(None) is None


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


def test_settings_get_redacts_ai_keys(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "prov1@t.com")
    r = client.patch("/api/settings", headers=auth, json={
        "ai_api_key_openai": "sk-openai-supersecret-x9Zq",
        "ai_default_model": "openai/gpt-4o-mini",
    })
    assert r.status_code == 200, r.text
    settings = client.get("/api/settings", headers=auth).json()
    assert "ai_api_key_openai" not in settings          # redacted entirely
    assert settings["ai_default_model"] == "openai/gpt-4o-mini"
    # and no raw secret anywhere in the payload
    assert "supersecret" not in str(settings)


def test_models_endpoint_lists_only_configured_providers(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "prov2@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_gemini": "AIza-test"})

    data = client.get("/api/ai/models", headers=auth).json()
    assert [p["provider"] for p in data["providers"]] == ["gemini"]
    assert "gemini/gemini-2.5-flash" in data["providers"][0]["models"]
    # gemini-2.5-flash/-pro are being sunset by Google for newer API keys
    # ("no longer available to new users" -- a live 404 from the Gemini
    # API). The auto-updating "-latest" alias must be the default a fresh
    # tenant gets, not a dated ID that may already be dead for their key.
    assert data["providers"][0]["default"] == "gemini/gemini-flash-latest"


def test_key_status_masked_and_admin_only(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "prov3@t.com")
    _install_ai(client, auth)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_openai": "sk-openai-secret-x9Zq"})

    status = client.get("/api/ai/key-status", headers=auth).json()
    assert status["openai"] == "••••x9Zq"
    assert status["anthropic"] is None
    assert status["xai"] is None
    assert "secret" not in str(status)

    # viewer-role user cannot read key status
    client.post("/api/users", headers=auth, json={
        "email": "prov3v@t.com", "password": "password123",
        "full_name": "V", "role": "viewer",
    })
    r = client.post("/api/auth/login", data={"username": "prov3v@t.com", "password": "password123"})
    viewer = {"Authorization": f"Bearer {r.json()['access_token']}"}
    assert client.get("/api/ai/key-status", headers=viewer).status_code == 403


def test_blank_ai_key_paste_does_not_configure_provider(client, monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "prov-xai-blank@t.com")
    _install_ai(client, auth)
    r = client.patch("/api/settings", headers=auth, json={"ai_api_key_xai": "   Bearer ''  "})
    assert r.status_code == 200, r.text
    assert client.get("/api/ai/key-status", headers=auth).json()["xai"] is None
    providers = client.get("/api/ai/models", headers=auth).json()["providers"]
    assert all(p["provider"] != "xai" for p in providers)


def test_settings_stores_normalized_xai_key(client, monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "prov-xai-paste@t.com")
    _install_ai(client, auth)
    r = client.patch("/api/settings", headers=auth, json={
        "ai_api_key_xai": "  Bearer 'xai-live-secret-9Zq1'  ",
    })
    assert r.status_code == 200, r.text
    assert client.get("/api/ai/key-status", headers=auth).json()["xai"] == "••••9Zq1"


def test_xai_key_round_trip_via_settings_and_models(client, monkeypatch):
    monkeypatch.delenv("XAI_API_KEY", raising=False)
    auth = _signup(client, "prov-xai@t.com")
    _install_ai(client, auth)
    r = client.patch("/api/settings", headers=auth, json={
        "ai_api_key_xai": "xai-live-secret-9Zq1",
        "ai_default_model": "xai/grok-4.5",
    })
    assert r.status_code == 200, r.text

    settings = client.get("/api/settings", headers=auth).json()
    assert "ai_api_key_xai" not in settings
    assert settings["ai_default_model"] == "xai/grok-4.5"

    status = client.get("/api/ai/key-status", headers=auth).json()
    assert status["xai"] == "••••9Zq1"

    data = client.get("/api/ai/models", headers=auth).json()
    assert any(p["provider"] == "xai" for p in data["providers"])
    xai = next(p for p in data["providers"] if p["provider"] == "xai")
    assert "xai/grok-4.5" in xai["models"]
    assert data["default_model"] == "xai/grok-4.5"


def test_ai_key_write_requires_admin(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "prov4@t.com")  # tenant creator is owner
    client.post("/api/users", headers=auth, json={
        "email": "prov4a@t.com", "password": "password123",
        "full_name": "A", "role": "accountant",
    })
    r = client.post("/api/auth/login", data={"username": "prov4a@t.com", "password": "password123"})
    accountant = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # accountant (below admin) cannot set an AI provider key
    r = client.patch("/api/settings", headers=accountant, json={"ai_api_key_openai": "sk-blocked"})
    assert r.status_code == 403, r.text
    assert client.get("/api/ai/key-status", headers=auth).json()["openai"] is None

    # accountant CAN still write ordinary, non-secret settings
    r = client.patch("/api/settings", headers=accountant, json={"company_name": "Renamed Co"})
    assert r.status_code == 200, r.text

    # owner can set the key
    r = client.patch("/api/settings", headers=auth, json={"ai_api_key_openai": "sk-owner-set-x9Zq"})
    assert r.status_code == 200, r.text
    assert client.get("/api/ai/key-status", headers=auth).json()["openai"] == "••••x9Zq"
