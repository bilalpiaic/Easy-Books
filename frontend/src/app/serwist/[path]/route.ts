import { spawnSync } from "node:child_process"
import { createSerwistRoute } from "@serwist/turbopack"

function serviceWorkerRevision(): string {
  const stamped = process.env.NEXT_PUBLIC_GIT_COMMIT?.trim()
  if (stamped) return stamped
  try {
    // Workers have no git binary. A thrown spawn must not take down the route.
    const sha = spawnSync("git", ["rev-parse", "HEAD"], { encoding: "utf-8" }).stdout?.trim()
    if (sha) return sha
  } catch {
    // Fall through to a unique revision.
  }
  return crypto.randomUUID()
}

const revision = serviceWorkerRevision()

export const { dynamic, dynamicParams, revalidate, generateStaticParams, GET } =
  createSerwistRoute({
    additionalPrecacheEntries: [{ url: "/~offline", revision }],
    swSrc: "src/app/sw.ts",
    useNativeEsbuild: true,
  })
