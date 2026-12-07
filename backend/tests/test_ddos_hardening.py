"""DDoS / abuse hardening — rate limits, AI budgets, request size, captcha gates."""
from __future__ import annotations

from fastapi.testclient import TestClient


def _signup(client, email):
    client.post("/api/auth/signup", json={
        "email": email, "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    r = client.post("/api/auth/login", data={"username": email, "password": "password123"})
    client.cookies.clear()
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def test_rate_limit_returns_retry_after(client: TestClient, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "2")
    client.get("/api/customers")
    client.get("/api/customers")
    r = client.get("/api/customers")
    assert r.status_code == 429
    assert r.headers.get("Retry-After")
    assert int(r.headers["Retry-After"]) >= 1


def test_rate_limit_disabled_off_switch(client: TestClient, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_ENABLED", "false")
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "1")
    assert client.get("/api/customers").status_code == 401
    assert client.get("/api/customers").status_code == 401  # not 429


def test_signup_path_limit(client: TestClient, monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_SIGNUP_PER_MIN", "2")
    payload = {
        "email": "a@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    }
    assert client.post("/api/auth/signup", json={**payload, "email": "s1@t.com"}).status_code in (200, 400, 403)
    assert client.post("/api/auth/signup", json={**payload, "email": "s2@t.com"}).status_code in (200, 400, 403)
    r = client.post("/api/auth/signup", json={**payload, "email": "s3@t.com"})
    assert r.status_code == 429
    assert r.headers.get("Retry-After")


def test_v1_alias_shares_signup_path_limit(client: TestClient, monkeypatch):
    """``/api/v1/*`` remounts must not bypass dedicated path buckets."""
    monkeypatch.setenv("RATE_LIMIT_SIGNUP_PER_MIN", "2")
    payload = {
        "email": "a@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    }
    assert client.post("/api/auth/signup", json={**payload, "email": "v1a@t.com"}).status_code in (200, 400, 403)
    assert client.post("/api/v1/auth/signup", json={**payload, "email": "v1b@t.com"}).status_code in (200, 400, 403)
    r = client.post("/api/v1/auth/signup", json={**payload, "email": "v1c@t.com"})
    assert r.status_code == 429
    assert r.headers.get("Retry-After")


def test_probe_exemption_is_exact_not_suffix(client: TestClient, monkeypatch):
    """``/api/x/health/live`` must NOT skip rate limits via suffix matching."""
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "1")
    assert client.get("/api/customers").status_code == 401
    assert client.get("/api/customers").status_code == 429
    # Real probes still exempt
    assert client.get("/api/health/live").status_code == 200
    assert client.get("/api/v1/health/ready").status_code == 200
    # Suffix lookalike is rate-limited like any other anon path
    r = client.get("/api/customers/health/live")
    assert r.status_code == 429


def test_auth_rate_limit_log_redacts_email(client: TestClient, monkeypatch, capsys):
    monkeypatch.setenv("RATE_LIMIT_AUTHENTICATED_PER_MIN", "1")
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "1000")
    auth = _signup(client, "pii-log@t.com")
    assert client.get("/api/customers", headers=auth).status_code == 200
    r = client.get("/api/customers", headers=auth)
    assert r.status_code == 429
    err = capsys.readouterr().err
    assert "pii-log@t.com" not in err
    assert "sub_sha=" in err or "rate_limited" in err


def test_login_path_limit_independent_of_anon_bucket(client: TestClient, monkeypatch):
    """Login uses its dedicated path rule + DB throttle, not the anon bucket."""
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "1")
    monkeypatch.setenv("RATE_LIMIT_LOGIN_PER_MIN", "5")
    client.post("/api/auth/signup", json={
        "email": "lp@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    # Exhaust anon bucket
    assert client.get("/api/customers").status_code == 401
    assert client.get("/api/customers").status_code == 429
    # Login still reaches the handler
    r = client.post("/api/auth/login", data={"username": "lp@t.com", "password": "wrong"})
    assert r.status_code == 401


def test_request_body_too_large(client: TestClient, monkeypatch):
    auth = _signup(client, "body@t.com")
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "64")
    r = client.post(
        "/api/customers",
        headers={**auth, "Content-Length": "9999"},
        content=b"x" * 100,
    )
    assert r.status_code == 413


def test_oversize_body_still_rate_limited(client: TestClient, monkeypatch):
    """Rate limit runs before hardening so 413s consume the anon bucket."""
    monkeypatch.setenv("RATE_LIMIT_UNAUTHENTICATED_PER_MIN", "2")
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "64")
    for _ in range(2):
        r = client.post(
            "/api/customers",
            headers={"Content-Length": "9999"},
            content=b"x" * 100,
        )
        assert r.status_code == 413, r.text
    r = client.post(
        "/api/customers",
        headers={"Content-Length": "9999"},
        content=b"x" * 100,
    )
    assert r.status_code == 429
    assert r.headers.get("Retry-After")


def test_chunked_body_capped_without_content_length(monkeypatch):
    """Missing Content-Length must still enforce MAX_REQUEST_BODY_BYTES."""
    import asyncio
    from starlette.requests import Request
    from services.request_hardening import _read_body_capped, max_request_body_bytes

    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "32")
    assert max_request_body_bytes() == 32

    chunks = [b"a" * 20, b"b" * 20]  # 40 bytes total > 32
    sent = {"i": 0}

    async def receive():
        if sent["i"] < len(chunks):
            body = chunks[sent["i"]]
            sent["i"] += 1
            return {"type": "http.request", "body": body, "more_body": sent["i"] < len(chunks)}
        return {"type": "http.request", "body": b"", "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/forgot-password",
        "raw_path": b"/api/auth/forgot-password",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"transfer-encoding", b"chunked"),
        ],
        "client": ("127.0.0.1", 123),
        "server": ("test", 80),
    }
    request = Request(scope, receive)
    body, err = asyncio.run(_read_body_capped(request, 32))
    assert body is None
    assert err is not None
    assert err.status_code == 413


