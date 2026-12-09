import { useEffect, useState } from "react"
import { Button, StatusPill } from "design-system"
import type { SchemaCandidate } from "orchestrator-types"
import { CheckboxField, SelectField, TextField } from "./FormField"

// Where a candidate is hosted: SchemaStore, or the host of its URL, which says
// whether the platform itself publishes it.
function hostOf(candidate: SchemaCandidate): string {
  if (candidate.source === "schemastore") return "SchemaStore"
  try {
    return new URL(candidate.url).host
  } catch {
    return candidate.url
  }
}

interface SchemaPickerProps {
  platformName: string
  documentationUrl: string
  schemaUrl: string
  inDocs: boolean
  onSchemaUrlChange: (url: string) => void
  onInDocsChange: (inDocs: boolean) => void
  onFind: (platformName: string, documentationUrl?: string) => Promise<SchemaCandidate[]>
}

// The run's platform JSON Schema. Find fills in the best match and lists the
// others; the URL stays editable, and an empty one means the run has no schema.
export function SchemaPicker({
  platformName,
  documentationUrl,
  schemaUrl,
  inDocs,
  onSchemaUrlChange,
  onInDocsChange,
  onFind,
}: SchemaPickerProps) {
  const [candidates, setCandidates] = useState<SchemaCandidate[] | null>(null)
  const [searching, setSearching] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Candidates found for one platform name are not offered for another.
  useEffect(() => {
    setCandidates(null)
    setError(null)
  }, [platformName])

  const find = async () => {
    setSearching(true)
    setError(null)
    try {
      const found = await onFind(platformName.trim(), documentationUrl.trim() || undefined)
      setCandidates(found)
      if (found.length) onSchemaUrlChange(found[0].url)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setSearching(false)
    }
  }

  // The list always shows what the URL field holds: a typed URL that is not one
  // of the candidates gets its own entry, and "No schema" stands for an empty one.
  const options = (candidates ?? []).map((c) => ({
    value: c.url,
    label: `${c.name} · ${hostOf(c)}`,
    title: [c.description, c.url].filter(Boolean).join("\n"),
  }))
  if (schemaUrl && !options.some((o) => o.value === schemaUrl)) options.push({ value: schemaUrl, label: schemaUrl, title: "" })
  options.push({ value: "", label: "No schema", title: "" })

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "flex-end" }}>
        <div style={{ flex: 1, minWidth: 0 }}>
          <TextField
            label="Schema URL"
            value={schemaUrl}
            placeholder="https://www.schemastore.org/circleciconfig.json"
            onChange={onSchemaUrlChange}
          />
        </div>
        <Button
          type="button"
          variant="secondary"
          size="md"
          disabled={!platformName.trim() || searching}
          onClick={find}
          style={{ flexShrink: 0 }}
        >
          {searching ? "Finding…" : "Find schema"}
        </Button>
      </div>
      {candidates && candidates.length > 0 && (
        <SelectField label="Found schemas" value={schemaUrl} options={options} onChange={onSchemaUrlChange} />
      )}
      {candidates?.length === 0 && (
        <div>
          <StatusPill variant="info">No schema found</StatusPill>
        </div>
      )}
      {error && (
        <div>
          <StatusPill variant="danger" title={error}>
            Schema search failed
          </StatusPill>
        </div>
      )}
      <CheckboxField
        label="Add the schema to the documentation"
        checked={inDocs}
        disabled={!schemaUrl.trim()}
        onChange={onInDocsChange}
      />
    </div>
  )
}
