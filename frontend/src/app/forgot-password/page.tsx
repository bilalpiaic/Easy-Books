"use client"

import { useEffect, useState } from "react"
import Link from "next/link"
import { ApiError, apiFetch, networkErrorMessage } from "@/lib/api"
import {
  StandaloneTrialLock,
  fetchAuthProviders,
  trialIsLocked,
} from "@/components/StandaloneTrialLock"
import AppLogo from "@/components/AppLogo"
import { CaptchaField, captchaVisibleForAuth, fetchCaptchaConfig } from "@/components/CaptchaField"

export default function ForgotPasswordPage() {
  const [locked, setLocked] = useState(false)
  const [trialDays, setTrialDays] = useState(15)
  const [ready, setReady] = useState(false)
  const [email, setEmail] = useState("")
  const [sent, setSent] = useState(false)
  const [error, setError] = useState("")
  const [isLoading, setIsLoading] = useState(false)
  const [captchaToken, setCaptchaToken] = useState<string | null>(null)
  const [showCaptcha, setShowCaptcha] = useState(false)

  useEffect(() => {
    Promise.all([fetchAuthProviders(), fetchCaptchaConfig()])
      .then(([p, captcha]) => {
        setLocked(trialIsLocked(p.demo_trial))
        setTrialDays(p.demo_trial?.days ?? 15)
        if (captchaVisibleForAuth(captcha)) {
          setShowCaptcha(true)
        }
      })
      .catch(() => {})
      .finally(() => setReady(true))
  }, [])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError("")
    setIsLoading(true)
    try {
      await apiFetch("/api/auth/forgot-password", {
        method: "POST",
        body: JSON.stringify({
          email,
          captcha_token: captchaToken || undefined,
          turnstile_token: captchaToken || undefined,
        }),
      })
      setSent(true)
    } catch (err) {
      if (err instanceof ApiError && err.status === 403) {
        const detail =
          (typeof err.detail === "string" && err.detail) ||
          (typeof err.message === "string" ? err.message : "")
        if (detail.includes("CAPTCHA")) {
          setShowCaptcha(true)
          setError(detail)
          return
        }
      }
      if (err instanceof ApiError && err.status === 429) {
        setError("Too many reset requests. Wait a few minutes and try again.")
      } else {
        setError(networkErrorMessage(err, "Could not submit that request. Try again shortly."))
      }
    } finally {
      setIsLoading(false)
    }
  }

  if (!ready) {
    return <div className="min-h-screen bg-[#f6f3ee]" />
  }
  if (locked) {
    return <StandaloneTrialLock days={trialDays} />
  }

  return (
    <div className="min-h-screen bg-[#f6f3ee] font-sans flex items-center justify-center px-4 py-8">
      <div className="w-full max-w-sm">
        <div className="text-center mb-8">
          <AppLogo size={64} className="mb-3" />
          <h1 className="font-serif text-3xl text-[#1a1814]">Easy-Books</h1>
          <p className="text-sm text-[#1a1814]/70 mt-1">Reset your password</p>
        </div>
        <form onSubmit={submit} className="space-y-4 bg-white/60 border border-[#1a1814]/10 rounded-2xl p-6">
          {sent ? (
            <p className="text-sm text-[#1a1814]/80">
              If that account exists, we sent a reset link. Check your inbox (and spam), then
              return to <Link href="/login" className="underline">sign in</Link>.
            </p>
          ) : (
            <>
              <div>
                <label className="block text-xs font-medium text-[#1a1814]/70 mb-1">Email</label>
                <input
                  type="email"
                  className="w-full border border-[#1a1814]/15 rounded-lg px-3 py-2"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  required
                  autoFocus
                />
              </div>
              <CaptchaField visible={showCaptcha} onToken={setCaptchaToken} />
              {error && <p className="text-sm text-red-700">{error}</p>}
              <button
                type="submit"
                disabled={isLoading}
                className="w-full bg-[#b8943f] text-black font-medium rounded-lg py-2.5 disabled:opacity-50"
              >
                {isLoading ? "Sending…" : "Send reset link"}
              </button>
            </>
          )}
          <p className="text-center text-xs text-[#1a1814]/50">
            <Link href="/login" className="underline">Back to sign in</Link>
          </p>
        </form>
      </div>
    </div>
  )
}
