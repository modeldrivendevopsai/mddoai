import { PipelineChecks, StatusPill } from "design-system"
import type { GenerationValidation, OrchestratorEvent } from "orchestrator-types"

function validationOf(latestResult: OrchestratorEvent | null): GenerationValidation | null {
  if (latestResult?.type !== "call_completed") return null
  const validation = latestResult.data?.validation
  return validation && typeof validation === "object" ? (validation as GenerationValidation) : null
}

// Each generated file's checklist, named when there is more than one file, and
// why no schema was used when one could not be fetched or looked up.
export function GenerationChecks({ latestResult }: { latestResult: OrchestratorEvent | null }) {
  const validation = validationOf(latestResult)
  if (!validation) return null
  const files = Object.entries(validation.files)
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
      {validation.schema_problem && (
        <div>
          <StatusPill variant="warning" title={validation.schema_problem}>
            Schema not used
          </StatusPill>
        </div>
      )}
      {files.map(([name, result]) => (
        <div key={name} style={{ display: "flex", flexDirection: "column", gap: "var(--space-1)" }}>
          {files.length > 1 && <span style={fileNameStyle}>{name}</span>}
          <PipelineChecks checks={result.checks} />
        </div>
      ))}
    </div>
  )
}

const fileNameStyle = {
  fontFamily: "var(--font-mono)",
  fontSize: "var(--text-sm)",
  color: "var(--text-strong)",
} as const
