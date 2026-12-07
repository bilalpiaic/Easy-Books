"use client"

import { useEffect, useState } from "react"
import { useRouter } from "next/navigation"
import Link from "next/link"
import { setAuthToken } from "@/lib/auth"
import { apiBase } from "@/lib/api"
import { FieldHint } from "@/components/guidance/FieldHint"
import {
  StandaloneTrialLock,
  fetchAuthProviders,
  trialIsLocked,
} from "@/components/StandaloneTrialLock"
import AppLogo from "@/components/AppLogo"
import { CaptchaField, fetchCaptchaConfig } from "@/components/CaptchaField"

export default function SignupPage() {
  const [trialDays, setTrialDays] = useState<number | null>(null)
  const [locked, setLocked] = useState(false)
  const [ready, setReady] = useState(false)
  const [fullName, setFullName] = useState("")
  const [companyName, setCompanyName] = useState("")
  const [email, setEmail] = useState("")
  const [password, setPassword] = useState("")
  const [confirmPassword, setConfirmPassword] = useState("")
  const [error, setError] = useState("")
  const [isLoading, setIsLoading] = useState(false)
  const [captchaToken, setCaptchaToken] = useState<string | null>(null)
  const [showCaptcha, setShowCaptcha] = useState(false)
  const router = useRouter()

  useEffect(() => {
    Promise.all([fetchAuthProviders(), fetchCaptchaConfig()])
      .then(([p, captcha]) => {
        setLocked(trialIsLocked(p.demo_trial))
        setTrialDays(p.demo_trial?.days ?? 15)
        setShowCaptcha(!!(captcha?.provider && captcha?.site_key && captcha.required_on_signup))
      })
      .catch(() => {})
      .finally(() => setReady(true))
  }, [])

  const handleSignup = async (e: React.FormEvent) => {
    e.preventDefault()
    setError("")

    if (password.length < 8) {
      setError("Password must be at least 8 characters")
      return
    }
    if (password !== confirmPassword) {
      setError("Passwords do not match")
      return
    }

    setIsLoading(true)
    try {
      const signupRes = await fetch(`${apiBase}/api/auth/signup`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email,
          password,
          full_name: fullName,
          company_name: companyName,
          // Always base — industry features come from System → Add-ons after login.
          business_model: "simple",
          captcha_token: captchaToken || undefined,
          turnstile_token: captchaToken || undefined,
        }),
      })

      if (!signupRes.ok) {
        const data = await signupRes.json().catch(() => ({}))
        throw new Error(data.detail ?? "Signup failed")
      }

      const formData = new FormData()
      formData.append("username", email)
      formData.append("password", password)

      const loginRes = await fetch(`${apiBase}/api/auth/login`, {
        method: "POST",
        body: formData,
      })

      if (!loginRes.ok) {
        throw new Error("Account created — please log in")
      }

      const data = await loginRes.json()
      setAuthToken(data.access_token)
      router.push("/apps?welcome=1")
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Signup failed")
    } finally {
      setIsLoading(false)
    }
  }

  if (!ready) {
    return <div className="min-h-screen bg-[#f6f3ee]" />
  }
  if (locked) {
    return <StandaloneTrialLock days={trialDays ?? 15} />
  }

  return (
    <div className="min-h-screen bg-[#f6f3ee] flex items-center justify-center p-4 sm:p-6 font-sans">
      <div className="max-w-md w-full">
        <div className="text-center mb-8">
          <AppLogo size={72} className="mb-4" />
          <h1 className="text-3xl sm:text-4xl font-serif text-[#1a1814] mb-1">Easy-Books</h1>
          <p className="text-sm text-[#1a1814]/60">Start with core accounting — add industry features later</p>
        </div>

        <div className="bg-white p-6 sm:p-7 rounded-3xl shadow-xl shadow-black/5 border border-[#1a1814]/5">
          <h2 className="text-xl font-serif text-[#1a1814] mb-1">Create your account</h2>
          <p className="text-xs text-[#1a1814]/55 mb-4">
            You get Base Accounting first. Install Inventory, Manufacturing, Healthcare, PRA, and more from{" "}
            <strong>System → Add-ons</strong> after you sign in.
          </p>

          <form onSubmit={handleSignup} className="space-y-4">
            <div>
              <label className="block text-xs font-bold uppercase tracking-widest text-[#1a1814]/40 mb-1">
                Full Name
              </label>
              <input
                type="text"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full px-4 py-3 bg-white border border-[#1a1814]/10 rounded-xl focus:ring-2 focus:ring-[#b8943f] focus:border-transparent outline-none text-[#1a1814]"
                placeholder="Jane Smith"
                required
              />
            </div>

            <div>
              <label className="block text-xs font-bold uppercase tracking-widest text-[#1a1814]/40 mb-1">
                Company Name
              </label>
              <input
                type="text"
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
                className="w-full px-4 py-3 bg-white border border-[#1a1814]/10 rounded-xl focus:ring-2 focus:ring-[#b8943f] focus:border-transparent outline-none text-[#1a1814]"
                placeholder="Acme Inc."
                required
              />
              <FieldHint>
                Becomes your company&apos;s display name. You can change it later in Settings.
              </FieldHint>
            </div>

            <div>
              <label className="block text-xs font-bold uppercase tracking-widest text-[#1a1814]/40 mb-1">
                Email Address
              </label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-4 py-3 bg-white border border-[#1a1814]/10 rounded-xl focus:ring-2 focus:ring-[#b8943f] focus:border-transparent outline-none text-[#1a1814]"
                placeholder="you@company.com"
                required
              />
              <FieldHint>
                Used for login. Becomes the first <em>owner</em> of your books — you can invite more users later.
              </FieldHint>
            </div>

            <div>
              <label className="block text-xs font-bold uppercase tracking-widest text-[#1a1814]/40 mb-1">
                Password
              </label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="w-full px-4 py-3 bg-white border border-[#1a1814]/10 rounded-xl focus:ring-2 focus:ring-[#b8943f] focus:border-transparent outline-none text-[#1a1814]"
                placeholder="••••••••"
                minLength={8}
                required
              />
              <FieldHint>Minimum 8 characters.</FieldHint>
            </div>

            <div>
              <label className="block text-xs font-bold uppercase tracking-widest text-[#1a1814]/40 mb-1">
                Confirm Password
              </label>
              <input
                type="password"
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className="w-full px-4 py-3 bg-white border border-[#1a1814]/10 rounded-xl focus:ring-2 focus:ring-[#b8943f] focus:border-transparent outline-none text-[#1a1814]"
                placeholder="••••••••"
                minLength={8}
                required
              />
            </div>

            <CaptchaField visible={showCaptcha} onToken={setCaptchaToken} />

            {error && (
              <p className="text-red-600 text-sm bg-red-50 border border-red-200 rounded-lg px-3 py-2">{error}</p>
            )}

            <button
              type="submit"
              disabled={isLoading}
              className="w-full bg-[#1a1814] text-white font-bold py-4 rounded-xl hover:bg-[#b8943f] hover:text-[#1a1814] transition-colors mt-2 disabled:opacity-50"
            >
              {isLoading ? "Creating account..." : "Create Account"}
            </button>
          </form>

          <div className="mt-7 text-center text-sm text-[#1a1814]/45">
            Already have an account?{" "}
            <Link href="/login" className="text-[#b8943f] font-bold hover:underline">
              Login
            </Link>
          </div>
        </div>
      </div>
    </div>
  )
}
