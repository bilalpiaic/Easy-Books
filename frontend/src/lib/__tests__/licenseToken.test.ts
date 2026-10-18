import { describe, expect, it } from "vitest"
import { licenseActivateBlock, licenseCategoryHint, peekLicense } from "../licenseToken"

const STAFF_PLANLESS =
  "EB1.eyJlbWFpbCI6Im1iaWxhbDcxQGdtYWlsLmNvbSIsImluc3RhbGxfaWQiOiIyNTgwNTA1MC0yNjk1LTRiMmEtOWUyMi1jYmM2ZWZiODc2OTQiLCJpc3N1ZWRfYXQiOiIyMDI2LTEwLTE4VDE4OjQ1OjQ5WiIsInYiOjF9.Zov7-oT08ql-0XKgeCKCoP-MsYNQkxBPPbZAcE75mfN8Ws0KaN62BApsHgKuUOThnOTe-fnvhyjgSD5JiLR9CA"

function tokenWithPlan(plan: string): string {
  const payload = Buffer.from(JSON.stringify({ v: 1, plan, email: "a@b.co" })).toString("base64url")
  return `EB1.${payload}.sig`
}

describe("peekLicense", () => {
  it("reads a staff token that has no plan", () => {
    expect(peekLicense(STAFF_PLANLESS)).toEqual({ kind: "no_plan" })
    expect(licenseCategoryHint({ kind: "no_plan" })).toMatch(/does not name a category/)
  })

  it("maps basic and named plans", () => {
    expect(peekLicense(tokenWithPlan("basic"))).toEqual({ kind: "planned", plan: "starter" })
    expect(peekLicense(tokenWithPlan("pro"))).toEqual({ kind: "planned", plan: "pro" })
    expect(peekLicense(tokenWithPlan("enterprise"))).toEqual({ kind: "planned", plan: "enterprise" })
  })

  it("ignores whitespace inside a pasted token", () => {
    const wrapped = STAFF_PLANLESS.replace("EB1.", "EB1.\n")
    expect(peekLicense(wrapped).kind).toBe("no_plan")
  })

  it("blocks activate until a category is chosen", () => {
    expect(licenseActivateBlock(STAFF_PLANLESS, "")).toMatch(/Select Basic/)
    expect(licenseActivateBlock(STAFF_PLANLESS, "enterprise")).toBeNull()
    expect(licenseActivateBlock("  ", "pro")).toMatch(/Paste/)
  })
})
