import { describe, expect, it } from "vitest"
import type { OrchestratorEvent } from "orchestrator-types"
import { originalDocsInput } from "./stageEvents"

describe("originalDocsInput", () => {
  it("reads the schema choice back for Restart", () => {
    const started: OrchestratorEvent = {
      type: "call_started",
      stage: "docs",
      timestamp: 0,
      data: {
        platform_description: "GitLab CI",
        seed_url: "https://docs.gitlab.com/ci/",
        schema_url: "https://gitlab.com/schema.json",
        schema_in_docs: false,
      },
    }

    expect(originalDocsInput([started])).toEqual({
      platformDescription: "GitLab CI",
      seedUrl: "https://docs.gitlab.com/ci/",
      docsOptions: { schema_url: "https://gitlab.com/schema.json", schema_in_docs: false },
    })
  })

  it("reads back a run on the schema alone, which has no documentation URL", () => {
    const started: OrchestratorEvent = {
      type: "call_started",
      stage: "docs",
      timestamp: 0,
      data: { platform_description: "GitLab CI", seed_url: "", schema_url: "https://gitlab.com/schema.json", crawl: false },
    }

    expect(originalDocsInput([started])).toEqual({
      platformDescription: "GitLab CI",
      seedUrl: "",
      docsOptions: { schema_url: "https://gitlab.com/schema.json", crawl: false },
    })
  })
})
