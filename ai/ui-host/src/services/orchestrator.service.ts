import type {
  ApiKey,
  AttemptDetail,
  BrokenReference,
  ChainEntry,
  DocsOptions,
  EntryCheck,
  EventsResponse,
  ForkResponse,
  LearnedConstraintsUpdate,
  ManifestEntry,
  MessageResponse,
  PromptConstraints,
  PromptDiff,
  PromptPreview,
  Provider,
  PlatformDetail,
  PlatformSummary,
  PublishDefaults,
  PublishedPlatform,
  RerunOverrides,
  ResetResponse,
  ResumeResponse,
  ReviewResponse,
  RunEvolution,
  RunSummary,
  SchemaCandidate,
  StageId,
  StageMetadataResponse,
  StartedResponse,
  UploadedDocument,
  UsageRow,
} from "orchestrator-types"

// Talks to ai/orchestrator (a separate internal-only service, reached
// through ui-host's /orchestrator-api proxy) — never ai-layer directly.
// ai/orchestrator itself is the only thing that talks to ai-layer/retrieval
// (see its own README), this service layer has no other client to defer to.

// FastAPI's HTTPException responses carry a real, useful {"detail": "..."}
// body (e.g. "'psm' is not the current pending stage", or a downstream
// error's own message on /message's 500). Surface that instead of just the
// status code, a bare "request failed: 500" told a real user nothing.
//
// The thrown Error also carries the real HTTP status as a plain "status"
// property (not a dedicated exported class - callers that don't care about
// it keep using `e instanceof Error` exactly as before) so a caller that
// needs to tell a permanent client error (4xx) apart from a transient one
// (5xx, or no response at all) can, without parsing the message text - see
// design-system's own useAutoSave, which only auto-retries a failed save
// when it isn't a 4xx.
async function errorFor(label: string, res: Response): Promise<Error> {
  let message: string
  try {
    const body = await res.json()
    message = typeof body?.detail === "string" ? body.detail : `${label} request failed: ${res.status}`
  } catch {
    // Body wasn't JSON (or had no "detail"), fall through to the generic message.
    message = `${label} request failed: ${res.status}`
  }
  return Object.assign(new Error(message), { status: res.status })
}

export async function startPipeline(
  platformDescription: string,
  seedUrl: string,
  model?: string,
  docsOptions?: DocsOptions
): Promise<StartedResponse> {
  const res = await fetch("/orchestrator-api/start", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      platform_description: platformDescription,
      seed_url: seedUrl,
      model,
      ...docsOptions,
    }),
  })

  if (!res.ok) {
    throw await errorFor("Start", res)
  }

  return res.json()
}

// Uploads a PDF of the documentation, which the backend reads and keeps:
// startPipeline then takes the returned document_upload in place of a URL.
// FormData, so the browser sets the multipart Content-Type and its boundary.
export async function uploadDocumentationPdf(file: File): Promise<UploadedDocument> {
  const body = new FormData()
  body.append("file", file)
  const res = await fetch("/orchestrator-api/docs/pdf-uploads", { method: "POST", body })
  if (res.status === 413) {
    // nginx's own refusal, before the backend: its body is HTML, not {"detail"}.
    throw Object.assign(new Error(`${file.name} is too large to upload.`), { status: 413 })
  }
  if (!res.ok) throw await errorFor("Upload PDF", res)
  return res.json()
}

// The JSON Schemas known for a platform, best first: platform-hosted ones
// before SchemaStore's. Changes nothing.
export async function findSchemas(platformName: string, documentationUrl?: string): Promise<SchemaCandidate[]> {
  const res = await fetch("/orchestrator-api/schemas/find", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ platform_name: platformName, documentation_url: documentationUrl }),
  })
  if (!res.ok) {
    throw await errorFor("Schema search", res)
  }
  return (await res.json()).candidates
}

// Replaces the current run with a fresh, blank one (no stage started yet) —
// the empty-state counterpart to startPipeline(), which does the same
// replacement but also kicks off the docs stage immediately. The old run
// isn't deleted, ai/orchestrator's reset_pipeline() keeps it in history.
// 409s (surfaced via errorFor's real detail message) if a stage is
// genuinely still running.
export async function resetPipeline(): Promise<ResetResponse> {
  const res = await fetch("/orchestrator-api/reset", { method: "POST" })

  if (!res.ok) {
    throw await errorFor("Reset", res)
  }

  return res.json()
}

