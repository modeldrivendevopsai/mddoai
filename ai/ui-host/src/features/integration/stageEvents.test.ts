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

  it("keeps a PDF swapped in from the docs panel, so Restart reads that one", () => {
    const docsCall = (data: Record<string, unknown>): OrchestratorEvent => ({
      type: "call_started",
      stage: "docs",
      timestamp: 0,
      data: { platform_description: "GitLab CI", seed_url: "", hint: "triggers", ...data },
    })

    const restarted = originalDocsInput([
      docsCall({ document_upload: "a-first-pipeline.md" }),
      docsCall({ document_upload: "b-gitlab-ci-caching.md" }),
    ])

    expect(restarted?.docsOptions.document_upload).toBe("b-gitlab-ci-caching.md")
    expect(restarted?.docsOptions.hint).toBe("triggers")
  })

  it("keeps a URL swapped in for the PDF", () => {
    const first: OrchestratorEvent = {
      type: "call_started",
      stage: "docs",
      timestamp: 0,
      data: { platform_description: "GitLab CI", seed_url: "", document_upload: "a-manual.md" },
    }
    const second: OrchestratorEvent = { ...first, data: { platform_description: "GitLab CI", seed_url: "https://docs.gitlab.com/ci/" } }

    expect(originalDocsInput([first, second])).toEqual({
      platformDescription: "GitLab CI",
      seedUrl: "https://docs.gitlab.com/ci/",
      docsOptions: {},
    })
  })
})
