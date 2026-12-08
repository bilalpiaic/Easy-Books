"use client"

/**
 * Optional Turnstile / hCaptcha widget.
 * Renders nothing until GET /api/security/public-config reports a provider + site key
 * (desktop / self-hosted stay captcha-free with zero config).
 */
import { useEffect, useRef, useState } from "react"
import { apiBase } from "@/lib/api"

export type CaptchaConfig = {
  provider: "turnstile" | "hcaptcha" | null
  site_key: string | null
  always?: boolean
  after_failures?: number
  required_on_signup?: boolean
  /** Progressive gate already tripped for this client IP. */
  required_now?: boolean
}

/** Whether login / forgot-password should mount the widget right now. */
export function captchaVisibleForAuth(cfg: CaptchaConfig | null | undefined): boolean {
  if (!cfg?.provider || !cfg.site_key) return false
  return !!(cfg.always || cfg.required_now)
}

declare global {
  interface Window {
    turnstile?: {
      render: (el: HTMLElement, opts: Record<string, unknown>) => string
      reset: (id?: string) => void
      remove: (id?: string) => void
    }
    hcaptcha?: {
      render: (el: HTMLElement, opts: Record<string, unknown>) => string
      reset: (id?: string) => void
      remove: (id?: string) => void
    }
  }
}

async function loadScript(src: string, id: string): Promise<void> {
  if (document.getElementById(id)) return
  await new Promise<void>((resolve, reject) => {
    const s = document.createElement("script")
    s.id = id
    s.src = src
    s.async = true
    s.onload = () => resolve()
    s.onerror = () => reject(new Error(`Failed to load ${src}`))
    document.head.appendChild(s)
  })
}

export async function fetchCaptchaConfig(): Promise<CaptchaConfig | null> {
  try {
    const r = await fetch(`${apiBase}/api/security/public-config`)
    if (!r.ok) return null
    const body = await r.json()
    return (body?.captcha as CaptchaConfig) || null
  } catch {
    return null
  }
}

export function CaptchaField({
  onToken,
  visible = true,
}: {
  onToken: (token: string | null) => void
  /** Parent decides visibility (signup when configured; login when always/forced). */
  visible?: boolean
}) {
  const [cfg, setCfg] = useState<CaptchaConfig | null>(null)
  const hostRef = useRef<HTMLDivElement>(null)
  const widgetId = useRef<string | null>(null)
  const onTokenRef = useRef(onToken)
  onTokenRef.current = onToken

  useEffect(() => {
    let cancelled = false
    fetchCaptchaConfig().then((c) => {
      if (!cancelled) setCfg(c)
    })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    onTokenRef.current(null)
    if (!visible || !cfg?.provider || !cfg.site_key) return
    const el = hostRef.current
    if (!el) return
    let alive = true

    ;(async () => {
      try {
        if (cfg.provider === "turnstile") {
          await loadScript(
            "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit",
            "eb-turnstile",
          )
          if (!alive || !window.turnstile || !hostRef.current) return
          hostRef.current.innerHTML = ""
          widgetId.current = window.turnstile.render(hostRef.current, {
            sitekey: cfg.site_key,
            callback: (token: string) => onTokenRef.current(token),
            "expired-callback": () => onTokenRef.current(null),
            "error-callback": () => onTokenRef.current(null),
          })
        } else if (cfg.provider === "hcaptcha") {
          await loadScript("https://js.hcaptcha.com/1/api.js?render=explicit", "eb-hcaptcha")
          if (!alive || !window.hcaptcha || !hostRef.current) return
          hostRef.current.innerHTML = ""
          widgetId.current = window.hcaptcha.render(hostRef.current, {
            sitekey: cfg.site_key,
            callback: (token: string) => onTokenRef.current(token),
            "expired-callback": () => onTokenRef.current(null),
            "error-callback": () => onTokenRef.current(null),
          })
        }
      } catch {
        onTokenRef.current(null)
      }
    })()

    return () => {
      alive = false
      try {
        if (cfg.provider === "turnstile" && widgetId.current && window.turnstile) {
          window.turnstile.remove(widgetId.current)
        }
        if (cfg.provider === "hcaptcha" && widgetId.current && window.hcaptcha) {
          window.hcaptcha.remove(widgetId.current)
        }
      } catch {
        /* ignore */
      }
      widgetId.current = null
    }
  }, [cfg, visible])

  if (!visible || !cfg?.provider || !cfg.site_key) return null
  return <div ref={hostRef} className="my-3 flex justify-center" />
}