// The counterpart to resetPipeline(): makes a past run current again,
// picking up exactly where it left off (nothing about its progress,
// constraints, or events is replayed or reset). 404s if runId is unknown,
// 409s (both surfaced via errorFor's real detail message) if a stage is
// genuinely still running on whichever run is current right now.
export async function resumeRun(runId: string): Promise<ResumeResponse> {
  const res = await fetch(`/orchestrator-api/resume/${runId}`, { method: "POST" })

  if (!res.ok) {
    throw await errorFor("Resume", res)
  }

  return res.json()
}

// Publishes the current, completed run's platform. An empty name or output file
// means the defaults of getPublishDefaults, and an empty version means the patch
// after the platform's highest. The backend refuses if runId is no longer the
// current run.
export async function publishPlatform(
  name: string,
  outputFilename: string,
  runId: string | null,
  version = ""
): Promise<PublishedPlatform> {
  const res = await fetch(`/orchestrator-api/publish`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      name: name || null,
      output_filename: outputFilename || null,
      version: version || null,
      run_id: runId,
    }),
  })

  if (!res.ok) {
    throw await errorFor("Publish", res)
  }

  return res.json()
}

// Every platform at its latest version, with the versions it has.
export async function getPlatforms(): Promise<PlatformSummary[]> {
  const res = await fetch(`/orchestrator-api/platforms`)

  if (!res.ok) {
    throw await errorFor("Platforms", res)
  }

  return (await res.json()).platforms
}

// One platform with the text of its three files: the latest version when none
// is given.
export async function getPlatform(platformId: string, version?: string): Promise<PlatformDetail> {
  const query = version ? `?${new URLSearchParams({ version })}` : ""
  const res = await fetch(`/orchestrator-api/platforms/${encodeURIComponent(platformId)}${query}`)

  if (!res.ok) {
    throw await errorFor("Platform", res)
  }

  return res.json()
}

// Purges one version of a published platform, or all of its versions when no
// version is given. Returns the versions removed. The backend refuses a
// platform that came with the stack.
export async function purgePlatform(platformId: string, version?: string): Promise<string[]> {
  const path = version
    ? `/orchestrator-api/platforms/${encodeURIComponent(platformId)}/versions/${encodeURIComponent(version)}`
    : `/orchestrator-api/platforms/${encodeURIComponent(platformId)}`
  const res = await fetch(path, { method: "DELETE" })

  if (!res.ok) {
    throw await errorFor("Purge", res)
  }

  return (await res.json()).purged
}

export async function getPublishDefaults(): Promise<PublishDefaults> {
  const res = await fetch(`/orchestrator-api/publish`)

  if (!res.ok) {
    throw await errorFor("Publish defaults", res)
  }

  return res.json()
}

// Starts a genuinely new run, seeded with sourceRunId's own real output up
// to (not including) fromStage, then pauses there pending review - the
// real target for "the problem was actually in an earlier stage, let me
// fix that one instead of redoing the whole pipeline." sourceRunId itself
// is untouched. 404s if sourceRunId is unknown, 400s if fromStage isn't a
// real stage or sourceRunId never actually reached it (both surfaced via
// errorFor's real detail message).
export async function forkRun(sourceRunId: string, fromStage: StageId): Promise<ForkResponse> {
  const res = await fetch(`/orchestrator-api/fork`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ source_run_id: sourceRunId, from_stage: fromStage }),
  })

  if (!res.ok) {
    throw await errorFor("Fork", res)
  }

  return res.json()
}

export async function getProviders(): Promise<Provider[]> {
  const res = await fetch("/orchestrator-api/providers")

  if (!res.ok) {
    throw await errorFor("Providers", res)
  }

  return res.json()
}

// Static pipeline metadata (stage list, plus each stage's real
// input/output/real shape) - safe to fetch once per mount and never
// re-poll, same reasoning as getProviders() above.
export async function getStageMetadata(): Promise<StageMetadataResponse> {
  const res = await fetch("/orchestrator-api/stages")

  if (!res.ok) {
    throw await errorFor("Stages", res)
  }

  return res.json()
}

