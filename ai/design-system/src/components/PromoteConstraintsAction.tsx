import { useState } from "react"
import { Button } from "./Button"

export interface PromoteConstraintsActionProps {
  // The exact constraint string that produced this validated success,
  // rendered by the backend as a "- one\n- two" bullet block - prefilled
  // into the editable draft below, never sent as-is.
  initialConstraintsBlock: string
  // Promise<unknown>, not Promise<void>: the real onPromoteConstraints prop
  // resolves to the updated constraints list (see orchestrator-types' own
  // LearnedConstraintsUpdate), which this component never needs to look at
  // - it just awaits completion - but a caller's own resolved value type
  // must still be assignable here, and Promise<X> is never assignable to
  // Promise<void> for a concrete X.
  onPromote: (constraints: string[]) => Promise<unknown>
}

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

function parseConstraintsBlock(block: string): string[] {
  return block
    .split("\n")
    .map((line) => line.replace(/^-\s*/, "").trim())
    .filter(Boolean)
}

// Adds one validated run's own live corrections to the "Permanent
// constraints" list right below this button: a real, human-confirmed,
// editable-before-confirming action, the backend gating this on a real
// validated success (see the calling stage panel's own canPromote check)
// rather than automatic capture of every typed correction. Generic across
// every stage that offers promotion (psm, atl, acceleo): it carries no
// stage identity of its own, only a prefilled constraints block and a
// promote callback the caller already bound to its own stage's real
// endpoint. Rendered directly above that same list, inside its own
// section, so it reads as an entry point into it, not a separate feature.
export function PromoteConstraintsAction({ initialConstraintsBlock, onPromote }: PromoteConstraintsActionProps) {
  const [draft, setDraft] = useState<string | null>(null)
  // True while a promote request is in flight - guards Confirm against a
  // rapid double-click submitting the same constraints twice before the
  // first request's own await resolves and clears the draft.
  const [promoting, setPromoting] = useState(false)
  // Why the last try did not save, so the person can read it and press the button again.
  const [failure, setFailure] = useState<string | null>(null)

  if (draft === null) {
    return (
      <Button
        variant="secondary"
        size="sm"
        icon="Infinity"
        onClick={() => {
          setFailure(null)
          setDraft(initialConstraintsBlock)
        }}
      >
        Make permanent
      </Button>
    )
  }

  const confirm = async () => {
    const constraints = parseConstraintsBlock(draft)
    setPromoting(true)
    setFailure(null)
    try {
      if (constraints.length > 0) await onPromote(constraints)
      setDraft(null)
    } catch (e) {
      // The box stays open with what the person wrote, so nothing typed is lost.
      setFailure(e instanceof Error ? e.message : "Could not make these permanent.")
    } finally {
      setPromoting(false)
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-2)" }}>
      <textarea
        className="orch-field"
        aria-label="Rules to make permanent, one per line"
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        rows={3}
        style={textareaStyle}
      />
      <div style={{ display: "flex", gap: "var(--space-2)" }}>
        <Button variant="primary" size="sm" onClick={confirm} disabled={promoting}>
          {promoting ? "Making permanent…" : "Make permanent"}
        </Button>
        <Button variant="ghost" size="sm" onClick={() => setDraft(null)} disabled={promoting}>
          Cancel
        </Button>
      </div>
      {failure && (
        <p role="alert" style={{ margin: 0, fontFamily: "var(--font-sans)", fontSize: "var(--text-xs)", color: "var(--danger-text)" }}>
          {failure}
        </p>
      )}
    </div>
  )
}
