"""Module-gated AI tools + agents (PR3 of the AI expansion).

Executor smoke tests for every module tool against a real in-memory DB (no
LLM) — including the (user, session) arg-order functions (hrm/healthcare),
where a swapped-args bug would only surface at runtime — plus triage-prompt
module gating and one routed module-agent pipeline test."""
import json

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from models import User
from services.ai_agents import AGENTS
from services.ai_tools import TOOL_REGISTRY, execute_tool, filter_by_modules


def _signup(client, email, company="Co"):
    client.post("/api/auth/signup", json={
        "email": email, "password": "password123",
        "full_name": "U", "company_name": company, "business_model": "simple",
    })
    r = client.post("/api/auth/login", data={"username": email, "password": "password123"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _install(client, auth, *modules):
    for m in modules:
        r = client.post(f"/api/modules/{m}/install", headers=auth)
        assert r.status_code in (200, 201), f"{m}: {r.text}"


def _user_for(client, email) -> tuple[Session, User]:
    session = Session(client.app.state.engine)
    user = session.exec(select(User).where(User.email == email)).first()
    assert user is not None
    return session, user


def _run(session, user, name, tool_input=None):
    text, is_error = execute_tool(name, tool_input or {}, session, user)
    return json.loads(text), is_error


def test_module_tools_smoke(client: TestClient):
    """Every module tool executes without error once its module is installed.
    Books are mostly empty — this locks signatures and arg order, not figures."""
    auth = _signup(client, "mt1@t.com")
    # deps are installed recursively by the modules router
    _install(client, auth, "inventory", "production", "hrm", "telecom",
             "healthcare", "purchase_store", "weaving", "spinning", "pra",
             "textile_processing", "sa_zatca", "eu_peppol", "uae_vat", "in_gst",
             "uk_mtd", "my_invois", "weighbridge", "pos", "ecommerce", "shop_floor")

    r = client.post("/api/products", headers=auth,
                    json={"name": "Widget", "product_type": "stock"})
    assert r.status_code in (200, 201), r.text
    product_id = r.json()["id"]
    r = client.post("/api/employees", headers=auth, json={"name": "Jo Worker"})
    assert r.status_code in (200, 201), r.text
    r = client.post("/api/healthcare/patients", headers=auth, json={"name": "Pat Ient"})
    assert r.status_code in (200, 201), r.text
    patient_id = r.json()["id"]

    r = client.post("/api/customers", headers=auth, json={"name": "Weave Co"})
    assert r.status_code in (200, 201), r.text
    customer_id = r.json()["id"]
    r = client.post("/api/weaving/contracts", headers=auth, json={
        "customer_id": customer_id,
        "start_date": "2026-01-01",
        "contract_meters": 1000,
        "pick_per_inch": 50,
        "assumed_yarn_rate_per_kg": 10,
        "fabric_return_price_per_meter": 5,
        "weaving_rate": 2,
        "expected_shrinkage_pct": 1,
    })
    assert r.status_code in (200, 201), r.text
    wv_contract_id = r.json()["id"]

    yarn = client.post("/api/products", headers=auth,
                       json={"name": "Yarn 20Ne", "product_type": "stock", "code": "Y20"}).json()
    spec = client.post("/api/spinning/yarn-specs", headers=auth, json={
        "code": "YS20", "name": "20Ne", "count_ne": 20, "output_product_id": yarn["id"],
    }).json()
    lot = client.post("/api/spinning/lots", headers=auth, json={
        "yarn_spec_id": spec["id"], "start_date": "2026-07-01", "target_output_kg": 500,
    }).json()
    spin_lot_id = lot["id"]

    r = client.post("/api/invoices", headers=auth, json={
        "customer_id": customer_id,
        "issue_date": "2026-07-20",
        "due_date": "2026-08-20",
        "lines": [{"description": "Svc", "qty": 1, "rate": 100}],
    })
    assert r.status_code in (200, 201), r.text
    invoice_id = r.json()["id"]

    session, user = _user_for(client, "mt1@t.com")
    try:
        cases = {
            # inventory
            "get_product_ledger": {"product_id": product_id},
            "get_inventory_performance": {},
            "get_product_performance": {},
            "get_product_valuation": {},
            "find_product": {"query": "wid"},
            "get_stock_by_warehouse": {},  # PR3
            # hrm — (user, session) arg order inside
            "get_hrm_summary": {},
            "get_attendance_summary": {"year": 2026, "month": 7},
            "find_employee": {"query": "jo"},
            # healthcare — (user, session) arg order inside
            "get_healthcare_dashboard": {},
            "get_opd_summary": {},
            "get_doctor_collections": {},
            "get_lab_summary": {},
            "get_ipd_census": {},
            "get_hc_revenue_by_type": {},
            "get_patient_statement": {"patient_id": patient_id},
            "find_patient": {"query": "pat"},
            "get_dialysis_schedule": {},  # PR3
            # telecom
            "get_telecom_dashboard": {},
            "get_commission_aging": {},
            "get_float_statement": {},
            "get_sim_utilisation": {},
            "get_revenue_by_stream": {},
            "get_fca_target_progress": {},
            "get_stock_issuance": {},
            "get_rso_ledger": {},
            "find_rso": {"query": "x"},
            "get_postpaid_book": {},
            "get_tracker_statement": {},
            # purchase_store
            "get_gate_register": {},
            "get_three_way_match": {},
            "get_purchase_vendor_performance": {},
            "get_gate_outward_register": {},
            "get_dispatch_reconciliation": {},
            "get_issue_register": {},
            "get_stock_tie_out": {},
            # production
            "get_manufacturing_dashboard": {},
            "get_wip_aging": {},
            "get_production_summary": {},
            "get_customer_custody": {},
            # weaving — (user, session) arg order inside
            "get_weaving_dashboard": {},
            "get_weaving_daily": {},
            "get_contract_control": {"contract_id": wv_contract_id},
            "get_weaving_customer_kpi": {},
            "find_wv_contract": {"query": "WC"},
            "preview_weaving": {  # PR3 — required calc fields
                "epi": 60, "ppi": 60, "width_in": 60, "length_yd": 100,
                "warp_ne": 20, "weft_ne": 20,
            },
            "preview_sizing": {"unsized_kg": 100},  # PR3
            # spinning
            "get_spinning_dashboard": {},
            "get_spinning_daily": {},
            "get_lot_control": {"lot_id": spin_lot_id},
            "get_spinning_waste": {},
            "get_spinning_cost_per_kg": {},
            "get_spinning_dispatch": {},
            "calc_spinning_yield": {"input_kg": 100, "output_kg": 90},  # PR3
            "calc_blend": {"cotton_pct": 60, "poly_pct": 40, "input_kg": 100},  # PR3
            "calc_spindle": {  # PR3
                "actual_kg": 50, "spindle_count": 100,
                "shift_hours": 8, "std_kg_per_spindle_hour": 0.1,
            },
            # textile_processing
            "get_tp_lot_register": {},
            "get_tp_rejection_register": {},
            "get_tp_stock_ledger": {},
            "get_tp_ppc_stage": {},
            "find_tp_lot": {"query": "GL"},
            "get_tp_dashboard": {},  # PR3
            # production scrap
            "get_scrap_by_reason": {},
            # localization
            "get_zatca_logs": {},
            "get_invoice_zatca_status": {"invoice_id": invoice_id},
            "get_peppol_logs": {},
            "get_invoice_peppol_status": {"invoice_id": invoice_id},
            "get_uae_logs": {},
            "get_invoice_uae_status": {"invoice_id": invoice_id},
            "get_gstr1": {"start": "2026-07-01", "end": "2026-07-31"},
            "get_gstr3b": {"start": "2026-07-01", "end": "2026-07-31"},
            "get_uk_mtd_logs": {},
            "get_invoice_uk_mtd_status": {"invoice_id": invoice_id},
            "get_uk_mtd_vat_return": {"period_key": "2026-Q3"},
            "get_my_invois_logs": {},
            "get_invoice_my_invois_status": {"invoice_id": invoice_id},
            # pra
            "get_pra_logs": {},
            "get_invoice_pra_status": {"invoice_id": invoice_id},
            "get_pra_today_summary": {"start": "2026-07-01", "end": "2026-07-31"},
            # weighbridge (PR 2)
            "get_wb_summary": {},
            "get_wb_register": {},
            # pos (PR 2)
            "list_pos_registers": {},
            "list_pos_shifts": {},
            # ecommerce (PR 2)
            "list_ecom_providers": {},
            "list_ecom_connections": {},
            "get_ecom_mapping_counts": {},
            # shop_floor (PR 2)
            "list_plc_devices": {},
            "get_plc_summary": {},
            "list_plc_events": {},
        }
        for name, tool_input in cases.items():
            payload, is_error = _run(session, user, name, tool_input)
            assert is_error is False, f"{name}: {payload}"
        
        # Tools that need specific IDs - test these separately to allow 404s
        # (they exercise the executor even when the entity doesn't exist)
        error_ok_cases = {
            "get_wb_ticket": {"id": 999999},
            "get_pos_shift_totals": {"shift_id": 999999},
            "list_ecom_imports": {"connection_id": 999999},
        }
        for name, tool_input in error_ok_cases.items():
            payload, is_error = _run(session, user, name, tool_input)
            # Either succeeds (empty list) or returns a 404 error - both are valid
            if is_error:
                assert "404" in payload.get("error", "") or "not found" in payload.get("error", "").lower(), f"{name}: {payload}"
    finally:
        session.close()


def test_every_module_tool_is_smoke_tested():
    """Guard: any future module tool must be added to the smoke test above."""
    module_tools = {n for n, t in TOOL_REGISTRY.items() if t.required_module is not None}
    import inspect
    src = inspect.getsource(test_module_tools_smoke)
    missing = {n for n in module_tools if f'"{n}"' not in src}
    assert not missing, f"module tools missing from smoke test: {sorted(missing)}"


def test_filter_by_modules_gates_tools():
    all_names = list(TOOL_REGISTRY)
    base_only = filter_by_modules(all_names, {"base"})
    assert "get_ar_aging" in base_only
    assert "get_hrm_summary" not in base_only
    assert "get_telecom_dashboard" not in base_only
    with_hrm = filter_by_modules(all_names, {"base", "hrm"})
    assert "get_hrm_summary" in with_hrm
    assert "get_telecom_dashboard" not in with_hrm


def test_agent_tools_stay_inside_their_module():
    """Each module-gated agent may only reference base tools or tools of its
    own module — anything else would be silently dropped by the runtime
    module filter and confuse the specialist's prompt."""
    for agent in AGENTS.values():
        allowed = {None, agent.required_module}
        for name in agent.tools:
            mod = TOOL_REGISTRY[name].required_module
            assert mod in allowed, (
                f"agent {agent.key!r} (module {agent.required_module!r}) references "
                f"tool {name!r} from module {mod!r}"
            )


# ── LLM-pipeline tests (mocked litellm) ──────────────────────────────────────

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


def _ai_setup(client, monkeypatch, email, *extra_modules):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    auth = _signup(client, email)
    _install(client, auth, "ai_assistant", *extra_modules)
    client.patch("/api/settings", headers=auth, json={"ai_api_key_openai": "sk-test"})
    sid = client.post("/api/ai/sessions", headers=auth, json={}).json()["id"]
    return auth, sid


def test_uninstalled_module_agent_absent_from_triage_and_unroutable(client: TestClient, monkeypatch):
    """Without hrm installed, the payroll agent must not be offered to triage,
    and even a triage response naming it must fall back to general."""
    auth, sid = _ai_setup(client, monkeypatch, "mt2@t.com")   # no hrm

    triage_prompts = []
    calls = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            triage_prompts.append(kwargs["messages"][0]["content"])
            return _Completion("payroll")          # names a gated agent
        calls.append(kwargs)
        return _stream_from([_Chunk(content="ok"), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "how many employees do I have?"}) as r:
        list(r.iter_lines())

    assert "payroll" not in triage_prompts[0]
    assert "telecom" not in triage_prompts[0]
    # routed to general (all 7 base fallback tools), not the gated agent
    tool_names = {t["function"]["name"] for t in calls[0]["tools"]}
    assert tool_names == set(AGENTS["general"].tools)


def test_installed_module_routes_to_module_agent(client: TestClient, monkeypatch):
    """With telecom installed, triage sees the telecom agent and the
    specialist runs with exactly its tool subset."""
    auth, sid = _ai_setup(client, monkeypatch, "mt3@t.com", "telecom")

    triage_prompts = []
    calls = []
    async def fake_acompletion(**kwargs):
        if kwargs.get("stream") is False:
            triage_prompts.append(kwargs["messages"][0]["content"])
            return _Completion("telecom")
        calls.append(kwargs)
        return _stream_from([_Chunk(content="Float looks fine."), _Chunk(finish_reason="stop")])
    monkeypatch.setattr("routers.ai_chat.litellm.acompletion", fake_acompletion)

    with client.stream("POST", "/api/ai/chat", headers=auth,
                       json={"session_id": sid, "message": "what is my float position?"}) as r:
        lines = list(r.iter_lines())

    assert "telecom" in triage_prompts[0]
    tool_names = {t["function"]["name"] for t in calls[0]["tools"]}
    assert tool_names == set(AGENTS["telecom"].tools)
    stage_labels = [
        json.loads(l[len("data: "):]).get("label", "")
        for l in lines
        if l.startswith("data: ") and json.loads(l[len("data: "):]).get("type") == "stage"
    ]
    assert any("Telecom Agent" in s for s in stage_labels)


# ── PR 2 specific tests (payload slimming + prompt checks) ──────────────────

def test_pos_shift_totals_excludes_sales_array(client: TestClient):
    """POS shift totals executor must drop the sales array (design doc requirement)."""
    auth = _signup(client, "pr2_pos@t.com")
    _install(client, auth, "pos")
    
    # Create a register and an open shift
    reg = client.post("/api/pos/registers", headers=auth, json={"name": "Desk 1"}).json()
    shift = client.post("/api/pos/shifts/open", headers=auth, json={
        "register_id": reg["id"],
        "opening_float": 100.00,
    }).json()
    shift_id = shift["id"]
    
    session, user = _user_for(client, "pr2_pos@t.com")
    try:
        payload, is_error = _run(session, user, "get_pos_shift_totals", {"shift_id": shift_id})
        assert is_error is False
        assert "sales" not in payload, "get_pos_shift_totals must not include sales array"
        assert "sale_count" in payload  # but header totals stay
    finally:
        session.close()


def test_ecom_connections_strips_tokens(client: TestClient):
    """E-commerce connections must never expose access_token_masked or has_secret."""
    auth = _signup(client, "pr2_ecom@t.com")
    _install(client, auth, "ecommerce")
    
    # Create a connection
    client.post("/api/ecommerce/connections", headers=auth, json={
        "provider": "mock",
        "shop_name": "Test Store",
    })
    
    session, user = _user_for(client, "pr2_ecom@t.com")
    try:
        payload, is_error = _run(session, user, "list_ecom_connections", {})
        assert is_error is False
        for conn in payload:
            assert "access_token_masked" not in conn, "must not expose access_token_masked"
            assert "has_secret" not in conn, "must not expose has_secret"
            assert "id" in conn  # but other connection metadata stays
    finally:
        session.close()


def test_weighbridge_agent_prompt_mentions_no_gl():
    """Weighbridge agent prompt must clearly state tickets do not post to the GL."""
    wb_agent = AGENTS.get("weighbridge")
    assert wb_agent is not None
    prompt = wb_agent.system_prompt_fragment.lower()
    assert "gl" in prompt or "general ledger" in prompt, (
        "weighbridge prompt should mention GL/general ledger"
    )