export async function reviewStage(
  stageId: StageId,
  approved: boolean,
  correction?: string
): Promise<ReviewResponse> {
  const res = await fetch(`/orchestrator-api/review/${stageId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ approved, correction }),
  })

  if (!res.ok) {
    throw await errorFor("Review", res)
  }

  return res.json()
}

export async function rerunStage(
  stageId: StageId,
  overrides?: RerunOverrides
): Promise<StartedResponse> {
  const res = await fetch(`/orchestrator-api/rerun/${stageId}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(overrides ? { overrides } : {}),
  })

  if (!res.ok) {
    throw await errorFor("Rerun", res)
  }

  return res.json()
}

// runId omitted (or the current run's own id) polls the live run as normal.
// Any other runId reads that past run's full event log instead — read-only
// history, see ai/orchestrator/README.md's session-history section.
export async function getEvents(sinceIndex = 0, runId?: string): Promise<EventsResponse> {
  const params = new URLSearchParams({ since_index: String(sinceIndex) })
  if (runId) params.set("run_id", runId)
  const res = await fetch(`/orchestrator-api/events?${params}`)

  if (!res.ok) {
    throw await errorFor("Events", res)
  }

  return res.json()
}

// Deletes a past run for good: its history, its chat and the files of its attempts.
// The backend refuses the current run and a run a platform was published from, and
// says why in the error's message.
export async function deleteRun(runId: string): Promise<void> {
  const res = await fetch(`/orchestrator-api/runs/${encodeURIComponent(runId)}`, { method: "DELETE" })

  if (!res.ok) {
    throw await errorFor("Delete", res)
  }
}

// Every run, newest first.
export async function getRuns(): Promise<RunSummary[]> {
  const res = await fetch("/orchestrator-api/runs")

  if (!res.ok) {
    throw await errorFor("Runs", res)
  }

  return res.json()
}

export async function sendMessage(message: string): Promise<MessageResponse> {
  const res = await fetch("/orchestrator-api/message", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  })

  if (!res.ok) {
    throw await errorFor("Message", res)
  }

  return res.json()
}

// Changes the model for the rest of the run, not just what /start chose,
// every subsequent real chat() call (a stage run, a retry, or a chat
// message) picks this up. undefined/omitted means back to ai-layer's own
// automatic routing.
export async function setModel(model?: string): Promise<{ model: string | null }> {
  const res = await fetch("/orchestrator-api/model", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ model: model ?? null }),
  })

  if (!res.ok) {
    throw await errorFor("Model", res)
  }

  return res.json()
}

// --- Modular prompt builder + attempts browser (see ai/orchestrator's own
// routes/prompt_constraints.py, routes/attempts.py, both thin proxies down to
// cicd_platform_builder then that stage's own real agent) - psm, atl, and
// acceleo all expose this same real endpoint shape, so one stage-
// parameterized function set backs all three rather than hand-duplicating
// ~15 near-identical wrapper functions per stage. -----------------------

export type PromptBuilderStage = "psm" | "atl" | "acceleo"

export async function getPromptConstraints(stage: PromptBuilderStage, name: string): Promise<PromptConstraints> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}`)
  if (!res.ok) throw await errorFor("Prompt constraints", res)
  return res.json()
}

export async function savePromptConstraints(
  stage: PromptBuilderStage,
  name: string,
  config: PromptConstraints,
  options?: { keepalive?: boolean }
): Promise<PromptConstraints> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(config),
    keepalive: options?.keepalive,
  })
  if (!res.ok) throw await errorFor("Save prompt constraints", res)
  return res.json()
}

export async function previewPromptConstraints(
  stage: PromptBuilderStage,
  name: string,
  config: PromptConstraints
): Promise<PromptPreview> {
  // Sends the caller's own current, unsaved draft as the request body so
  // the preview reflects that draft exactly, not whatever the last Save
  // left on disk (see ai/orchestrator's own preview endpoints, all the way
  // down to generation_toolkit.prompt_constraints.resolution.resolve_config).
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/preview`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(config),
  })
  if (!res.ok) throw await errorFor("Prompt preview", res)
  return res.json()
}

export async function listAvailableFiles(stage: PromptBuilderStage): Promise<string[]> {
  const res = await fetch(`/orchestrator-api/${stage}/available-files`)
  if (!res.ok) throw await errorFor("Available files", res)
  return (await res.json()).files
}