def test_content_length_plus_chunked_rejected(client: TestClient, monkeypatch):
    """Small CL + Transfer-Encoding: chunked must not smuggle a large body."""
    monkeypatch.setenv("MAX_REQUEST_BODY_BYTES", "1048576")
    # httpx/TestClient normally sets Content-Length; force both headers via
    # the ASGI middleware path by posting through the app with spoofed headers.
    import asyncio
    from starlette.requests import Request
    from services.request_hardening import RequestHardeningMiddleware

    async def receive():
        return {"type": "http.request", "body": b"{}", "more_body": False}

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/auth/forgot-password",
        "raw_path": b"/api/auth/forgot-password",
        "query_string": b"",
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", b"2"),
            (b"transfer-encoding", b"chunked"),
        ],
        "client": ("127.0.0.1", 123),
        "server": ("test", 80),
    }
    request = Request(scope, receive)
    mw = RequestHardeningMiddleware(app=None)  # type: ignore[arg-type]

    async def call_next(_req):
        raise AssertionError("must not proceed on ambiguous framing")

    resp = asyncio.run(mw.dispatch(request, call_next))
    assert resp.status_code == 400
    assert "Ambiguous" in resp.body.decode()


def test_page_size_cap(client: TestClient, monkeypatch):
    monkeypatch.setenv("MAX_PAGE_SIZE", "10")
    auth = _signup(client, "page@t.com")
    r = client.get("/api/customers?limit=50", headers=auth)
    assert r.status_code == 400
    assert "page size" in r.json()["detail"].lower()


def test_page_size_rejects_parameter_pollution(client: TestClient, monkeypatch):
    """FastAPI binds the last duplicate; middleware must reject any oversize value."""
    monkeypatch.setenv("MAX_PAGE_SIZE", "10")
    auth = _signup(client, "pagepoll@t.com")
    r = client.get("/api/customers?limit=1&limit=999999", headers=auth)
    assert r.status_code == 400
    assert "page size" in r.json()["detail"].lower()


