import { useState } from "react"
import type { OrchestratorEvent, RerunOverrides, UploadedDocument } from "orchestrator-types"
import { TextField } from "./FormField"
import { PdfDropField, type KeptDocument } from "./PdfDropField"

// Where the docs stage's current draft came from: the URL it crawled or the
// PDF it read, as the latest docs call recorded it. A run on the schema alone
// has neither.
export interface DocsSourceValue {
  seedUrl: string
  document: KeptDocument | null
}

// The journal keeps an upload as "<32 hex>-<name>.md" (cicd_platform_builder's
// stages/docs/uploads.py); the person uploaded "<name>.pdf".
const KEPT_NAME = /^[0-9a-f]{32}-(.+)\.md$/

function keptDocument(name: string): KeptDocument {
  const match = KEPT_NAME.exec(name)
  return { document_upload: name, filename: match ? `${match[1]}.pdf` : name }
}

export function currentDocsSource(events: OrchestratorEvent[]): DocsSourceValue | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i]
    if (event.stage !== "docs" || event.type !== "call_started") continue
    const data = event.data ?? {}
    if (data.crawl === false) return null
    const upload = typeof data.document_upload === "string" ? data.document_upload : ""
    return {
      seedUrl: upload ? "" : typeof data.seed_url === "string" ? data.seed_url : "",
      document: upload ? keptDocument(upload) : null,
    }
  }
  return null
}

// What a new draft must change to read `next` in place of `current`: another
// PDF, or a URL in place of a PDF or of another URL. Undefined when nothing
// changed, or when `next` names no documentation at all.
export function sourceOverrides(current: DocsSourceValue, next: DocsSourceValue): RerunOverrides | undefined {
  if (next.document) {
    return next.document.document_upload === current.document?.document_upload
      ? undefined
      : { document_upload: next.document.document_upload }
  }
  const url = next.seedUrl.trim()
  if (!url || (url === current.seedUrl && !current.document)) return undefined
  return { seed_url: url }
}

export function useDocsSource(events: OrchestratorEvent[]) {
  const current = currentDocsSource(events)
  const key = current ? `${current.document?.document_upload ?? ""}|${current.seedUrl}` : ""
  const [edited, setEdited] = useState<{ key: string; value: DocsSourceValue } | null>(null)
  // A new draft (or a run that moved on) starts the fields from the run again.
  const changed = edited !== null && edited.key === key
  const value = changed ? edited.value : current
  const setValue = (next: DocsSourceValue) => setEdited({ key, value: next })
  const overrides = current && value ? sourceOverrides(current, value) : undefined
  // Only a person clearing the fields leaves nothing to read: a mock run can
  // start with neither a URL nor a PDF and still take a new draft.
  const empty = changed && value !== null && !value.document && !value.seedUrl.trim()
  return { current, value, setValue, overrides, empty }
}

// The URL or PDF the docs stage reads, kept on screen after the run starts: a
// person can swap in another before docs is approved, and sees it disabled
// after that.
export function DocsSourceFields({
  value,
  onChange,
  onUploadPdf,
  disabled,
}: {
  value: DocsSourceValue
  onChange: (value: DocsSourceValue) => void
  onUploadPdf?: (file: File) => Promise<UploadedDocument>
  disabled: boolean
}) {
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
      <TextField
        label="Documentation URL"
        value={value.seedUrl}
        onChange={(seedUrl) => onChange({ ...value, seedUrl })}
        disabled={disabled || value.document !== null}
      />
      {(onUploadPdf || value.document) && (
        <>
          <div
            aria-hidden
            style={{
              alignSelf: "center",
              fontFamily: "var(--font-sans)",
              fontSize: 13,
              color: "var(--text-muted)",
            }}
          >
            or
          </div>
          <PdfDropField
            document={value.document}
            onUpload={onUploadPdf ?? (() => Promise.reject(new Error("Uploading is not available here.")))}
            onChange={(document) => onChange({ ...value, document })}
            disabled={disabled || !onUploadPdf || value.seedUrl.trim() !== ""}
          />
        </>
      )}
    </div>
  )
}
