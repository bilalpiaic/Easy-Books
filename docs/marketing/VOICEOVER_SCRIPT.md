# Easy-Books — Presentation Voiceover Script

_Generated from 12 slides._

## Slide 1: Easy-Books

**Duration (approx):** 14.5s

- Double-entry bookkeeping for SMEs — with industry depth
- FastAPI · Next.js · IFRS-aligned · Multi-tenant
- Desktop · Docker · pilot host DigitalOcean Singapore (Vercel is preview only)

> Welcome to Easy-Books — modern double-entry bookkeeping built for growing SMEs. One product that combines familiar accounting with deep industry workflows, IFRS worksheets, and an agentic AI assistant.

## Slide 2: The SME accounting gap

**Duration (approx):** 14.0s

- QuickBooks is friendly — but thin on vertical ops
- Odoo is deep — but heavy to adopt and run
- Spreadsheets drift — no single source of financial truth
- Local ownership and SaaS agility rarely coexist

> Most SMEs are stuck between tools that are easy but shallow, and ERPs that are powerful but expensive to adopt. Easy-Books closes that gap with one general ledger and installable industry packs.

## Slide 3: One GL. Every number lives there.

**Duration (approx):** 14.8s

- Browser → Next.js → FastAPI → posting.py
- Invariant: sum of debits equals sum of credits
- Decimal money · tenant isolation · period locks
- No shadow balances — reports read live journal entries

> Architecture is deliberate. Every financial write goes through a single posting service. Debits always equal credits. Money is Decimal. Tenants never leak. What you see on a report is what hit the journal.

## Slide 4: Industry packs, not a one-size ERP

**Duration (approx):** 16.5s

- Base Accounting for every company
- Manufacturing · Weaving · Yarn Spinning · Textile Processing
- Healthcare · Telecom Franchise · Purchases & Store
- Localization: PRA · ZATCA · India GST · Peppol · UAE VAT

> Companies start with base accounting, then install what they need — manufacturing, weaving, yarn spinning, textile processing, healthcare, telecom, and country localization packs — without rewriting the chart of accounts.

## Slide 5: Use case: Textile Processing

**Duration (approx):** 21.5s

- Customer-owned grey lots — custody, not inventory value
- Mending → Kachi / Pakki Parchi → PPC stages
- Process billing 4150 · wastage 4160 · contractor labor 5220
- Grey settlement closes the customer stock loop

> Textile processing units track customer fabric as custody stock. Lots move through mending, kachi and pakki parchi, PPC stages, and fresh dispatch. Billing, wastage sales, contractor labor, and shrinkage post to dedicated accounts — then grey settlement closes the loop.

## Slide 6: Use case: Yarn Spinning with full GL

**Duration (approx):** 15.4s

- Bale receipt → multi-stage WIP → cone output → dispatch
- Stage costing credits labour and overhead
- Waste types mapped to expense accounts
- Yield calculator and lot-control reports

> Yarn spinning is not a memo module. Bale receipt, stage entries, cone output, and dispatch all post to the general ledger — with labour, overhead, waste, and COGS so mill managers see true lot economics.

## Slide 7: Healthcare, Telecom, Purchases & Store

**Duration (approx):** 16.6s

- Hospital: OPD, IPD, lab, procedures, pharmacy
- Telecom: tracker load, RSO, devices, postpaid
- Purchases: demand → quotation → comparative → PO
- Store: gate inward/outward, issues, three-way match

> Beyond textiles, Easy-Books covers hospital OPD and IPD workflows, telecom franchise tracker and load operations, and a full purchase-to-store chain with gate control and three-way match — all still posting into one ledger.

## Slide 8: IFRS depth uncommon in SME tools

**Duration (approx):** 15.7s

- IFRS 10 consolidation worksheets
- IFRS 16 leases · IFRS 15 SSP and contract assets
- Intercompany recon · dimensional analytics
- Month-end close checklist and auditor pack

> Advanced accounting is not an afterthought. Consolidation, leases, revenue allocation, intercompany reconciliation, and month-end close tools give finance teams worksheet depth usually reserved for much larger systems.

## Slide 9: Agentic AI Financial Assistant

**Duration (approx):** 16.0s

- Triage → Specialist → Reviewer → Drafting pipeline
- Fifty-plus read-only tools over live reports
- Anthropic, OpenAI, Gemini, or self-hosted Ollama
- Answers with figures — fact-checked against tool results

> The AI assistant is agentic, not a chatbot glued on. It routes questions to specialists, calls real report tools, reviews figures, then drafts a polished answer — with your choice of cloud or self-hosted models.

## Slide 10: Run it your way

**Duration (approx):** 14.9s

- One-click script installer — Windows and macOS/Linux
- Electron desktop app for offline-friendly offices
- Docker Compose for team LAN servers
- Cloud: frontend and API on Vercel, database on Neon

> Deploy how you operate. One-click installers and a desktop app for local ownership. Docker for the office network. Or cloud with Vercel and Neon Postgres — same product, same double-entry engine.

## Slide 11: Why teams switch to Easy-Books

**Duration (approx):** 13.4s

- Vertical ops + real IFRS in one SME product
- Installable modules — grow without re-platforming
- Open, modern stack you can audit and extend
- AI that reads your books, not generic web answers

> Teams switch because Easy-Books combines vertical operations and IFRS worksheets in a product SMEs can actually run — with modules that grow with them, and an AI layer grounded in their own ledger.

## Slide 12: Start in minutes

**Duration (approx):** 18.2s

- Demo: demo.simple@easy-books.app / demo1234
- Processing: demo.processing@easy-books.app
- Spinning: demo.spinning@easy-books.app
- Add-ons → install industry packs · Settings → Advanced for CoA guides

> Get started in minutes. Sign in with a demo company, explore financial and operations homes, install industry packs from Add-ons, and use Settings Advanced for processing CoA guidance. Easy-Books — books you can trust, operations you can run.