def test_page_size_rejects_non_positive_limit(client: TestClient, monkeypatch):
    """SQLite ``LIMIT -1`` is unbounded — reject before it hits SQL."""
    monkeypatch.setenv("MAX_PAGE_SIZE", "500")
    auth = _signup(client, "pageneg@t.com")
    for q in ("limit=-1", "limit=0", "limit=1&limit=-1"):
        r = client.get(f"/api/customers?{q}", headers=auth)
        assert r.status_code == 400, (q, r.text)
        assert "positive" in r.json()["detail"].lower()


def test_page_size_rejects_percent_encoded_limit_name(client: TestClient, monkeypatch):
    """Percent-encoded ``limit`` keys must not skip the decoded query gate."""
    monkeypatch.setenv("MAX_PAGE_SIZE", "10")
    auth = _signup(client, "pageenc@t.com")
    for q in ("l%69mit=999999", "%6Cimit=-1", "l%69mit=1&l%69mit=999999"):
        r = client.get(f"/api/customers?{q}", headers=auth)
        assert r.status_code == 400, (q, r.text)


def test_upload_path_requires_boundary(monkeypatch):
    """``/api/backup`` must not treat ``/api/backups`` as an upload."""
    from services.request_hardening import _is_upload_path, max_request_body_bytes, max_upload_body_bytes, _ceiling_for

    assert _is_upload_path("/api/backup") is True
    assert _is_upload_path("/api/backup/export") is True
    assert _is_upload_path("/api/backups") is False
    assert _is_upload_path("/api/agent") is True
    assert _is_upload_path("/api/agency") is False
    assert _ceiling_for("/api/backups") == max_request_body_bytes()
    assert _ceiling_for("/api/backup") == max_upload_body_bytes()


def test_query_string_cap(client: TestClient, monkeypatch):
    monkeypatch.setenv("MAX_QUERY_STRING_BYTES", "32")
    r = client.get("/api/customers?" + ("q=" + "a" * 100))
    assert r.status_code == 414


def test_ai_daily_budget_trips(client: TestClient, monkeypatch):
    monkeypatch.setenv("AI_USER_REQUESTS_PER_DAY", "2")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_DAY", "1000")
    monkeypatch.setenv("AI_USER_REQUESTS_PER_MONTH", "1000")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_MONTH", "1000")
    monkeypatch.setenv("AI_USER_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_USER_TOKENS_PER_MONTH", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_MONTH", "0")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")

    auth = _signup(client, "aibudget@t.com")
    assert client.post("/api/modules/ai_assistant/install", headers=auth).status_code in (200, 201)
    sid = client.post("/api/ai/sessions", headers=auth, json={}).json()["id"]
    client.patch("/api/settings", headers=auth, json={"ai_rate_limit_per_hour": "100"})

    class _Msg:
        def __init__(self, content):
            self.content = content
            self.tool_calls = None

    class _Choice:
        def __init__(self, content):
            self.message = _Msg(content)
            self.delta = type("D", (), {"content": content, "tool_calls": None})()
            self.finish_reason = "stop"

    class _Comp:
        def __init__(self, content):
            self.choices = [_Choice(content)]

    async def fake_acompletion(**kwargs):
        if kwargs.get("stream"):
            async def gen():
                yield _Comp("ok")
            return gen()
        # triage / reviewer
        return _Comp("general")

    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    for _ in range(2):
        with client.stream(
            "POST", "/api/ai/chat", headers=auth,
            json={"session_id": sid, "message": "hello"},
        ) as r:
            assert r.status_code == 200, r.read()
            list(r.iter_lines())

    r = client.post(
        "/api/ai/chat",
        headers=auth,
        json={"session_id": sid, "message": "hello again"},
    )
    assert r.status_code == 429, r.text
    body = r.json()["detail"]
    assert body["error"] == "ai_budget_exceeded"
    assert r.headers.get("Retry-After")


def test_ai_budgets_off_switch(client: TestClient, monkeypatch):
    monkeypatch.setenv("AI_BUDGETS_ENABLED", "false")
    monkeypatch.setenv("AI_USER_REQUESTS_PER_DAY", "1")
    from services.ai_budget import check_and_consume
    # Would trip if enabled
    check_and_consume(tenant_id=1, user_id=1, message="x")
    check_and_consume(tenant_id=1, user_id=1, message="x")
    out = check_and_consume(tenant_id=1, user_id=1, message="x")
    assert out.get("enabled") is False


