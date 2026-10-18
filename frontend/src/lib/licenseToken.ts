import type { LicensePlanId } from "@/components/LicensePlanPicker"

export type LicensePeek =
  | { kind: "empty" }
  | { kind: "malformed" }
  | { kind: "no_plan" }
  | { kind: "planned"; plan: LicensePlanId }

function planId(raw: unknown): LicensePlanId | null {
  const key = String(raw ?? "").trim().toLowerCase()
  if (key === "basic" || key === "starter") return "starter"
  if (key === "pro" || key === "enterprise") return key
  return null
}

/** Read the unsigned payload so the form can show the category before activate. */
export function peekLicense(token: string): LicensePeek {
  const text = token.trim().replace(/[\s\r\n]+/g, "")
  if (!text) return { kind: "empty" }
  const parts = text.split(".")
  if (parts.length !== 3 || parts[0] !== "EB1" || !parts[1]) return { kind: "malformed" }
  try {
    const pad = "=".repeat((4 - (parts[1].length % 4)) % 4)
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/") + pad
    const json = atob(b64)
    const payload = JSON.parse(json) as { plan?: unknown }
    const plan = planId(payload.plan)
    return plan ? { kind: "planned", plan } : { kind: "no_plan" }
  } catch {
    return { kind: "malformed" }
  }
}

export function licenseCategoryHint(peek: LicensePeek): string {
  if (peek.kind === "planned") {
    const label = peek.plan === "starter" ? "Basic" : peek.plan === "pro" ? "Pro" : "Enterprise"
    return `This token is for ${label}. That category is selected.`
  }
  if (peek.kind === "no_plan") {
    return "This token does not name a category. Choose Basic, Pro, or Enterprise — that choice is the plan this PC will run — then Activate."
  }
  if (peek.kind === "malformed") {
    return "Paste the full EB1 token. It should look like EB1.….…."
  }
  return "Select Basic, Pro, or Enterprise. If the token names a category, select that one. If it does not, the category you choose is the plan this PC runs."
}

export function licenseActivateBlock(token: string, plan: string): string | null {
  if (!token.trim()) return "Paste the EB1 license token."
  if (!plan) return "Select Basic, Pro, or Enterprise before activating."
  return null
}