export async function getPromptConstraintsHistory(stage: PromptBuilderStage, name: string): Promise<string[]> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/history`)
  if (!res.ok) throw await errorFor("Prompt history", res)
  return (await res.json()).versions
}

export async function diffPromptConstraintsVersions(
  stage: PromptBuilderStage,
  name: string,
  versionA: string,
  versionB: string
): Promise<PromptDiff> {
  const params = new URLSearchParams({ a: versionA, b: versionB })
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/diff?${params}`)
  if (!res.ok) throw await errorFor("Prompt diff", res)
  return res.json()
}

// "Revert to default" is not a separate function or endpoint: the shipped
// default is just the oldest entry in the same history getPromptConstraintsHistory
// returns (see design-system's own SHIPPED_DEFAULT_VERSION), restored
// through this exact same call with that entry's own version id.
export async function restorePromptConstraintsVersion(
  stage: PromptBuilderStage,
  name: string,
  version: string
): Promise<PromptConstraints> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/restore/${version}`, {
    method: "POST",
  })
  if (!res.ok) throw await errorFor("Restore prompt version", res)
  return res.json()
}

export async function checkPromptReferences(stage: PromptBuilderStage, name: string): Promise<BrokenReference[]> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/check-references`)
  if (!res.ok) throw await errorFor("Check prompt references", res)
  return (await res.json()).broken
}

export async function addLearnedConstraints(
  stage: PromptBuilderStage,
  name: string,
  constraints: string[]
): Promise<LearnedConstraintsUpdate> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/learned-constraints`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ constraints }),
  })
  if (!res.ok) throw await errorFor("Add learned constraints", res)
  return res.json()
}

export async function removeLearnedConstraint(
  stage: PromptBuilderStage,
  name: string,
  constraint: string
): Promise<LearnedConstraintsUpdate> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/learned-constraints`, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ constraint }),
  })
  if (!res.ok) throw await errorFor("Remove learned constraint", res)
  return res.json()
}

export async function reorderLearnedConstraints(
  stage: PromptBuilderStage,
  name: string,
  constraints: string[]
): Promise<LearnedConstraintsUpdate> {
  const res = await fetch(`/orchestrator-api/${stage}/prompt-constraints/${name}/learned-constraints/reorder`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ constraints }),
  })
  if (!res.ok) throw await errorFor("Reorder learned constraints", res)
  return res.json()
}

// Run-aware (see each stage's own stages/<stage>/actions.py promote_constraints):
// no name here, the backend infers it from the current run's own latest,
// real, successfully-validated result for that stage. Returns just the
// updated constraints list, same as add/remove above - promoting is really
// just "add", on the backend side (see psm/actions.py's own
// promote_constraints, which calls add_learned_constraints directly).
export async function promoteConstraints(
  stage: PromptBuilderStage,
  constraints: string[]
): Promise<LearnedConstraintsUpdate> {
  const res = await fetch(`/orchestrator-api/${stage}/promote-constraints`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ constraints }),
  })
  if (!res.ok) throw await errorFor("Promote constraints", res)
  return res.json()
}

// Real file upload (routes/uploads.py, three real hops down) - FormData,
// not JSON: the browser sets the real multipart Content-Type + boundary
// itself, setting one manually here would omit the boundary and break it.
export async function uploadAttachmentFile(stage: PromptBuilderStage, file: File): Promise<string> {
  const body = new FormData()
  body.append("file", file)
  const res = await fetch(`/orchestrator-api/${stage}/attachment-uploads`, { method: "POST", body })
  if (!res.ok) throw await errorFor("Upload attachment file", res)
  return (await res.json()).path
}

// psm_flow.run()'s own real routing decision (generation vs. knowledge
// mode), exposed read-only - see psm_agent/main.py's own resolve-mode
// endpoint docstring for exactly what this does and doesn't spend. psm-only,
// not stage-parameterized: only psm has this concept.
export async function resolvePsmMode(platformDescription: string): Promise<{ mode: string; metamodel_path: string | null }> {
  const params = new URLSearchParams({ platform_description: platformDescription })
  const res = await fetch(`/orchestrator-api/psm/resolve-mode?${params}`)
  if (!res.ok) throw await errorFor("Resolve psm mode", res)
  return res.json()
}

