import { useEffect } from "react"
import { Button, StatusPill } from "design-system"
import type { SchemaCandidate } from "orchestrator-types"
import { SelectField, TextField } from "./FormField"
import { OTHER, useSchemaChoice } from "./useSchemaChoice"
import { useSchemaLookup } from "./useSchemaLookup"
import { isWebAddress } from "./webAddress"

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

// The matches, then a way to enter a schema's URL. There is no entry that turns
// the schema check off: generation checks against a schema whenever the platform
// has one.
function schemaOptions(candidates: SchemaCandidate[]) {
  const found = candidates.map((c) => ({
    value: c.url,
    label: `${c.name} · ${hostOf(c)}`,
    title: [c.description, c.url].filter(Boolean).join("\n"),
  }))
  return [...found, { value: OTHER, label: "Other URL…" }]
}

interface SchemaPickerProps {
  platformName: string
  documentationUrl: string
  schemaUrl: string
  onSchemaUrlChange: (url: string) => void
  onSearchingChange: (searching: boolean) => void
  onFind: (platformName: string, documentationUrl?: string) => Promise<SchemaCandidate[]>
}

// The run's platform JSON Schema, looked up from the platform name as soon as
// one is typed, best match chosen. The list offers the other matches or a URL
// of one's own. When nothing is found there is no list, only the field for a
// URL, which may stay empty.
export function SchemaPicker(props: SchemaPickerProps) {
  const { platformName, schemaUrl, onSchemaUrlChange, onSearchingChange } = props
  const { candidates, searching, error, retry } = useSchemaLookup(platformName, props.documentationUrl, props.onFind)
  const { choice, choose, typeUrl } = useSchemaChoice({ platformName, candidates, error, schemaUrl, onSchemaUrlChange })

  useEffect(() => {
    onSearchingChange(searching)
  }, [searching, onSearchingChange])

  if (!platformName.trim()) return null
  if (searching) {
    return (
      <div>
        <StatusPill variant="info">Finding schema…</StatusPill>
      </div>
    )
  }
  const matches = candidates ?? []
  const nothingFound = matches.length === 0
  const notAddress = schemaUrl.trim() !== "" && !isWebAddress(schemaUrl)
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      {!nothingFound && (
        <SelectField
          label="Platform schema"
          value={choice === "other" ? OTHER : schemaUrl}
          options={schemaOptions(matches)}
          onChange={choose}
        />
      )}
      {(nothingFound || choice === "other") && (
        <TextField
          label={nothingFound ? "Schema URL (optional)" : "Schema URL"}
          value={schemaUrl}
          placeholder="https://www.schemastore.org/circleciconfig.json"
          invalid={notAddress ? "Not a web address (http or https)" : undefined}
          onChange={typeUrl}
        />
      )}
      {error && (
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <StatusPill variant="danger" title={error}>
            Schema search failed
          </StatusPill>
          <Button type="button" variant="secondary" size="sm" onClick={retry}>
            Try again
          </Button>
        </div>
      )}
    </div>
  )
}
