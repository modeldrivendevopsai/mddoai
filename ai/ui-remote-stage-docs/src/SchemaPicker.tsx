import { useEffect, useState } from "react"
import { Button, StatusPill } from "design-system"
import type { SchemaCandidate } from "orchestrator-types"
import { SelectField, TextField } from "./FormField"
import { useSchemaLookup } from "./useSchemaLookup"

// The list entry that shows the URL field, for a schema the lookup did not find.
const OTHER = "other"

// How the schema was chosen. A new lookup answer replaces only an automatic
// choice, or a picked match it no longer lists.
type Choice = "auto" | "picked" | "other"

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

// The matches, or an empty entry when there are none. There is no entry that
// turns the schema check off: generation checks against a schema whenever the
// platform has one.
function schemaOptions(candidates: SchemaCandidate[] | null) {
  const found = (candidates ?? []).map((c) => ({
    value: c.url,
    label: `${c.name} · ${hostOf(c)}`,
    title: [c.description, c.url].filter(Boolean).join("\n"),
  }))
  const none = { value: "", label: candidates ? "None found" : "None" }
  return [...(found.length ? found : [none]), { value: OTHER, label: "Other URL…" }]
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
// of one's own.
export function SchemaPicker(props: SchemaPickerProps) {
  const { platformName, schemaUrl, onSchemaUrlChange, onSearchingChange } = props
  const { candidates, searching, error, retry } = useSchemaLookup(platformName, props.documentationUrl, props.onFind)
  const [choice, setChoice] = useState<Choice>("auto")

  useEffect(() => {
    onSearchingChange(searching)
  }, [searching, onSearchingChange])

  // A new answer, a failed lookup or a cleared name changes the schema here; a
  // person's own choice is made in choose(). Deliberately not run on every choice.
  useEffect(() => {
    const keeps = choice === "other"
    if (!platformName.trim() || (error && !keeps)) {
      setChoice("auto")
      onSchemaUrlChange("")
    } else if (candidates && !keeps && !(choice === "picked" && candidates.some((c) => c.url === schemaUrl))) {
      setChoice("auto")
      onSchemaUrlChange(candidates[0]?.url ?? "")
    }
  }, [candidates, error, platformName])

  const choose = (value: string) => {
    setChoice(value === OTHER ? "other" : value === "" ? "auto" : "picked")
    onSchemaUrlChange(value === OTHER ? "" : value)
  }

  if (!platformName.trim()) return null
  if (searching) {
    return (
      <div>
        <StatusPill variant="info">Finding schema…</StatusPill>
      </div>
    )
  }
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <SelectField
        label="Platform schema"
        value={choice === "other" ? OTHER : schemaUrl}
        options={schemaOptions(candidates)}
        onChange={choose}
      />
      {choice === "other" && (
        <TextField
          label="Schema URL"
          value={schemaUrl}
          placeholder="https://www.schemastore.org/circleciconfig.json"
          onChange={onSchemaUrlChange}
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