def test_ai_budget_unit_trips(monkeypatch):
    from fastapi import HTTPException
    from services.ai_budget import check_and_consume, reset_budgets
    monkeypatch.setenv("AI_USER_REQUESTS_PER_DAY", "1")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_DAY", "0")
    monkeypatch.setenv("AI_USER_REQUESTS_PER_MONTH", "0")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_MONTH", "0")
    monkeypatch.setenv("AI_USER_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_USER_TOKENS_PER_MONTH", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_MONTH", "0")
    reset_budgets()
    check_and_consume(tenant_id=3, user_id=3, message="hi")
    try:
        check_and_consume(tenant_id=3, user_id=3, message="hi")
        assert False, "expected HTTPException"
    except HTTPException as exc:
        assert exc.status_code == 429
        assert exc.detail["error"] == "ai_budget_exceeded"
        assert exc.headers.get("Retry-After")


def test_ai_token_estimate_includes_history_and_tools(monkeypatch):
    from services.ai_budget import estimate_tokens
    monkeypatch.setenv("AI_MAX_STEPS", "2")
    monkeypatch.setenv("AI_ESTIMATED_TOOL_CHARS", "1000")
    monkeypatch.setenv("AI_ESTIMATED_SYSTEM_CHARS", "100")
    small = estimate_tokens("hi", history=[], system_prompt="sys")
    large = estimate_tokens(
        "hi",
        history=["a" * 4000, "b" * 4000],
        system_prompt="sys",
    )
    assert large > small
    # History alone adds ~2000 tokens (8000 chars / 4)
    assert large - small >= 1900
    # Tool ceiling is included even with empty history
    bare = estimate_tokens("x", history=[], system_prompt="")
    assert bare > 7674  # pipeline ceiling + tool chars/4


def test_captcha_required_on_signup_when_configured(client: TestClient, monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET", "test-secret")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "test-site")
    monkeypatch.setattr(
        "services.bot_protection.verify_captcha",
        lambda token, remoteip=None: token == "good",
    )
    bad = client.post("/api/auth/signup", json={
        "email": "cap1@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    assert bad.status_code == 403
    good = client.post("/api/auth/signup", json={
        "email": "cap2@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
        "captcha_token": "good",
    })
    assert good.status_code == 200, good.text


def test_progressive_captcha_on_login(client: TestClient, monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET", "test-secret")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "test-site")
    monkeypatch.setenv("CAPTCHA_AFTER_FAILURES", "2")
    monkeypatch.setenv("CAPTCHA_ALWAYS", "false")
    monkeypatch.setattr(
        "services.bot_protection.verify_captcha",
        lambda token, remoteip=None: token == "good",
    )
    client.post("/api/auth/signup", json={
        "email": "prog@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
        "captcha_token": "good",
    })
    # First failure: under threshold → 401
    r = client.post("/api/auth/login", data={"username": "prog@t.com", "password": "wrong"})
    assert r.status_code == 401
    # Second attempt: LoginAttempt count reaches threshold → CAPTCHA required
    r = client.post("/api/auth/login", data={"username": "prog@t.com", "password": "wrong"})
    assert r.status_code == 403
    assert "CAPTCHA" in r.json()["detail"]
    # With valid captcha, reaches credential check
    r = client.post(
        "/api/auth/login",
        data={"username": "prog@t.com", "password": "wrong", "captcha_token": "good"},
    )
    assert r.status_code == 401
    # public-config reports required_now so the UI can mount the widget
    cfg = client.get("/api/security/public-config").json()["captcha"]
    assert cfg["required_now"] is True
    assert cfg["after_failures"] == 2


def test_successful_login_does_not_trip_progressive_captcha(client: TestClient, monkeypatch):
    """Shared-NAT successes must not permanently force CAPTCHA."""
    monkeypatch.setenv("TURNSTILE_SECRET", "test-secret")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "test-site")
    monkeypatch.setenv("CAPTCHA_AFTER_FAILURES", "2")
    monkeypatch.setenv("CAPTCHA_ALWAYS", "false")
    monkeypatch.setattr(
        "services.bot_protection.verify_captcha",
        lambda token, remoteip=None: token == "good",
    )
    client.post("/api/auth/signup", json={
        "email": "ok@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
        "captcha_token": "good",
    })
    for _ in range(3):
        r = client.post(
            "/api/auth/login",
            data={"username": "ok@t.com", "password": "password123"},
        )
        assert r.status_code == 200, r.text
    # Still under progressive threshold — no CAPTCHA on a fresh wrong password
    r = client.post("/api/auth/login", data={"username": "ok@t.com", "password": "wrong"})
    assert r.status_code == 401
    assert client.get("/api/security/public-config").json()["captcha"]["required_now"] is False


def test_captcha_not_enforced_without_site_key(client: TestClient, monkeypatch):
    """Secret-only config must not soft-lock clients that cannot render a widget."""
    monkeypatch.setenv("TURNSTILE_SECRET", "test-secret")
    monkeypatch.delenv("TURNSTILE_SITE_KEY", raising=False)
    monkeypatch.setenv("CAPTCHA_AFTER_FAILURES", "1")
    monkeypatch.setenv("CAPTCHA_ALWAYS", "true")
    r = client.post("/api/auth/signup", json={
        "email": "nosite@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    assert r.status_code == 200, r.text
    cfg = client.get("/api/security/public-config").json()["captcha"]
    assert cfg["provider"] is None
    assert cfg["site_key"] is None
    assert cfg["required_on_signup"] is False


def test_production_signup_preflight_requires_site_key(client: TestClient, monkeypatch):
    """Secret-only CAPTCHA must fail production signup preflight (fail closed)."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SIGNUP_ENABLED", "true")
    monkeypatch.setenv("TURNSTILE_SECRET", "sekrit-only")
    monkeypatch.delenv("TURNSTILE_SITE_KEY", raising=False)
    monkeypatch.setenv("SIGNUP_EMAIL_VERIFICATION", "true")
    monkeypatch.setenv("SMTP_HOST", "localhost")
    monkeypatch.setenv("SIGNUP_BLOCK_DISPOSABLE", "true")
    r = client.post("/api/auth/signup", json={
        "email": "prod-nosite@t.com", "password": "password123",
        "full_name": "U", "company_name": "Co", "business_model": "simple",
    })
    assert r.status_code == 403
    assert "Turnstile" in r.json()["detail"] or "hCaptcha" in r.json()["detail"]


def test_public_config_exposes_site_key_only(client: TestClient, monkeypatch):
    monkeypatch.setenv("TURNSTILE_SECRET", "sekrit")
    monkeypatch.setenv("TURNSTILE_SITE_KEY", "site-public")
    r = client.get("/api/security/public-config")
    assert r.status_code == 200
    body = r.json()
    assert body["captcha"]["provider"] == "turnstile"
    assert body["captcha"]["site_key"] == "site-public"
    assert "required_now" in body["captcha"]
    assert "sekrit" not in r.text


def test_consume_budget_resets_via_clear(monkeypatch):
    from services.ai_budget import check_and_consume, reset_budgets
    monkeypatch.setenv("AI_USER_REQUESTS_PER_DAY", "1")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_DAY", "0")
    monkeypatch.setenv("AI_USER_REQUESTS_PER_MONTH", "0")
    monkeypatch.setenv("AI_TENANT_REQUESTS_PER_MONTH", "0")
    monkeypatch.setenv("AI_USER_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_DAY", "0")
    monkeypatch.setenv("AI_USER_TOKENS_PER_MONTH", "0")
    monkeypatch.setenv("AI_TENANT_TOKENS_PER_MONTH", "0")
    reset_budgets()
    check_and_consume(tenant_id=9, user_id=9, message="a")
    reset_budgets()
    check_and_consume(tenant_id=9, user_id=9, message="a")  # should not raise
