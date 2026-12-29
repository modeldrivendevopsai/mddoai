import { useRef, useState } from "react"
import { Icon } from "design-system"
import type { UploadedDocument } from "orchestrator-types"

// The documentation as a PDF instead of a URL: dropped on the field or picked
// with the browse link. The file is uploaded and read as soon as it is chosen,
// so a PDF with no text (a scan) or a file that is not a PDF is refused here,
// before the run starts, not as a failed docs stage later.

const labelStyle: React.CSSProperties = {
  display: "block",
  fontSize: 13,
  fontWeight: 600,
  color: "var(--text-strong)",
  marginBottom: 6,
  fontFamily: "var(--font-sans)",
}

const textStyle: React.CSSProperties = {
  fontFamily: "var(--font-sans)",
  fontSize: 14,
  color: "var(--text-body)",
}

function zoneStyle(active: boolean, disabled: boolean): React.CSSProperties {
  return {
    display: "flex",
    alignItems: "center",
    justifyContent: "center",
    gap: 8,
    minHeight: 64,
    padding: "0 12px",
    background: disabled ? "var(--surface-sunken)" : active ? "var(--brand-faint)" : "var(--surface-card)",
    border: `1px dashed ${active ? "var(--brand)" : "var(--border-default)"}`,
    borderRadius: "var(--radius-md)",
    cursor: disabled ? "default" : "pointer",
    transition: "border-color 120ms ease-out, background 120ms ease-out",
  }
}

// A PDF already kept: one just uploaded knows its page counts, one a run was
// started with is known only by name.
export type KeptDocument = Pick<UploadedDocument, "document_upload" | "filename"> &
  Partial<Pick<UploadedDocument, "page_count" | "total_pages">>

function isPdf(file: File): boolean {
  return file.type === "application/pdf" || file.name.toLowerCase().endsWith(".pdf")
}

export function PdfDropField({
  document,
  onUpload,
  onChange,
  disabled = false,
}: {
  document: KeptDocument | null
  onUpload: (file: File) => Promise<UploadedDocument>
  onChange: (document: KeptDocument | null) => void
  disabled?: boolean
}) {
  const inputRef = useRef<HTMLInputElement>(null)
  const [dragging, setDragging] = useState(false)
  const [reading, setReading] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const inactive = disabled || reading !== null

  const handleFile = (file: File) => {
    setError(null)
    if (!isPdf(file)) {
      setError(`${file.name} is not a PDF.`)
      return
    }
    setReading(file.name)
    onUpload(file)
      .then(onChange)
      .catch((e) => setError(e instanceof Error ? e.message : "Upload failed."))
      .finally(() => setReading(null))
  }

  return (
    <div>
      <span style={labelStyle}>Upload documentation</span>
      {document ? (
        <div style={{ ...zoneStyle(false, disabled), justifyContent: "space-between", borderStyle: "solid" }}>
          <span style={{ display: "flex", alignItems: "center", gap: 8, minWidth: 0, ...textStyle }}>
            <Icon name="FileText" size={16} style={{ flexShrink: 0, color: "var(--brand)" }} />
            <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
              {document.filename}
            </span>
            {document.page_count === undefined || document.total_pages === undefined ? null : document.page_count <
              document.total_pages ? (
              <span style={{ color: "var(--warning-700)", flexShrink: 0 }}>
                {document.page_count} of {document.total_pages} pages read
              </span>
            ) : (
              <span style={{ color: "var(--text-muted)", flexShrink: 0 }}>
                {document.page_count} {document.page_count === 1 ? "page" : "pages"}
              </span>
            )}
          </span>
          <button
            type="button"
            aria-label={`Remove ${document.filename}`}
            title="Remove"
            disabled={disabled}
            onClick={() => onChange(null)}
            style={{
              display: "flex",
              padding: 4,
              border: "none",
              background: "transparent",
              color: "var(--text-muted)",
              cursor: disabled ? "default" : "pointer",
              opacity: disabled ? 0.5 : 1,
            }}
          >
            <Icon name="X" size={16} />
          </button>
        </div>
      ) : (
        <div
          role="button"
          tabIndex={inactive ? -1 : 0}
          aria-disabled={inactive}
          aria-label="Upload a PDF of the documentation"
          style={zoneStyle(dragging, inactive)}
          onClick={() => !inactive && inputRef.current?.click()}
          onKeyDown={(e) => {
            if (!inactive && (e.key === "Enter" || e.key === " ")) {
              e.preventDefault()
              inputRef.current?.click()
            }
          }}
          onDragOver={(e) => {
            e.preventDefault()
            if (!inactive) setDragging(true)
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault()
            setDragging(false)
            const file = e.dataTransfer.files?.[0]
            if (file && !inactive) handleFile(file)
          }}
        >
          <Icon name={reading ? "LoaderCircle" : "Upload"} size={16} style={{ color: "var(--text-muted)" }} />
          <span style={{ ...textStyle, color: inactive ? "var(--text-muted)" : "var(--text-body)" }}>
            {reading ? (
              `Reading ${reading}…`
            ) : (
              <>
                Drop PDF here, or <span style={{ color: "var(--brand)", textDecoration: "underline" }}>browse</span>
              </>
            )}
          </span>
          <input
            ref={inputRef}
            type="file"
            accept="application/pdf,.pdf"
            style={{ display: "none" }}
            onChange={(e) => {
              const file = e.target.files?.[0]
              e.target.value = ""
              if (file) handleFile(file)
            }}
          />
        </div>
      )}
      {error && (
        <p role="alert" style={{ fontFamily: "var(--font-sans)", fontSize: 12, color: "var(--danger-500)", margin: "6px 0 0" }}>
          {error}
        </p>
      )}
    </div>
  )
}
