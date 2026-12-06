import type { CapacitorConfig } from "@capacitor/cli"

/**
 * Thin WebView around the existing Next.js PWA.
 *
 * A blank CAPACITOR_SERVER_URL loads the production frontend. Set the
 * variable to another origin to override that. Set it to "off" to keep the
 * local www splash instead of opening a server.
 */
const PRODUCTION_SERVER_URL = "https://app.easy-books.app"

function resolveServerUrl(): string {
  const raw = (process.env.CAPACITOR_SERVER_URL ?? "").trim()
  if (raw === "off") return ""
  return raw || PRODUCTION_SERVER_URL
}

const serverUrl = resolveServerUrl()

const config: CapacitorConfig = {
  appId: "app.easybooks.mobile",
  appName: "Easy-Books",
  webDir: "www",
  backgroundColor: "#f6f3ee",
  plugins: {
    PushNotifications: {
      presentationOptions: ["badge", "sound", "alert"],
    },
    StatusBar: {
      style: "DARK",
      backgroundColor: "#f6f3ee",
    },
  },
}

if (serverUrl) {
  config.server = {
    url: serverUrl,
    cleartext: serverUrl.startsWith("http://"),
  }
}

export default config
