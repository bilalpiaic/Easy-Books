"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { Plus, Receipt, Download } from "lucide-react"
import { downloadCSV, fmtDate } from "@/lib/utils"
import { apiFetch } from "@/lib/api"
import { useFmt, useSettings } from "@/context/SettingsContext"
import CurrencyRatePicker from "@/components/fx/CurrencyRatePicker"
import { isForeignCurrency, toBase } from "@/lib/fx"
import DocLink from "@/components/DocLink"
import PrintHeader from "@/components/PrintHeader"
import { useTranslation } from "react-i18next"
import StatusBadge from "@/components/StatusBadge"
import PrintButton from "@/components/PrintButton"
import WeighbridgeAttach, { type WbTicketSnap } from "@/components/weighbridge/WeighbridgeAttach"

interface CreditNote {
  id: number
  number: string
  customer_name: string | null
  issue_date: string
  total: number
  status: string
  invoice_id: number | null
  currency?: string
  exchange_rate?: number
}

interface Customer { id: number; name: string }
interface Invoice {
  id: number
  number: string
  total: number
  currency?: string
  exchange_rate?: number
  customer_id?: number | null
}
interface Product { id: number; name: string; product_type: string }

interface CNForm {
  invoice_id: string
  customer_id: string
  customer_name: string
  issue_date: string
  description: string
  gst_amount: string
  currency: string
  exchange_rate: string
  lines: Array<{ product_id: string; description: string; qty: string; rate: string }>
}

function makeEmptyForm(baseCurrency: string): CNForm {
  return {
    invoice_id: '',
    customer_id: '',
    customer_name: '',
    issue_date: new Date().toISOString().split('T')[0],
    description: '',
    gst_amount: '0',
    currency: baseCurrency,
    exchange_rate: '1',
    lines: [{ product_id: '', description: '', qty: '1', rate: '0' }],
  }
}

