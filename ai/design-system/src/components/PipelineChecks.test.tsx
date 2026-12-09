// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react"
import { afterEach, describe, expect, it } from "vitest"
import { PipelineChecks } from "./PipelineChecks"

afterEach(cleanup)

describe("PipelineChecks", () => {
  it("shows each check's result and title, and the details of a check that has them", () => {
    render(
      <PipelineChecks
        checks={[
          { id: "yaml", title: "The file is valid YAML", status: "pass", details: [] },
          { id: "schema", title: "The file follows the platform's schema", status: "fail", details: ["$.steps: required"] },
          { id: "format", title: "The file can be checked", status: "skipped", details: ["Only YAML pipeline files can be checked."] },
        ]}
      />
    )

    const rows = screen.getAllByRole("listitem").filter((item) => item.parentElement?.className === "mdd-checks")
    expect(rows.map((row) => row.querySelector(".mdd-checks__head")?.textContent)).toEqual([
      "PassedThe file is valid YAML",
      "FailedThe file follows the platform's schema",
      "SkippedThe file can be checked",
    ])
    expect(screen.getByText("$.steps: required")).toBeTruthy()
    expect(screen.getByText("Only YAML pipeline files can be checked.")).toBeTruthy()
  })
})
