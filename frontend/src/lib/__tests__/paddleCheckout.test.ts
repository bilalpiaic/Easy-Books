import { describe, expect, it } from "vitest"
import { paddleInitStep } from "../paddleCheckout"

describe("paddleInitStep", () => {
  const first = { token: "test_tok", environment: "sandbox" as const }

  it("initializes once, then only opens checkout", () => {
    expect(paddleInitStep(null, first)).toEqual({ action: "init", ...first })
    expect(paddleInitStep(first, first)).toEqual({ action: "open" })
  })

  it("refuses a second seller token without a reload", () => {
    expect(paddleInitStep(first, { token: "live_tok", environment: "production" })).toEqual({
      action: "mismatch",
    })
  })
})