export default function CreditNotesPage() {
  const { t } = useTranslation()

  const fmt = useFmt()
  const { settings } = useSettings()
  const [items, setItems] = useState<CreditNote[]>([])
  const [total, setTotal] = useState(0)
  const [isLoading, setIsLoading] = useState(true)
  const [modalOpen, setModalOpen] = useState(false)
  const [form, setForm] = useState<CNForm>(() => makeEmptyForm('PKR'))
  const [customers, setCustomers] = useState<Customer[]>([])
  const [invoices, setInvoices] = useState<Invoice[]>([])
  const [products, setProducts] = useState<Product[]>([])
  const [saving, setSaving] = useState(false)
  const [formError, setFormError] = useState('')
  const [wbTicketId, setWbTicketId] = useState<number | null>(null)

  function load() {
    setIsLoading(true)
    apiFetch<{ total: number; items: CreditNote[] }>('/api/credit-notes?limit=50')
      .then(d => { setItems(d.items); setTotal(d.total); setIsLoading(false) })
      .catch(() => setIsLoading(false))
  }

  useEffect(() => { load() }, [])

  async function openModal() {
    setForm(makeEmptyForm(settings.currency || 'PKR'))
    setWbTicketId(null)
    setFormError('')
    const [custData, invData, prodData] = await Promise.all([
      apiFetch<{ items: Customer[] }>('/api/customers?limit=200'),
      apiFetch<{ items: Invoice[] }>('/api/invoices?limit=200&status=posted,partial,sent'),
      apiFetch<{ items: Product[] }>('/api/products?limit=200'),
    ])
    setCustomers(custData.items ?? [])
    setInvoices(invData.items ?? [])
    setProducts(prodData.items ?? [])
    setModalOpen(true)
  }

  function addLine() {
    setForm(f => ({ ...f, lines: [...f.lines, { product_id: '', description: '', qty: '1', rate: '0' }] }))
  }

  function removeLine(i: number) {
    setForm(f => ({ ...f, lines: f.lines.filter((_, idx) => idx !== i) }))
  }

  function updateLine(i: number, field: string, value: string) {
    setForm(f => ({
      ...f,
      lines: f.lines.map((l, idx) => idx === i ? { ...l, [field]: value } : l),
    }))
  }

  const subtotal = form.lines.reduce((s, l) => s + (parseFloat(l.qty) || 0) * (parseFloat(l.rate) || 0), 0)

  async function handleSave() {
    setFormError('')
    if (form.lines.some(l => !l.description.trim())) {
      setFormError('All lines must have a description')
      return
    }
    if (!form.issue_date) { setFormError('Issue date is required'); return }
    setSaving(true)
    try {
      await apiFetch('/api/credit-notes', {
        method: 'POST',
        body: JSON.stringify({
          invoice_id: form.invoice_id ? parseInt(form.invoice_id) : null,
          customer_id: form.customer_id ? parseInt(form.customer_id) : null,
          customer_name: form.customer_name || null,
          issue_date: form.issue_date,
          description: form.description || null,
          gst_amount: parseFloat(form.gst_amount) || 0,
          currency: form.currency || settings.currency,
          exchange_rate: parseFloat(form.exchange_rate) || 1,
          lines: form.lines.map(l => ({
            product_id: l.product_id ? parseInt(l.product_id) : null,
            description: l.description,
            qty: parseFloat(l.qty) || 1,
            rate: parseFloat(l.rate) || 0,
          })),
          wb_ticket_id: wbTicketId,
        }),
      })
      setModalOpen(false)
      load()
    } catch (err) {
      setFormError((err as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="space-y-6">
      <PrintHeader title="Credit Notes" />
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-xl sm:text-3xl font-bold text-[var(--text-primary)]">Credit Notes</h1>
          <p className="text-[var(--text-primary)]/60 text-sm mt-1">{total} total</p>
        </div>
        <div className="flex items-center gap-2 print:hidden">
          <PrintButton buttonClassName="flex items-center gap-2 px-4 py-2 border border-[var(--border)] rounded-xl text-sm font-bold hover:bg-[var(--bg-page)] transition-colors" />
          <button
            onClick={() => downloadCSV('credit-notes.csv', items.map(n => ({ Number: n.number, Customer: n.customer_name ?? '', Date: n.issue_date, Total: n.total, Status: n.status })))}
            disabled={items.length === 0}
            className="flex items-center gap-2 px-4 py-2 border border-[var(--border)] rounded-xl text-sm font-bold hover:bg-[var(--bg-page)] transition-colors disabled:opacity-40"
          >
            <Download size={16} /> CSV
          </button>
          <button onClick={openModal}
            className="flex items-center gap-2 px-4 py-2 bg-[var(--text-primary)] text-white rounded-xl text-sm font-bold hover:bg-[var(--primary)] hover:text-black transition-all print:hidden">
            <Plus size={16} /> New Credit Note
          </button>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-[var(--text-primary)]/5 overflow-hidden">
        <div className="hidden md:block overflow-x-auto">
        <table className="w-full text-sm">
          <thead className="bg-[var(--bg-page)]">
            <tr>
              {['Number', 'Customer', 'Date', 'Total', 'Status'].map(h => (
                <th key={h} className="ui-th text-left text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/50">{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {isLoading ? (
              <tr><td colSpan={5} className="ui-td text-center text-[var(--text-primary)]/40 italic">{t('common.loading', 'Loading...')}</td></tr>
            ) : items.length === 0 ? (
              <tr>
                <td colSpan={5} className="ui-td text-center">
                  <Receipt className="w-8 h-8 mx-auto text-[var(--text-primary)]/20 mb-3" />
                  <p className="text-[var(--text-primary)]/50 text-sm">No credit notes yet</p>
                  <button onClick={openModal} className="mt-3 text-[var(--primary)] text-sm underline">Issue your first credit note</button>
                </td>
              </tr>
            ) : items.map(cn => (
              <tr key={cn.id} className="border-t border-[var(--text-primary)]/5 hover:bg-[var(--bg-page)]/50">
                <td className="ui-td font-mono font-bold"><DocLink type="credit_note" id={cn.id} label={cn.number} className="text-[var(--primary)]" /></td>
                <td className="ui-td text-[var(--text-primary)]/70">{cn.customer_name ?? '—'}</td>
                <td className="ui-td text-[var(--text-primary)]/70">{fmtDate(cn.issue_date)}</td>
                <td className="ui-td font-mono">{fmt(cn.total)}</td>
                <td className="ui-td">
                  <StatusBadge status={cn.status} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>

        {/* Mobile card list */}
        <div className="md:hidden divide-y divide-[var(--border)]">
          {isLoading ? (
            <div className="px-4 py-8 text-center text-sm text-[var(--text-muted)]">Loading…</div>
          ) : items.length === 0 ? (
            <div className="px-4 py-12 text-center text-sm text-[var(--text-muted)]">No credit notes yet</div>
          ) : items.map(cn => (
            <Link
              key={cn.id}
              href={`/credit-notes/${cn.id}`}
              className="flex items-start justify-between px-4 py-3 hover:bg-[var(--bg-row-hover)] transition-colors"
            >
              <div className="flex-1 min-w-0">
                <p className="text-sm font-semibold text-[var(--text-primary)] truncate">{cn.customer_name ?? "—"}</p>
                <p className="text-xs text-[var(--text-muted)] mt-0.5">{cn.number} · {fmtDate(cn.issue_date)}</p>
              </div>
              <div className="flex flex-col items-end gap-1 ml-3 shrink-0">
                <span className="text-sm font-bold font-mono text-[var(--text-primary)]">{fmt(cn.total)}</span>
                <StatusBadge status={cn.status} />
              </div>
            </Link>
          ))}
        </div>
      </div>

      {modalOpen && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 backdrop-blur-sm p-4">
          <div className="bg-white rounded-2xl w-full max-w-xl max-h-[90vh] overflow-y-auto shadow-2xl">
            <div className="p-6 border-b border-[var(--border)] flex justify-between items-center">
              <h2 className="text-xl font-bold text-[var(--text-primary)]">New Credit Note</h2>
              <button onClick={() => setModalOpen(false)} className="text-[var(--text-primary)]/40 hover:text-[var(--text-primary)] text-xl">✕</button>
            </div>
            <div className="p-6 space-y-4">
              <WeighbridgeAttach
                compact
                direction="inbound"
                value={wbTicketId}
                onChange={(t: WbTicketSnap | null) => {
                  setWbTicketId(t?.id ?? null)
                  if (!t) return
                  setForm(f => {
                    const next = { ...f, issue_date: t.ticket_date || f.issue_date }
                    if (t.party_type === 'customer' && t.party_id) {
                      const c = customers.find(x => x.id === t.party_id)
                      if (c) {
                        next.customer_id = String(c.id)
                        next.customer_name = c.name
                      }
                    }
                    const extra = [t.number, t.vehicle_no, t.net_kg ? `net ${Number(t.net_kg).toFixed(2)} kg` : '']
                      .filter(Boolean).join(' · ')
                    if (extra && !f.description) next.description = extra
                    return next
                  })
                }}
              />
              <div>
                <label className="block text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75 mb-1">{t('col.customer', 'Customer')}</label>
                <select value={form.customer_id}
                  onChange={e => {
                    const id = e.target.value
                    const name = customers.find(c => String(c.id) === id)?.name ?? ''
                    setForm(f => ({ ...f, customer_id: id, customer_name: name }))
                  }}
                  className="w-full px-3 py-2 bg-[var(--bg-page)] rounded-xl outline-none focus:ring-2 focus:ring-[var(--primary)] text-sm">
                  <option value="">Select customer</option>
                  {customers.map(c => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75 mb-1">Original Invoice (optional)</label>
                  <select
                    value={form.invoice_id}
                    onChange={e => {
                      const id = e.target.value
                      const inv = invoices.find(i => String(i.id) === id)
                      setForm(f => ({
                        ...f,
                        invoice_id: id,
                        currency: inv?.currency || f.currency || settings.currency,
                        exchange_rate: inv ? String(inv.exchange_rate ?? 1) : f.exchange_rate,
                      }))
                    }}
                    className="w-full px-3 py-2 bg-[var(--bg-page)] rounded-xl outline-none focus:ring-2 focus:ring-[var(--primary)] text-sm">
                    <option value="">No linked invoice</option>
                    {invoices.map(inv => (
                      <option key={inv.id} value={inv.id}>
                        {inv.number} — {fmt(inv.total)}{inv.currency ? ` ${inv.currency}` : ''}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="block text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75 mb-1">Issue Date</label>
                  <input type="date" value={form.issue_date} onChange={e => setForm(f => ({ ...f, issue_date: e.target.value }))}
                    className="w-full px-3 py-2 bg-[var(--bg-page)] rounded-xl outline-none focus:ring-2 focus:ring-[var(--primary)] text-sm" />
                </div>
              </div>
              <CurrencyRatePicker
                currency={form.currency}
                exchangeRate={form.exchange_rate}
                baseCurrency={settings.currency}
                onDate={form.issue_date}
                onCurrencyChange={cur => setForm(f => ({
                  ...f,
                  currency: cur,
                  exchange_rate: cur === settings.currency ? '1' : f.exchange_rate,
                }))}
                onRateChange={rate => setForm(f => ({ ...f, exchange_rate: rate }))}
              />
              <div>
                <label className="block text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75 mb-1">Reason</label>
                <input value={form.description} onChange={e => setForm(f => ({ ...f, description: e.target.value }))}
                  placeholder="e.g. Return — defective goods"
                  className="w-full px-3 py-2 bg-[var(--bg-page)] rounded-xl outline-none focus:ring-2 focus:ring-[var(--primary)] text-sm" />
              </div>
              <div>
                <label className="block text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75 mb-2">Lines</label>
                <p className="text-[10px] text-[var(--text-muted)] mb-2">Pick a stock product to also restock inventory + reverse COGS (sales return).</p>
                <div className="space-y-2">
                  {form.lines.map((l, i) => (
                    <div key={i} className="grid grid-cols-12 gap-2 items-center">
                      <select value={l.product_id}
                        onChange={e => {
                          const pid = e.target.value
                          const p = products.find(x => String(x.id) === pid)
                          updateLine(i, 'product_id', pid)
                          if (p && !form.lines[i].description) updateLine(i, 'description', p.name)
                        }}
                        className="col-span-3 px-2 py-1.5 bg-[var(--bg-page)] rounded-lg text-xs outline-none focus:ring-1 focus:ring-[var(--primary)]">
                        <option value="">(no product)</option>
                        {products.map(p => <option key={p.id} value={p.id}>{p.name}{p.product_type === 'stock' ? ' ⬡' : ''}</option>)}
                      </select>
                      <input value={l.description} onChange={e => updateLine(i, 'description', e.target.value)}
                        placeholder="Description"
                        className="col-span-4 px-2 py-1.5 bg-[var(--bg-page)] rounded-lg text-sm outline-none focus:ring-1 focus:ring-[var(--primary)]" />
                      <input type="number" value={l.qty} onChange={e => updateLine(i, 'qty', e.target.value)}
                        placeholder="Qty" min="0"
                        className="col-span-2 px-2 py-1.5 bg-[var(--bg-page)] rounded-lg text-sm text-right outline-none focus:ring-1 focus:ring-[var(--primary)]" />
                      <input type="number" value={l.rate} onChange={e => updateLine(i, 'rate', e.target.value)}
                        placeholder="Rate" min="0"
                        className="col-span-2 px-2 py-1.5 bg-[var(--bg-page)] rounded-lg text-sm text-right outline-none focus:ring-1 focus:ring-[var(--primary)]" />
                      <button onClick={() => removeLine(i)} disabled={form.lines.length === 1}
                        className="col-span-1 text-red-400 hover:text-red-600 disabled:opacity-20 text-lg leading-none">×</button>
                    </div>
                  ))}
                </div>
                <button onClick={addLine} className="mt-2 text-xs text-[var(--primary)] underline">+ Add line</button>
              </div>
              <div className="flex items-center gap-2">
                <label className="text-xs font-bold uppercase tracking-widest text-[var(--text-primary)]/75">GST to reverse</label>
                <input type="number" min="0" value={form.gst_amount}
                  onChange={e => setForm(f => ({ ...f, gst_amount: e.target.value }))}
                  className="w-32 px-2 py-1.5 bg-[var(--bg-page)] rounded-lg text-sm text-right outline-none focus:ring-1 focus:ring-[var(--primary)]" />
                <span className="text-[10px] text-[var(--text-muted)]">optional — reverses output GST on a sales return</span>
              </div>
              <div className="flex justify-between font-bold text-sm border-t border-[var(--border)] pt-3">
                <span>Total Credit ({form.currency})</span>
                <span className="font-mono text-red-600">({fmt(subtotal + (parseFloat(form.gst_amount) || 0))})</span>
              </div>
              {isForeignCurrency(form.currency, settings.currency) && (
                <div className="flex justify-between text-xs text-[var(--text-muted)]">
                  <span>≈ {settings.currency} equivalent</span>
                  <span className="font-mono">
                    {fmt(toBase(subtotal + (parseFloat(form.gst_amount) || 0), { exchange_rate: form.exchange_rate }))}
                  </span>
                </div>
              )}
              <p className="text-xs text-[var(--text-muted)] italic">
                GL: Dr Sales Revenue (+ Dr GST Payable) / Cr Accounts Receivable. Stock lines also Dr Inventory / Cr COGS and restock.
              </p>
              {formError && <p className="text-sm text-red-600 bg-red-50 rounded-lg px-3 py-2">{formError}</p>}
              <button onClick={handleSave} disabled={saving}
                className="w-full py-3 bg-[var(--text-primary)] text-white rounded-xl font-bold hover:bg-[var(--primary)] hover:text-black transition-all disabled:opacity-50">
                {saving ? 'Issuing…' : 'Issue Credit Note'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
