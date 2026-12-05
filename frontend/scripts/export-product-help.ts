import { writeFileSync, mkdirSync } from "node:fs"
import { dirname, resolve } from "node:path"
import { CATALOG, type CatalogEntry } from "@/lib/workflowCatalog"

const OUT = resolve(__dirname, "../../../backend/services/data/product_help.json")

function topic(e: CatalogEntry) {
  return {
    id: e.id,
    title: e.title,
    kind: e.kind,
    href: e.href,
    explanation: e.explanation,
    steps: e.steps ?? [],
    gl: e.gl ?? "",
    tags: e.tags ?? [],
    modules: e.modules ?? ["base"],
    tenants: e.tenants ?? [],
    segment: e.segment,
  }
}

function main() {
  const topics = CATALOG.map(topic)
  const hrefs = new Set(topics.map(t => t.href.split("?")[0]))
  const payload = {
    version: 1,
    generated_from: "frontend/src/lib/workflowCatalog.ts + workflowCatalogDeep.ts",
    topic_count: topics.length,
    unique_hrefs: hrefs.size,
    topics,
  }
  mkdirSync(dirname(OUT), { recursive: true })
  writeFileSync(OUT, JSON.stringify(payload, null, 2) + "\n", "utf8")
  console.log(`wrote ${topics.length} topics (${hrefs.size} unique hrefs) to ${OUT}`)
}

main()