export async function getRunManifest(runId: string): Promise<ManifestEntry[]> {
  const res = await fetch(`/orchestrator-api/runs/${runId}/manifest`)
  if (!res.ok) throw await errorFor("Run manifest", res)
  return (await res.json()).attempts
}

// How a run went: per stage, each call with its tries and rules. Small, unlike the
// run's events.
export async function getRunEvolution(runId: string): Promise<RunEvolution> {
  const res = await fetch(`/orchestrator-api/runs/${encodeURIComponent(runId)}/evolution`)
  if (!res.ok) throw await errorFor("Run evolution", res)
  return res.json()
}

export async function getAttempt(runId: string, stage: string, attempt: string): Promise<AttemptDetail> {
  const res = await fetch(`/orchestrator-api/runs/${runId}/${stage}/${attempt}`)
  if (!res.ok) throw await errorFor("Attempt", res)
  return res.json()
}

// --- LLM settings: keys and the model chain ---------------------------------
// The orchestrator passes /settings/* on to ai-layer, which rebuilds its
// chain on every change, so the next LLM call uses it without a restart.

const SETTINGS = "/orchestrator-api/settings"

async function settingsCall<T>(label: string, path: string, method = "GET", body?: unknown): Promise<T> {
  const res = await fetch(`${SETTINGS}/${path}`, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  })

  if (!res.ok) {
    throw await errorFor(label, res)
  }

  // A delete answers 204 with no body.
  return (res.status === 204 ? undefined : await res.json()) as T
}

export async function listKeys(): Promise<ApiKey[]> {
  return settingsCall("Keys", "keys")
}

export async function addKey(provider: string, label: string, secret: string): Promise<ApiKey> {
  return settingsCall("Add key", "keys", "POST", { provider, label, secret })
}

// Renames a key or replaces its secret; a field left out stays as it is.
export async function changeKey(keyId: string, change: { label?: string; secret?: string }): Promise<ApiKey> {
  return settingsCall("Change key", `keys/${encodeURIComponent(keyId)}`, "PATCH", change)
}

// Also removes every chain entry that uses the key.
export async function deleteKey(keyId: string): Promise<void> {
  return settingsCall("Delete key", `keys/${encodeURIComponent(keyId)}`, "DELETE")
}

export async function listChain(): Promise<ChainEntry[]> {
  return settingsCall("Chain", "chain")
}

// Adds an entry at the bottom of the chain. ai-layer makes one tiny real call
// through it first and refuses it (422, with the provider's reason) if that fails.
export async function addEntry(keyId: string, model: string): Promise<ChainEntry> {
  return settingsCall("Add to chain", "chain", "POST", { key_id: keyId, model })
}

export async function changeEntry(entryId: string, change: { enabled?: boolean; model?: string }): Promise<ChainEntry> {
  return settingsCall("Change entry", `chain/${encodeURIComponent(entryId)}`, "PATCH", change)
}

export async function deleteEntry(entryId: string): Promise<void> {
  return settingsCall("Remove entry", `chain/${encodeURIComponent(entryId)}`, "DELETE")
}

// The new order lists every entry id exactly once, top first. Answers with the
// whole chain in its new order.
export async function reorderChain(entryIds: string[]): Promise<ChainEntry[]> {
  return settingsCall("Reorder", "chain/order", "PUT", { entry_ids: entryIds })
}

// One tiny real call through this entry alone, with no fallback.
export async function testChainEntry(entryId: string): Promise<EntryCheck> {
  return settingsCall("Test", `chain/${encodeURIComponent(entryId)}/test`, "POST")
}

// Every provider LiteLLM supports.
export async function getProviderTypes(): Promise<string[]> {
  return settingsCall("Providers", "provider-types")
}

// Model names LiteLLM knows for one provider, as "<provider>/<model>"
// suggestions; any model name is accepted.
export async function getProviderModels(provider: string): Promise<string[]> {
  return settingsCall("Models", `provider-types/${encodeURIComponent(provider)}/models`)
}

// Per chain entry over the last `hours`, or all that ai-layer keeps when null:
// calls, failures by type, tokens, latency and the latest error. Entries with
// no calls are left out.
export async function getUsage(hours: number | null): Promise<UsageRow[]> {
  return settingsCall("Usage", hours === null ? "usage" : `usage?${new URLSearchParams({ hours: String(hours) })}`)
}
