import type { NextConfig } from "next";
import { createRequire } from "module";
import { withSerwist } from "@serwist/turbopack";

const _require = createRequire(import.meta.url);
const { version } = _require("./package.json") as { version: string };

// Self-contained server bundle for Docker / script installers.
// Skip on Vercel — the platform uses its own Next.js output tracing.
// Skip for the Cloudflare Worker build (EASY_BOOKS_CF=1). OpenNext consumes
// the default Next output, and Vercel never sets this variable.
const forCloudflare = process.env.EASY_BOOKS_CF === "1"
const skipStandalone = Boolean(process.env.VERCEL) || forCloudflare

const nextConfig: NextConfig = {
  ...(skipStandalone ? {} : { output: "standalone" as const }),
  env: {
    NEXT_PUBLIC_APP_VERSION: version,
    // Stamped by install-and-run scripts at build time; empty in `npm run dev`
    NEXT_PUBLIC_GIT_COMMIT:  process.env.NEXT_PUBLIC_GIT_COMMIT  ?? "",
    NEXT_PUBLIC_BUILD_DATE:  process.env.NEXT_PUBLIC_BUILD_DATE  ?? new Date().toISOString(),
  },
  // Allow HMR from loopback aliases and the WSL2 network IP so the app
  // hydrates when opened at 127.0.0.1 (installer / Electron) or the VM IP
  // (Windows browser → WSL2), not only http://localhost:3000.
  allowedDevOrigins: ["127.0.0.1", "localhost", "172.28.52.3"],
  turbopack: {
    root: __dirname,
  },
  transpilePackages: ["@capacitor/core", "@capacitor/push-notifications"],
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
        ],
      },
    ];
  },
};

export default withSerwist(nextConfig);
