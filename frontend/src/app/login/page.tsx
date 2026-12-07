"use client"

import { useEffect, useRef, useState, Suspense } from "react"
import { useRouter, useSearchParams } from "next/navigation"
import Link from "next/link"
import { setAuthToken, setMustChangePwd, setMustSetupTotp, isAuthenticated, reconcileAuthOnLoad, removeAuthToken } from "@/lib/auth"
import { apiBase, networkErrorMessage } from "@/lib/api"
import {
  StandaloneTrialLock,
  fetchAuthProviders,
  trialIsLocked,
  type DemoTrial,
} from "@/components/StandaloneTrialLock"
import AppLogo from "@/components/AppLogo"
import { CaptchaField, captchaVisibleForAuth, fetchCaptchaConfig } from "@/components/CaptchaField"

const DEMO_EMAIL = "demo.simple@easy-books.app"
const DEMO_PASSWORD = "demo1234"

type AuthProviders = {
  google?: boolean
  microsoft?: boolean
  demo_login?: boolean
  demo_trial?: DemoTrial | null
}

function LoginForm() {
  const search = useSearchParams()
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [otp, setOtp] = useState("")
  const [partialToken, setPartialToken] = useState("")
  const [needsTotp, setNeedsTotp] = useState(false)
  const [providers, setProviders] = useState<AuthProviders>({})
  const [providersReady, setProvidersReady] = useState(false)
  const [error, setError] = useState("")
  const [isLoading, setIsLoading] = useState(false)
  const [demoLoading, setDemoLoading] = useState(false)
  const [captchaToken, setCaptchaToken] = useState<string | null>(null)
  const [showCaptcha, setShowCaptcha] = useState(false)
  const [afterFailures, setAfterFailures] = useState(3)
  const localFailuresRef = useRef(0)
  const router = useRouter()

  useEffect(() => {
    reconcileAuthOnLoad()
    let cancelled = false
    Promise.all([fetchAuthProviders(), fetchCaptchaConfig()])
      .then(([p, captcha]) => {
        if (cancelled) return
        setProviders(p)
        if (typeof captcha?.after_failures === "number") {
          setAfterFailures(captcha.after_failures)
        }
        if (captchaVisibleForAuth(captcha)) {
          setShowCaptcha(true)
        }
        if (trialIsLocked(p.demo_trial)) {
          removeAuthToken()
          return
        }
        if (isAuthenticated()) {
          router.replace("/dashboard")
          return
        }
        if (search.get("demo") === "1") {
          setEmail(DEMO_EMAIL)
          setPassword(DEMO_PASSWORD)
        }
        const ssoToken = search.get("token")
        if (search.get("sso") === "1" && ssoToken) {
          setAuthToken(ssoToken)
          router.push("/dashboard")
        }
        const partial = search.get("partial")
        if (search.get("totp") === "1" && partial) {
          setPartialToken(partial)
          setNeedsTotp(true)
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setProvidersReady(true)
      })
    return () => {
      cancelled = true
    }
  }, [search, router])

  const finishLogin = (data: {
    access_token: string
    must_change_password?: boolean
    totp_setup_required?: boolean
  }) => {
    setAuthToken(data.access_token)
    setMustChangePwd(!!data.must_change_password)
    setMustSetupTotp(!!data.totp_setup_required)
    if (data.must_change_password) {
      router.push("/profile?changePassword=1")
    } else if (data.totp_setup_required) {
      router.push("/profile?setup2fa=1")
    } else {
      router.push("/dashboard")
    }
  }

  const doLogin = async (user: string, pass: string) => {
    const formData = new FormData()
    formData.append("username", user)
    formData.append("password", pass)
    if (captchaToken) {
      formData.append("captcha_token", captchaToken)
      formData.append("turnstile_token", captchaToken)
    }
    let response: Response
    try {
      response = await fetch(`${apiBase}/api/auth/login`, {
        method: "POST",
        body: formData,
      })
    } catch (err) {
      throw new Error(networkErrorMessage(err, "Login failed"))
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}))
      if (response.status === 403 && typeof body.detail === "string" && body.detail.includes("CAPTCHA")) {
        setShowCaptcha(true)
      }
      if (response.status === 401) {
        localFailuresRef.current += 1
        if (afterFailures > 0 && localFailuresRef.current >= afterFailures) {
          setShowCaptcha(true)
        }
        throw new Error("Invalid email or password")
      }
      throw new Error(typeof body.detail === "string" ? body.detail : "Invalid email or password")
    }
    localFailuresRef.current = 0
    const data = await response.json()
    if (data.requires_totp) {
      setPartialToken(data.partial_token)
      setNeedsTotp(true)
      return
    }
    finishLogin(data)
  }

  const verifyTotp = async (e: React.FormEvent) => {
    e.preventDefault()
    setIsLoading(true)
    setError("")
    try {
      const digits = otp.replace(/\D/g, "")
      let response: Response
      try {
        response = await fetch(`${apiBase}/api/auth/totp/verify`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ partial_token: partialToken, code: digits }),
        })
      } catch (err) {
        throw new Error(networkErrorMessage(err, "Could not verify authenticator code"))
      }
      if (!response.ok) {
        const body = await response.json().catch(() => ({}))
        throw new Error(
          typeof body.detail === "string" ? body.detail : "Invalid authenticator code",
        )
      }
      finishLogin(await response.json())
    } catch (err) {
      setError(err instanceof Error ? err.message : "OTP failed")
    } finally {
      setIsLoading(false)
    }
  }

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setIsLoading(true)
    setError("")
    try {
      await doLogin(email, password)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Login failed")
    } finally {
      setIsLoading(false)
    }
  }

  const tryDemo = async () => {
    setDemoLoading(true)
    setError("")
    try {
      await doLogin(DEMO_EMAIL, DEMO_PASSWORD)
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Demo unavailable — the server may still be starting up. Try again shortly.",
      )
      setDemoLoading(false)
    }
  }

  if (!providersReady) {
    return <div className="min-h-screen bg-[#f6f3ee]" />
  }
  if (trialIsLocked(providers.demo_trial)) {
    return <StandaloneTrialLock days={providers.demo_trial?.days ?? 15} />
  }

  return (
    <div className="min-h-screen bg-[#f6f3ee] font-sans flex items-center justify-center px-4 py-8">
      <div className="w-full max-w-sm">
        <div className="text-center mb-8">
          <AppLogo size={64} className="mb-3" />
          <h1 className="font-serif text-3xl text-[#1a1814]">Easy-Books</h1>
          <p className="text-sm text-[#1a1814]/70 mt-1">Sign in to continue</p>
        </div>

        {needsTotp ? (
          <form onSubmit={verifyTotp} className="space-y-4 bg-white/60 border border-[#1a1814]/10 rounded-2xl p-6">
            <p className="text-sm text-[#1a1814]/80">Enter the 6-digit code from your authenticator app.</p>
            <input
              className="w-full border border-[#1a1814]/15 rounded-lg px-3 py-2 tracking-widest text-center text-lg"
              value={otp}
              onChange={(e) => setOtp(e.target.value)}
              inputMode="numeric"
              maxLength={8}
              placeholder="000000"
              autoFocus
            />
            {error && <p className="text-sm text-red-700">{error}</p>}
            <button
              type="submit"
              disabled={isLoading || otp.replace(/\D/g, "").length < 6}
              className="w-full bg-[#b8943f] text-black font-medium rounded-lg py-2.5 disabled:opacity-50"
            >
              {isLoading ? "Verifying…" : "Verify"}
            </button>
          </form>
        ) : (
          <form onSubmit={handleLogin} className="space-y-4 bg-white/60 border border-[#1a1814]/10 rounded-2xl p-6">
            <div>
              <label className="block text-xs font-medium text-[#1a1814]/70 mb-1">Email</label>
              <input
                type="email"
                className="w-full border border-[#1a1814]/15 rounded-lg px-3 py-2"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <div>
              <label className="block text-xs font-medium text-[#1a1814]/70 mb-1">Password</label>
              <input
                type="password"
                className="w-full border border-[#1a1814]/15 rounded-lg px-3 py-2"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            <CaptchaField visible={showCaptcha} onToken={setCaptchaToken} />
            {error && <p className="text-sm text-red-700">{error}</p>}
            <button
              type="submit"
              disabled={isLoading}
              className="w-full bg-[#b8943f] text-black font-medium rounded-lg py-2.5 disabled:opacity-50"
            >
              {isLoading ? "Signing in…" : "Sign in"}
            </button>
            {providers.demo_login !== false && (
              <button
                type="button"
                onClick={tryDemo}
                disabled={demoLoading}
                className="w-full border border-[#1a1814]/20 rounded-lg py-2 text-sm"
              >
                {demoLoading ? "Opening demo…" : "Try demo"}
              </button>
            )}
            {providers.demo_trial?.applies && !trialIsLocked(providers.demo_trial) && !providers.demo_trial.licensed && providers.demo_trial.days_remaining != null && (
              <p className="text-center text-xs text-[#1a1814]/55">
                This installation&apos;s trial ends in{" "}
                {providers.demo_trial.days_remaining}{" "}
                {providers.demo_trial.days_remaining === 1 ? "day" : "days"}.
              </p>
            )}
            {(providers.google || providers.microsoft) && (
              <div className="pt-2 space-y-2 border-t border-[#1a1814]/10">
                {providers.google && (
                  <a
                    href={`${apiBase}/api/auth/oauth/google`}
                    className="block w-full text-center border border-[#1a1814]/20 rounded-lg py-2 text-sm"
                  >
                    Continue with Google
                  </a>
                )}
                {providers.microsoft && (
                  <a
                    href={`${apiBase}/api/auth/oauth/microsoft`}
                    className="block w-full text-center border border-[#1a1814]/20 rounded-lg py-2 text-sm"
                  >
                    Continue with Microsoft
                  </a>
                )}
              </div>
            )}
            <p className="text-center text-xs text-[#1a1814]/50">
              <Link href="/forgot-password" className="underline">Forgot password?</Link>
              {" · "}
              No account? <Link href="/signup" className="underline">Sign up</Link>
            </p>
          </form>
        )}
      </div>
    </div>
  )
}

export default function LoginPage() {
  return (
    <Suspense fallback={<div className="min-h-screen bg-[#f6f3ee]" />}>
      <LoginForm />
    </Suspense>
  )
}
