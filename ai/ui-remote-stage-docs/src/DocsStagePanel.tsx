import { useState } from "react"
import type { ReactNode } from "react"
import { Button, CodeBlock, StageInfoNote } from "design-system"
import "design-system/integration.css"
import type { StagePanelProps } from "orchestrator-types"
import { DocsSourceFields, useDocsSource } from "./DocsSource"

// Docs's own stage panel — approve/retry when Docs is the live pending stage
// (onApprove/onRetry given), a read-only "back to current" view when it's a
// past stage being viewed via the Stepper (onBack given instead). Its own
// file, not a shared component parameterized by StageId: Docs's real backend
// output and prompt are free to diverge from the other five stages' own,
// independently, without touching them.
export function DocsStagePanel({
  busy,
  latestResult,
  events,
  onApprove,
  onRetry,
  onUploadPdf,
  onBack,
  readOnly = false,
  stageDetail = null,
}: StagePanelProps) {
  const [correction, setCorrection] = useState("")
  const source = useDocsSource(events)
  const failed = latestResult?.type === "call_failed"
  const output = failed
    ? String(latestResult?.data?.error ?? "Stage failed.")
    : String(latestResult?.data?.output ?? (onBack ? "No output recorded for this stage yet." : ""))

  if (onBack) {
    return (
      <Panel>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
          <h2 style={headingStyle}>Docs stage output</h2>
          <Button variant="ghost" size="sm" onClick={onBack}>
            ← Back to latest stage
          </Button>
        </div>
        <StageInfoNote detail={stageDetail} />
        {source.current && <DocsSourceFields value={source.current} onChange={() => {}} disabled />}
        <CodeBlock code={output} title="docs output (read-only)" lang="docs" />
      </Panel>
    )
  }

  const hasResult = latestResult !== null

  return (
    <Panel>
      <h2 style={headingStyle}>Docs stage output</h2>
      <StageInfoNote detail={stageDetail} />
      {/* Another URL or PDF takes effect with New draft, and until then the
          output above it is from the old one, so Approve waits for it. */}
      {source.value && (
        <DocsSourceFields
          value={source.value}
          onChange={source.setValue}
          onUploadPdf={onUploadPdf}
          disabled={busy || readOnly}
        />
      )}

      {/* Matches Callout.jsx's real "danger" tone exactly: bg danger-100,
          border --danger-border (not the fully-saturated danger-500),
          radius-md, 14px/16px padding — see tokens.css's --danger-border
          for why that one's a token this port adds on top of the source. */}
      {failed && (
        <div
          style={{
            display: "flex",
            gap: 12,
            padding: "14px 16px",
            background: "var(--danger-100)",
            border: "1px solid var(--danger-border)",
            borderRadius: "var(--radius-md)",
            fontFamily: "var(--font-sans)",
          }}
        >
          <div style={{ fontWeight: 600, fontSize: 14, color: "var(--text-strong)" }}>Automated check: FAILED</div>
        </div>
      )}

      <CodeBlock code={busy ? "Generating…" : hasResult ? output : "No output yet."} title="docs output" lang="docs" />

      <div>
        {/* The wireframe this was drawn from pre-fills this field with the
            actual prompt that was used, editable in place. We can't
            faithfully do that: ai/orchestrator doesn't store or expose "the
            literal prompt used" anywhere, agents build it from context + the
            constraints list, there's no single retrievable prompt string to
            pre-fill with. This is the real, honest equivalent: an empty
            field for a new correction, recorded via the same
            add-constraint-then-retry mechanism the backend actually has -
            labeled to match what it actually is, not the wireframe's own
            pre-fill-and-edit framing. */}
        <p style={labelStyle}>Add a rule</p>
        <textarea
          className="orch-field"
          value={correction}
          onChange={(e) => setCorrection(e.target.value)}
          placeholder="Describe what should change"
          rows={2}
          disabled={readOnly}
          style={textareaStyle}
        />
      </div>

      <div style={{ display: "flex", gap: "var(--space-2)" }}>
        <Button
          variant="primary"
          size="sm"
          disabled={busy || !hasResult || failed || readOnly || source.overrides !== undefined}
          onClick={() => onApprove?.()}
        >
          Approve
        </Button>
        <Button
          variant="secondary"
          size="sm"
          disabled={busy || readOnly || source.empty}
          onClick={() => {
            onRetry?.(correction.trim() || undefined, source.overrides)
            setCorrection("")
          }}
        >
          New draft
        </Button>
      </div>
    </Panel>
  )
}

const headingStyle = {
  fontFamily: "var(--font-display)",
  fontSize: "var(--text-md)",
  fontWeight: "var(--weight-bold)",
  color: "var(--text-strong)",
  margin: 0,
} as const

const labelStyle = {
  fontFamily: "var(--font-sans)",
  fontSize: "var(--text-xs)",
  fontWeight: "var(--weight-bold)",
  color: "var(--text-strong)",
  margin: "0 0 var(--space-1)",
} as const

const textareaStyle = {
  width: "100%",
  resize: "none",
  boxSizing: "border-box",
  border: "1px solid var(--border-default)",
  borderRadius: "var(--radius-md)",
  padding: "var(--space-2) var(--space-3)",
  fontFamily: "var(--font-sans)",
  fontSize: "var(--text-sm)",
  background: "var(--surface-card)",
  color: "var(--text-body)",
} as const

function Panel({ children }: { children: ReactNode }) {
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        gap: "var(--space-3)",
        height: "100%",
        padding: "var(--space-4)",
        background: "var(--brand-faint)",
        border: "1px solid var(--border-default)",
        borderRadius: "var(--radius-md)",
        boxSizing: "border-box",
        minHeight: 0,
        overflow: "auto",
      }}
    >
      {children}
    </div>
  )
}
