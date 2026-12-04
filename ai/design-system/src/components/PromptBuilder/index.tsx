import { useEffect, useRef, useState } from "react"
import { JsonView } from "./JsonView"
import { PreviewPane } from "./PreviewPane"
import { PromptDocument } from "./PromptDocument"
import { useAutoSave } from "./useAutoSave"
import { VersionHistory } from "./VersionHistory"
import type { BrokenReference, LearnedConstraintsUpdate, PromptBuilderProps, PromptConstraints } from "./types"

export type {
  Attachment,
  AttachmentType,
  BrokenReference,
  ChangedAttachment,
  LearnedConstraintsUpdate,
  PromptBuilderCallbacks,
  PromptBuilderManifest,
  PromptBuilderPromotion,
  PromptBuilderProps,
  PromptConstraints,
  PromptDiff,
  PromptDiffLine,
  PromptPreview,
} from "./types"

// The actual reusable prompt-builder mechanism: manifest + callbacks
// drive everything, this component (and every one under this folder)
// carries no knowledge of psm, atl, or any other specific stage - the same
// component, a different manifest and callback set per caller, exactly
// like the backend's generation_toolkit.prompt_constraints package is the same
// functions with a different config_dir/context_values per caller.
export function PromptBuilder({ manifest, callbacks, promote, readOnly = false }: PromptBuilderProps) {
  const [config, setConfig] = useState<PromptConstraints | null>(null)
  const [availableFiles, setAvailableFiles] = useState<string[] | undefined>(undefined)
  const [broken, setBroken] = useState<BrokenReference[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [reorderError, setReorderError] = useState<string | null>(null)
  // A real preview response, tagged with the exact config it was resolved
  // against - not React state, since nothing here is ever rendered
  // directly, only read inside loadAttachmentPreview below. Declared
  // unconditionally up front with every other hook, not after the
  // loading-state early returns below: a hook called on only some renders
  // (e.g. only once `config` has finished loading) breaks React's own
  // "same hooks, same order, every render" rule. Tagging by config, rather
  // than a separate cache + a config-watching clear effect + a separate
  // staleness-check ref, is self-healing on its own: a late response for
  // an old draft can only ever overwrite this with a config that no longer
  // matches the current render's own `config`, so the very next read
  // simply misses and re-fetches - it can never be read back as a false
  // hit for a newer draft.
  const previewCacheRef = useRef<{ config: PromptConstraints; attachments: Record<string, string> } | null>(null)
  const { saving, saveError, incomplete, markSaved, reset } = useAutoSave(config, setConfig, callbacks, setBroken)

  // Depends on manifest.name, not just "[]" (mount-only) or `callbacks`
  // itself: a caller can keep this same PromptBuilder mounted while
  // switching it to an entirely different named config as circumstances
  // change (e.g. a stage panel that only learns which of two prompts a
  // given attempt actually used once that attempt's own real result comes
  // back, with no reason to remount the whole panel just for that). `config`
  // must reload for real when that happens, not keep showing the previous
  // manifest's content under the new one's label. `callbacks` itself isn't
  // a safe dependency here - every caller recreates that object on every
  // render regardless of whether the manifest actually changed, which would
  // reload on every keystroke elsewhere on the page - manifest.name is the
  // real, stable identity of "which config is this", the same one every
  // caller already keys its own callback closures on.
  useEffect(() => {
    let cancelled = false
    setLoadError(null)
    setReorderError(null)
    previewCacheRef.current = null
    reset()
    callbacks
      .onLoad()
      .then((loaded) => {
        if (cancelled) return
        markSaved(loaded.attachments)
        setConfig(loaded)
      })
      .catch((e) => {
        if (!cancelled) setLoadError(e instanceof Error ? e.message : "Could not load prompt.")
      })
    callbacks
      .onCheckReferences()
      .then((result) => {
        if (!cancelled) setBroken(result)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [manifest.name])

  useEffect(() => {
    if (!callbacks.onListAvailableFiles) return
    callbacks.onListAvailableFiles().then(setAvailableFiles).catch(() => undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  if (loadError) {
    return (
      <p style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-sm)", color: "var(--danger-500)" }}>{loadError}</p>
    )
  }
  if (!config) {
    return (
      <p style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-sm)", color: "var(--text-muted)" }}>Loading prompt…</p>
    )
  }

  // Only merges learned_constraints back into local state, never the whole
  // response - add/remove/promote each return just the updated constraints
  // list now (see LearnedConstraintsUpdate), not a full config, since
  // they no longer touch the versioned attachments/text at all. Merging
  // rather than replacing still matters: a naive setConfig(response) would
  // silently discard any attachments edit the human made in this same
  // sitting that hasn't been auto-saved yet.
  const mergeLearnedConstraints = (updated: LearnedConstraintsUpdate) =>
    setConfig((current) => current && { ...current, learned_constraints: updated.learned_constraints })
  const addConstraint = async (constraint: string) => mergeLearnedConstraints(await callbacks.onAddLearnedConstraints([constraint]))
  const removeConstraint = async (constraint: string) => mergeLearnedConstraints(await callbacks.onRemoveLearnedConstraint(constraint))
  // A reorder (drag-and-drop in LearnedConstraintsList) is a real, separate
  // network call, the same as add/remove above, not a local-only setConfig
  // - constraints live in their own separate, never-reverted store (see
  // types.ts's own LearnedConstraintsUpdate), entirely outside what the
  // debounced attachments autosave (useAutoSave) ever touches, so nothing
  // else in this component would ever persist a reorder on its own.
  // Catches a rejection (e.g. a stale drag racing a concurrent edit to the
  // same config) instead of leaving it unhandled: mergeLearnedConstraints
  // is simply skipped on failure, so the list already renders back in its
  // last-confirmed order (LearnedConstraintsList has no order state of its
  // own) - reorderError below is only there to tell the human why the drop
  // didn't stick, not to undo anything itself.
  const reorderConstraints = async (constraints: string[]) => {
    try {
      mergeLearnedConstraints(await callbacks.onReorderLearnedConstraints(constraints))
      setReorderError(null)
    } catch (e) {
      setReorderError(e instanceof Error ? e.message : "Could not reorder the rules.")
    }
  }
  // Same merge as add/remove above: a promotion also just changes
  // learned_constraints on this same config, so the promoted correction
  // shows up in the list immediately, in the same section, rather than
  // only after this component happens to remount. Still returns the
  // resolved config (matching the real onPromoteConstraints signature
  // every caller already has), even though the merge above is what this
  // component itself actually cares about.
  const promoteConstraints = promote
    ? async (constraints: string[]) => {
        const updated = await promote.onPromote(constraints)
        mergeLearnedConstraints(updated)
        return updated
      }
    : undefined

  // Backed by the same preview endpoint PreviewPane already calls, resolved
  // against the exact current `config` (attachments and edits included) -
  // the first chip expanded against a given draft fetches every
  // attachment's real content in one call, every later chip on that SAME
  // draft just reads the cache (see previewCacheRef's own comment above for
  // why a plain config-identity tag is enough, with no separate clearing
  // step or staleness check needed).
  const loadAttachmentPreview = async (id: string): Promise<string | undefined> => {
    if (previewCacheRef.current?.config === config) return previewCacheRef.current.attachments[id]
    const preview = await callbacks.onPreview(config)
    previewCacheRef.current = { config, attachments: preview.attachments }
    return preview.attachments[id]
  }

  // A restore (Version History's own Restore button, the shipped default
  // included - see VersionHistory.tsx's own SHIPPED_DEFAULT_VERSION) is
  // already a real save on the backend - marking it caught up here too,
  // not just setConfig(restored) alone, stops the auto-save effect above
  // from treating the resulting config change as a fresh, unsaved edit and
  // immediately re-saving the exact thing that was just restored.
  const handleRestored = (restored: PromptConstraints) => {
    markSaved(restored.attachments)
    setConfig(restored)
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-3)" }}>
      <h3
        style={{
          fontFamily: "var(--font-display)",
          fontSize: "var(--text-sm)",
          fontWeight: "var(--weight-bold)",
          color: "var(--text-strong)",
          margin: 0,
        }}
      >
        {manifest.label}
      </h3>

      <PromptDocument
        attachments={config.attachments}
        attachmentTypes={manifest.attachmentTypes}
        contextKeyOptions={manifest.contextKeyOptions}
        availableFiles={availableFiles}
        broken={broken}
        readOnly={readOnly}
        onUploadFile={callbacks.onUploadFile}
        onPreviewAttachment={loadAttachmentPreview}
        onAttachmentsChange={(attachments) => setConfig({ ...config, attachments })}
        learnedConstraints={config.learned_constraints ?? []}
        onAddConstraint={addConstraint}
        onRemoveConstraint={removeConstraint}
        onReorderConstraints={reorderConstraints}
        promote={promoteConstraints ? { initialBlock: promote!.initialBlock, onPromote: promoteConstraints } : undefined}
      />
      {reorderError && (
        <p style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-xs)", color: "var(--danger-500)", margin: 0 }}>
          {reorderError}
        </p>
      )}

      <PreviewPane onPreview={() => callbacks.onPreview(config)} />
      <JsonView config={config} />
      <VersionHistory
        // Keyed by which config this actually is (manifest.name), not just
        // remounted whenever `config` itself changes - a real edit autosaving
        // a new _version must NOT reset this panel's own open/collapsed
        // state, but a caller switching this same PromptBuilder to an
        // entirely different config (see e.g. PsmStagePanel's own generation
        // vs. comparison manifest) is a genuinely different version history,
        // and starting it fresh (collapsed, no stale diff selection) is
        // correct there.
        key={manifest.name}
        onLoadHistory={() => callbacks.onLoadHistory()}
        onDiffVersions={(versionA, versionB) => callbacks.onDiffVersions(versionA, versionB)}
        onRestoreVersion={(version) => callbacks.onRestoreVersion(version)}
        onRestored={handleRestored}
        currentVersion={config._version}
        readOnly={readOnly}
      />

      {/* No manual Save button: an edit auto-saves itself a short pause
          after you stop typing. This is the one place that says so, since
          nothing else on screen would otherwise tell you your edits are
          actually being persisted. `incomplete` (a freshly added file/
          auto-filled-data attachment with nothing picked yet) is its own
          calm, non-error state, not folded into saveError below: it isn't
          a failure, saving just hasn't started yet because there's nothing
          valid to save. */}
      {/* Only one of this line or the error below ever shows: a failed save
          already has its own, more specific message right underneath, so
          reassuring the human "all changes saved automatically" at the same
          time would just contradict it. */}
      {!readOnly && !saveError && (
        <p style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-2xs)", color: "var(--text-muted)", margin: 0 }}>
          {saving ? "Saving…" : incomplete ? "Not saved yet, finish the new attachment above" : "All changes saved automatically"}
        </p>
      )}
      {saveError && (
        <p style={{ fontFamily: "var(--font-sans)", fontSize: "var(--text-xs)", color: "var(--danger-500)", margin: 0 }}>
          {saveError}
        </p>
      )}
    </div>
  )
}
