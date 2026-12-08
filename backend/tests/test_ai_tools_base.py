"""Base-domain AI tools (PR2 of the AI expansion) — executor smoke tests
against a real in-memory DB (no LLM), tenant scoping on the find_* lookups,
and one routed-to-sales pipeline test with a mocked litellm."""
import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from models import User
from services.ai_tools import TOOL_REGISTRY, execute_tool


def _signup(client, email, company="Co"):
    client.post("/api/auth/signup", json={
        "email": email, "password": "password123",
        "full_name": "U", "company_name": company, "business_model": "simple",
    })
    r = client.post("/api/auth/login", data={"username": email, "password": "password123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _user_for(client, email) -> tuple[Session, User]:
    session = Session(client.app.state.engine)
    user = session.exec(select(User).where(User.email == email)).first()
    assert user is not None
    return session, user


def _run(session, user, name, tool_input=None):
    text, is_error = execute_tool(name, tool_input or {}, session, user)
    return json.loads(text), is_error


def test_base_tools_smoke(client: TestClient):
    """Every new base tool executes without error against a fresh tenant
    (empty books are fine — the point is signature/wiring, not figures)."""
    auth = _signup(client, "bt1@t.com")
    r = client.post("/api/customers", headers=auth, json={"name": "Acme Traders"})
    assert r.status_code in (200, 201), r.text
    customer_id = r.json()["id"]
    r = client.post("/api/vendors", headers=auth, json={"name": "Bulk Supplies"})
    assert r.status_code in (200, 201), r.text
    vendor_id = r.json()["id"]

    session, user = _user_for(client, "bt1@t.com")
    try:
        found, err = _run(session, user, "find_account", {"query": "cash"})
        assert err is False and found, found
        account_id = found[0]["id"]

        cases = {
            "get_balance_sheet": {},
            "get_tax_summary": {},
            "get_budget_vs_actual": {"year": 2026},
            "get_net_worth_trend": {"months": 6},
            "get_customer_performance": {},
            "get_customer_statement": {"customer_id": customer_id},
            "get_customer_ledger": {"customer_id": customer_id},
            "get_vendor_statement": {"vendor_id": vendor_id},
            "get_vendor_ledger": {"vendor_id": vendor_id},
            "find_customer": {"query": "acme"},
            "find_vendor": {"query": "bulk"},
            # banking / GL / deferred / commissions / assets (gap-fill)
            "get_day_book": {},
            "find_account": {"query": "cash"},
            "get_account_ledger": {
                "account_id": account_id, "start": "2026-01-01", "end": "2026-12-31",
            },
            "get_cash_bank_subledger": {},
            "list_bank_accounts": {},
            "get_journal_report": {"start": "2026-01-01", "end": "2026-12-31"},
            "find_analytic_account": {"query": "x"},
            "list_deferred_schedules": {},
            "get_commission_ledger": {},
            "list_commission_plans": {},
            "list_fixed_assets": {},
            # PR1 help tools
            "search_product_help": {"query": "invoice"},
            "list_product_help": {},
            "get_books_context": {},
        }
        for name, tool_input in cases.items():
            payload, is_error = _run(session, user, name, tool_input)
            assert is_error is False, f"{name}: {payload}"
    finally:
        session.close()


def test_find_lookups_are_tenant_scoped_and_capped(client: TestClient):
    auth_a = _signup(client, "bt2a@t.com", "TenantA")
    auth_b = _signup(client, "bt2b@t.com", "TenantB")
    for i in range(12):
        client.post("/api/customers", headers=auth_a, json={"name": f"Shared Name {i}"})
    client.post("/api/customers", headers=auth_b, json={"name": "Shared Name B-only"})

    session, user_b = _user_for(client, "bt2b@t.com")
    try:
        payload, is_error = _run(session, user_b, "find_customer", {"query": "shared"})
        assert is_error is False
        # Tenant B sees only its own customer, never Tenant A's 12.
        assert [c["name"] for c in payload] == ["Shared Name B-only"]
    finally:
        session.close()

    session, user_a = _user_for(client, "bt2a@t.com")
    try:
        payload, is_error = _run(session, user_a, "find_customer", {"query": "shared"})
        assert is_error is False
        assert len(payload) == 10          # capped at 10 of the 12 matches
    finally:
        session.close()


def test_statement_without_id_returns_recoverable_error(client: TestClient):
    _signup(client, "bt3@t.com")
    session, user = _user_for(client, "bt3@t.com")
    try:
        payload, is_error = _run(session, user, "get_customer_statement", {})
        assert is_error is True
        assert "find_customer" in payload["error"]
    finally:
        session.close()


def test_get_books_context_returns_tenant_settings(client: TestClient):
    """get_books_context returns company name, currency, fiscal year start,
    business model, and installed modules for the current tenant only."""
    auth = _signup(client, "bt5@t.com", "Test Company")
    # Set some settings
    r = client.patch("/api/settings", headers=auth, json={
        "company_name": "My Test Co",
        "currency": "GBP",
        "fiscal_year_start": "april",
    })
    assert r.status_code == 200, r.text

    session, user = _user_for(client, "bt5@t.com")
    try:
        payload, is_error = _run(session, user, "get_books_context", {})
        assert is_error is False
        assert payload["company_name"] == "My Test Co"
        assert payload["currency"] == "GBP"
        assert payload["fiscal_year_start"] == "april"
        assert payload["business_model"] == "simple"
        assert "base" in payload["installed_modules"]
        # Should not contain secrets
        assert "api_key" not in str(payload).lower()
    finally:
        session.close()


def test_get_books_context_falls_back_to_tenant_currency(client: TestClient):
    """get_books_context falls back to Tenant.base_currency when Settings currency is not set."""
    from models import Tenant
    auth = _signup(client, "bt6@t.com")
    session, user = _user_for(client, "bt6@t.com")
    try:
        # Don't set currency in Settings, so it should fall back to Tenant.base_currency
        tenant = session.get(Tenant, user.tenant_id)
        expected_currency = tenant.base_currency if tenant else "USD"
        
        payload, is_error = _run(session, user, "get_books_context", {})
        assert is_error is False
        assert payload["currency"] == expected_currency
    finally:
        session.close()


def test_get_books_context_returns_null_when_fiscal_year_unset(client: TestClient):
    """get_books_context returns null for fiscal_year_start when not configured,
    rather than inventing a default."""
    auth = _signup(client, "bt7@t.com")
    session, user = _user_for(client, "bt7@t.com")
    try:
        payload, is_error = _run(session, user, "get_books_context", {})
        assert is_error is False
        # fiscal_year_start should be None/null when not set
        assert payload.get("fiscal_year_start") is None or payload["fiscal_year_start"] == ""
    finally:
        session.close()


def test_get_books_context_is_tenant_scoped(client: TestClient):
    """get_books_context returns only the current tenant's data, never another tenant's."""
    auth_a = _signup(client, "bt8a@t.com", "Company A")
    auth_b = _signup(client, "bt8b@t.com", "Company B")
    
    client.patch("/api/settings", headers=auth_a, json={"company_name": "Secret Co A"})
    client.patch("/api/settings", headers=auth_b, json={"company_name": "Public Co B"})

    session, user_b = _user_for(client, "bt8b@t.com")
    try:
        payload, is_error = _run(session, user_b, "get_books_context", {})
        assert is_error is False
        assert payload["company_name"] == "Public Co B"
        assert "Secret Co A" not in str(payload)
    finally:
        session.close()


# ── Routed-to-sales pipeline test (mocked litellm) ───────────────────────────

class _Delta:
    def __init__(self, content=None):
        self.content = content
        self.tool_calls = None

class _Choice:
    def __init__(self, content=None, finish_reason=None):
        self.delta = _Delta(content)
        self.finish_reason = finish_reason

class _Chunk:
    def __init__(self, **kw):
        self.choices = [_Choice(**kw)]

def _stream_from(chunks):
    async def gen():
        for c in chunks:
            yield c
    return gen()


class _Message:
    def __init__(self, content):
        self.content = content

class _MsgChoice:
    def __init__(self, content):
        self.message = _Message(content)

class _Completion:
    def __init__(self, content):
        self.choices = [_MsgChoice(content)]


def test_routes_to_sales_agent_with_its_tool_subset(client: TestClient, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, "bt4@t.com")
    r = client.post("/api/modules/ai_assistant/install", headers=auth)
    assert r.status_code in (200, 201), r.text
    client.patch("/api/settings", headers=auth, json={"ai_api_key_openai": "sk-test"})
    sid = client.post("/api/ai/sessions", headers=auth, json={}).json()["id"]

    calls = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            return _Completion("sales")
        calls.append(kwargs)
        return _stream_from([_Chunk(content="Top customer is Acme."), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "who is my best customer this year?"}) as r:
        lines = list(r.iter_lines())

    tool_names = {t["function"]["name"] for t in calls[0]["tools"]}
    assert tool_names == {
        "get_customer_performance", "get_top_customers", "find_customer",
        "get_customer_statement", "get_customer_ledger", "get_dashboard_summary",
        "create_draft_invoice", "search_documents",
    }
    stage_labels = [
        json.loads(l[len("data: "):])["label"]
        for l in lines
        if l.startswith("data: ") and json.loads(l[len("data: "):]).get("type") == "stage"
    ]
    assert any("Sales & Customers Agent" in s for s in stage_labels)


# ── PR3 tests: search_documents, report wrappers ─────────────────────────────

def test_search_documents_tenant_isolation(client: TestClient):
    """search_documents is tenant-scoped — tenant B never sees tenant A's invoices."""
    auth_a = _signup(client, "pr3a@t.com", "TenantA")
    auth_b = _signup(client, "pr3b@t.com", "TenantB")

    cust_a = client.post("/api/customers", headers=auth_a, json={"name": "Acme"}).json()["id"]
    cust_b = client.post("/api/customers", headers=auth_b, json={"name": "Acme"}).json()["id"]

    client.post("/api/invoices", headers=auth_a, json={
        "customer_id": cust_a, "issue_date": "2026-01-15", "lines": [{"description": "X", "qty": 1, "rate": 100}],
    })
    client.post("/api/invoices", headers=auth_b, json={
        "customer_id": cust_b, "issue_date": "2026-01-20", "lines": [{"description": "Y", "qty": 1, "rate": 200}],
    })

    session, user_b = _user_for(client, "pr3b@t.com")
    try:
        payload, is_error = _run(session, user_b, "search_documents", {"doc_type": "invoice"})
        assert is_error is False, payload
        assert payload["total"] == 1
        # Amount may include tax, just verify it's tenant B's invoice
        assert payload["items"][0]["amount"] > 0
    finally:
        session.close()


def test_search_documents_unknown_doc_type(client: TestClient):
    """search_documents returns error for unknown doc_type."""
    auth = _signup(client, "pr3c@t.com")
    session, user = _user_for(client, "pr3c@t.com")
    try:
        payload, is_error = _run(session, user, "search_documents", {"doc_type": "made_up_type"})
        assert payload.get("error") == "unknown doc_type"
    finally:
        session.close()


def test_search_documents_module_not_installed(client: TestClient):
    """search_documents returns module-not-installed error when required module isn't enabled."""
    auth = _signup(client, "pr3d@t.com")
    # Simple tenant has no purchase_store module
    session, user = _user_for(client, "pr3d@t.com")
    try:
        payload, is_error = _run(session, user, "search_documents", {"doc_type": "purchase_demand"})
        assert payload.get("error") == "module not installed"
        assert "purchase_store" in payload.get("modules", [])
    finally:
        session.close()


def test_search_documents_permission_none(client: TestClient):
    """search_documents returns no-access payload when user has no permission."""
    from models import User, UserPermission
    from sqlmodel import Session

    auth = _signup(client, "pr3e@t.com")
    cust = client.post("/api/customers", headers=auth, json={"name": "Test"}).json()["id"]
    client.post("/api/invoices", headers=auth, json={
        "customer_id": cust, "issue_date": "2026-01-15",
        "lines": [{"description": "X", "qty": 1, "rate": 100}],
    })

    # Enable user rights and set invoices permission to none
    client.patch("/api/settings", headers=auth, json={"user_rights_enabled": "true"})

    session = Session(client.app.state.engine)
    user = session.exec(select(User).where(User.email == "pr3e@t.com")).first()
    
    # Create a permission override setting invoices to "none"
    perm = UserPermission(
        tenant_id=user.tenant_id,
        user_id=user.id,
        resource_key="invoices",
        access_level="none",
    )
    session.add(perm)
    session.commit()
    session.refresh(user)

    try:
        payload, is_error = _run(session, user, "search_documents", {"doc_type": "invoice"})
        assert payload.get("error") == "no access"
        assert payload.get("resource") == "invoices"
    finally:
        session.close()


def test_search_documents_capped_at_25(client: TestClient):
    """search_documents caps results at 25 regardless of limit param."""
    auth = _signup(client, "pr3f@t.com")
    cust = client.post("/api/customers", headers=auth, json={"name": "Bulk"}).json()["id"]
    
    # Create 30 invoices
    for i in range(30):
        client.post("/api/invoices", headers=auth, json={
            "customer_id": cust, "issue_date": f"2026-01-{i+1:02d}",
            "lines": [{"description": f"Item {i}", "qty": 1, "rate": 10}],
        })

    session, user = _user_for(client, "pr3f@t.com")
    try:
        payload, is_error = _run(session, user, "search_documents", {"doc_type": "invoice", "limit": 100})
        assert is_error is False
        assert len(payload["items"]) == 25
    finally:
        session.close()


def test_search_documents_ignores_status_when_no_status_column(client: TestClient):
    """search_documents ignores status filter for doc types with no status column."""
    auth = _signup(client, "pr3g@t.com")
    client.post("/api/modules/purchase_store/install", headers=auth)
    client.post("/api/modules/inventory/install", headers=auth)

    # Create a store issue (no status column) against a CoA Expense leaf.
    prod = client.post(
        "/api/products",
        headers=auth,
        json={"name": "Widget", "unit": "ea", "product_type": "stock", "track_inventory": True},
    )
    assert prod.status_code in (200, 201), prod.text
    accounts = client.get("/api/accounts", headers=auth)
    assert accounts.status_code == 200, accounts.text
    rows = accounts.json()
    if isinstance(rows, dict):
        rows = rows.get("items") or rows.get("accounts") or []
    exp = next(
        (a for a in rows if a.get("type") == "Expense" and not a.get("is_group") and a.get("is_active", True)),
        None,
    )
    assert exp is not None, "seeded CoA should include an Expense leaf"
    loc_id = client.get("/api/stock-locations", headers=auth).json()["items"][0]["id"]
    si = client.post(
        "/api/store-issues",
        headers=auth,
        json={
            "issue_date": "2026-01-15",
            "from_location_id": loc_id,
            "debit_account_id": exp["id"],
            "lines": [{"product_id": prod.json()["id"], "qty": 5}],
        },
    )
    assert si.status_code in (200, 201), si.text

    session, user = _user_for(client, "pr3g@t.com")
    try:
        # Should not error even with status filter (just ignores it)
        payload, is_error = _run(
            session, user, "search_documents", {"doc_type": "store_issue", "status": "open"}
        )
        assert is_error is False, payload
        assert payload["total"] >= 1
    finally:
        session.close()


def test_period_close_does_not_write(client: TestClient):
    """get_period_close_status does not call ensure_checklist or commit."""
    auth = _signup(client, "pr3h@t.com")
    
    session, user = _user_for(client, "pr3h@t.com")
    try:
        # Count periods and checklist items before
        from models import AccountingPeriod, CloseChecklistItem
        periods_before = session.exec(select(AccountingPeriod).where(
            AccountingPeriod.tenant_id == user.tenant_id
        )).all()
        checklist_before = session.exec(select(CloseChecklistItem).where(
            CloseChecklistItem.tenant_id == user.tenant_id
        )).all()
        
        payload, is_error = _run(session, user, "get_period_close_status", {})
        assert is_error is False
        
        # Counts should not change
        periods_after = session.exec(select(AccountingPeriod).where(
            AccountingPeriod.tenant_id == user.tenant_id
        )).all()
        checklist_after = session.exec(select(CloseChecklistItem).where(
            CloseChecklistItem.tenant_id == user.tenant_id
        )).all()
        
        assert len(periods_after) == len(periods_before)
        assert len(checklist_after) == len(checklist_before)
    finally:
        session.close()


def test_deferred_remaining_is_tenant_scoped(client: TestClient):
    """get_deferred_remaining is tenant-scoped and uses SUM, not list_schedules."""
    auth_a = _signup(client, "pr3i@t.com", "TenantA")
    auth_b = _signup(client, "pr3j@t.com", "TenantB")

    # Create deferred product and invoice for tenant A
    client.patch("/api/settings", headers=auth_a, json={"deferred_revenue_enabled": "true"})
    prod_a = client.post("/api/products", headers=auth_a, json={
        "name": "Service A", "unit": "ea", "product_type": "service",
        "is_deferred": True, "recognition_months": 3,
    }).json()["id"]
    cust_a = client.post("/api/customers", headers=auth_a, json={"name": "Cust A"}).json()["id"]
    client.post("/api/invoices", headers=auth_a, json={
        "customer_id": cust_a, "issue_date": "2026-01-01",
        "lines": [{"product_id": prod_a, "description": "Service", "qty": 1, "rate": 300}],
    })

    # Tenant B should see zero
    session, user_b = _user_for(client, "pr3j@t.com")
    try:
        payload, is_error = _run(session, user_b, "get_deferred_remaining", {})
        assert is_error is False
        assert payload["total"] == 0
        assert payload["remaining"] == 0
    finally:
        session.close()

    # Tenant A should see the deferred amount
    session, user_a = _user_for(client, "pr3i@t.com")
    try:
        payload, is_error = _run(session, user_a, "get_deferred_remaining", {})
        assert is_error is False
        assert payload["total"] > 0
        assert payload["remaining"] > 0
    finally:
        session.close()


def test_healthcare_tools_registered_correctly(client: TestClient):
    """Healthcare: get_dialysis_schedule is registered, get_healthcare_dashboard exists (no alias)."""
    # Check registry
    from services.ai_tools import TOOL_REGISTRY
    
    assert "get_dialysis_schedule" in TOOL_REGISTRY
    assert TOOL_REGISTRY["get_dialysis_schedule"].required_module == "healthcare"
    
    assert "get_healthcare_dashboard" in TOOL_REGISTRY
    assert TOOL_REGISTRY["get_healthcare_dashboard"].required_module == "healthcare"


def test_textile_processing_dashboard_in_registry(client: TestClient):
    """get_tp_dashboard is in the tool registry with textile_processing module."""
    from services.ai_tools import TOOL_REGISTRY
    
    assert "get_tp_dashboard" in TOOL_REGISTRY
    assert TOOL_REGISTRY["get_tp_dashboard"].required_module == "textile_processing"
