# AI Chat — Agentic Coverage Review

Living map of dedicated specialist agents vs installable modules / IFRS features.
Regenerate counts by importing `services.ai_agents.AGENTS` and `services.ai_tools.TOOL_REGISTRY`.

**Last updated:** 2026-12-05 (PR 3: search_documents + report wrappers + approvals — 151 tools, 34 agents)

## Pipeline (unchanged)

Triage → Specialist (`run_tool_loop`) → Reviewer → Drafting  
See `backend/routers/ai_chat.py`. Tool schemas/labels/dispatch derive from `TOOL_REGISTRY`.

## Roster summary

| Tier | Agents |
|------|--------|
| Base | receivables, payables, financial_reports, sales, banking, deferred_rev, staff_commissions, fixed_assets, leases, consol, **screen_help**, general, data_entry |
| Module | inventory, payroll, healthcare, telecom, purchasing, store_ops, manufacturing, weaving, spinning, textile_proc, **weighbridge**, **pos_desk**, **ecom_sync**, **plc_floor**, pra_status, zatca_status, peppol_status, uae_einvoice, india_gst, **uk_mtd_vat**, **my_invois** |

**Total:** 34 agents, 151 tools (after PR 1+2+3)

## Coverage by module / feature

| Area | Status | Agent / notes |
|------|--------|----------------|
| Base AR/AP/FS/banking | **Complete** | Multiple specialists + search_documents + bank rec/feeds |
| Screen help | **Added (PR1)** | screen_help agent + product help catalog |
| inventory / hrm / healthcare / telecom | **Complete** | Full report wraps + search_documents + dialysis schedule |
| purchase_store | **Complete** | purchasing + store_ops + search_documents (23 doc types) |
| production | **Complete** | manufacturing + search_documents (PO/BOM/GRN) |
| weaving | **Complete** | Dashboard/daily/contract/KPI + calculators (preview_weaving, preview_sizing) |
| spinning | **Complete** | + waste, cost/kg, dispatch + calculators (yield/blend/spindle) |
| textile_processing | **Complete** | textile_proc + 6 tools + get_tp_dashboard |
| weighbridge / pos / ecommerce / shop_floor | **Added (PR2)** | 4 new agents, 11 tools |
| pra / sa_zatca / eu_peppol / uae_vat / in_gst / uk_mtd / my_invois | **Complete** | Dedicated compliance agents |
| IFRS 16 leases | Complete | leases (settings-gated at runtime) |
| IFRS 10 consol + IC | Complete | consol |
| Fixed assets rollforward | Complete | on fixed_assets |
| Ops home bag | Complete | get_operations_summary on general |
| Approvals | **Added (PR3)** | list_pending_approvals on general |

## Recent additions (PR 1+2+3)

**PR 1 (screen_help):**
- screen_help agent (always-on)
- search_product_help / list_product_help / get_books_context

**PR 2 (module agents):**
- weighbridge / pos_desk / ecom_sync / plc_floor agents
- 11 new module tools (weighbridge summary/register/ticket, POS registers/shifts/totals, ecom providers/connections/imports/mapping, PLC devices/summary/events)

**PR 3 (search_documents + report wrappers):**
- search_documents (23 document types, permission-gated, tenant-scoped)
- WHT / CIT / dimensional P&L / tax return / contract balances
- Bank reconciliation list/detail + feed status
- Deferred revenue remaining-balance summary
- Period-close status (locked periods + checklist)
- Healthcare dialysis schedule
- Textile processing dashboard KPIs
- Spinning/weaving calculator previews (yield/blend/spindle, weaving/sizing)
- list_pending_approvals

## Remaining gaps

None in core functionality. Future enhancements could include:
- Write operations beyond create_draft_invoice and update_customer_email
- Multi-step workflows (e.g., approve + post in one conversation)
- Proactive insights beyond list_agent_suggestions

## Invariants

- Every `AgentDef.tools` name ∈ `TOOL_REGISTRY` (import-time assert)
- No agent key is a substring of another (triage fallback)
- Module agents only reference base tools or their own module’s tools
- Every `required_module != None` tool appears in `test_module_tools_smoke`
