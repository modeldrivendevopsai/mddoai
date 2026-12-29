// Mirrors ai/orchestrator's real REST contract (see ai/orchestrator/main.py
// and README.md) exactly, this is the single source of truth for that
// contract on the frontend side — every ui-host and ui-remote-* package
// depends on this package directly rather than keeping its own copy.

export const STAGES = ["docs", "serialization", "pim", "psm", "atl", "acceleo", "generation"] as const
export type StageId = (typeof STAGES)[number]

// What each stage is called on screen, in one place so every screen that names a
// stage (the stepper, the sidebar's list of runs) says the same thing.
export const STAGE_LABELS: Record<StageId, string> = {
  docs: "Docs",
  serialization: "Serialization",
  pim: "PIM",
  psm: "PSM",
  atl: "ATL",
  acceleo: "Acceleo",
  generation: "Generation + Test",
}

// Mirrors the backend's own real per-stage metadata shape, fetched once
// from GET /stages (see StageMetadataResponse below), so a panel can
// explain its own stage honestly instead of a hand-written description
// hardcoded per panel.
export interface StageDetail {
  description: string
  input: string
  output: string
  // False for a stage that still ignores its real input and always
  // returns the same fixed placeholder content, see the stage's own
  // `output` text for exactly what's still missing.
  real: boolean
}

export interface StageMetadataResponse {
  stages: StageId[]
  descriptions: Record<StageId, string>
  details: Record<StageId, StageDetail>
}

export type OrchestratorEventType =
  | "call_started"
  | "call_completed"
  | "call_failed"
  | "review_approved"
  | "review_rejected"
  | "constraint_added"
  | "documentation_extended"
  | "constraints_promoted"
  | "platform_published"
  // A run made by forking an earlier one at a stage: its data names that run.
  | "forked_from"
  | "tool_called"
  | "user_message"
  | "message"
  | "message_failed"

// The types cicd_platform_builder itself reports as raw pipeline facts — a
// real signal that a run has actually started. The others (tool_called,
// user_message, message, message_failed) are chat-layer-only: a chat message
// adds them for a plain conversational turn too, even when the LLM decides not to
// call any tool, so their presence alone doesn't mean a real run exists.
export const PIPELINE_EVENT_TYPES: readonly OrchestratorEventType[] = [
  "call_started",
  "call_completed",
  "call_failed",
  "review_approved",
  "review_rejected",
  "constraint_added",
  "documentation_extended",
  "constraints_promoted",
  "platform_published",
  // A forked run has only this event until its first stage runs, and it is
  // still a real run, paused at the stage it was forked at.
  "forked_from",
]

export interface OrchestratorEvent {
  type: OrchestratorEventType
  stage: StageId | null
  timestamp: number
  // Every structured event type above except "message"/"user_message"
  // carries "data" — the real, complete fact cicd_platform_builder (or, for
  // tool_called, orchestrator itself) recorded, not just prose about it.
  // "message"/"user_message" carry "text" instead, plus "model" naming
  // which LLM produced that reply (null for a purely structured event, or
  // when narration itself failed, see chat_log.py's own narration logic).
  data?: Record<string, unknown>
  text?: string
  model?: string | null
}

export interface EventsResponse {
  events: OrchestratorEvent[]
  current_stage: StageId | null
  busy: boolean
  model: string | null
  // False for a past run's frozen event log (see main.py's /events?run_id=),
  // true for the live run — the seam the frontend uses to go read-only.
  is_current: boolean
  // The real run this response describes — always present (cicd_platform_builder's
  // own /events always reports it, see chat_log.get_events()), whether this
  // is the live run or a past one being viewed read-only. The attempts
  // browser needs this real id to know which run's own attempt tree to read.
  run_id: string
  // True while a chat message sent to this run is still being answered. The
  // answer arrives as later events, since POST /message returns at once.
  replying: boolean
}

// One entry per run, for the sidebar's
// session list. is_current is false for anything but the live run; those
// are read-only history. started_at is when the run's first event happened, in
// seconds since the epoch, or null for a run nothing has happened on.
export interface RunSummary {
  run_id: string
  platform_name: string | null
  current_stage: StageId | null
  busy: boolean
  is_current: boolean
  started_at: number | null
}

export interface StartedResponse {
  status: "started"
  stage: StageId
}

export interface CompleteResponse {
  status: "complete"
}

export interface ResetResponse {
  status: "reset"
}

export interface ResumeResponse {
  run_id: string
  current_stage: StageId | null
}

// fork_run()'s own response shape: a genuinely new run_id, already current,
// paused at stage pending review - never auto-started, even for a stage
// outside _REQUIRES_MANUAL_START (see runs.py's own fork_run() docstring
// for why).
export interface ForkResponse {
  run_id: string
  stage: StageId
}

// GET /publish: what POST /publish uses for the current run when given
// nothing. output_filename is null when the generation stage produced more
// than one file, so the person has to say which one is the pipeline file.
export interface PublishDefaults {
  name: string | null
  output_filename: string | null
}

// POST /publish: the platform as the journal keeps it. The version is
// MAJOR.MINOR.PATCH, such as 1.2.0.
export interface PublishedPlatform {
  id: string
  name: string
  version: string
  output_filename: string
}

// GET /platforms: a platform at its latest version, with every version it has.
// Only the published versions can be purged: a version that came with the stack
// cannot, so published_versions can be fewer than versions.
//
// source_run_id and published_at are null for a platform that came with the
// stack: no run made it and it was never published.
export interface PlatformSummary {
  id: string
  name: string
  output_filename: string
  output_model_name: string
  version: string
  versions: string[]
  published_versions: string[]
  published: boolean
  source_run_id: string | null
  published_at: string | null
}

// GET /platforms/{id}: one version of a platform, with the text of each of
// its three files.
export interface PlatformFiles {
  metamodel: string
  transformation: string
  template: string
}

export interface PlatformDetail extends PlatformSummary {
  files: PlatformFiles
}

// A correction: a constraint added to a stage. `learned` is true for a fix the
// validator's errors produced, false for one a person typed.
export interface Correction {
  text: string
  learned: boolean
}

// What one call of a stage spent and carried. `rounds` is how many tries by the
// model the call took, null for a stage that has no generate-and-check loop.
// `ran_with` is how many corrections the stage had when the call began, which is
// what explains how the call went. `given` are the corrections added since the
// previous call ended, where a person's correction shows, and `learned` those
// added while it ran. `promoted` is the texts a person made permanent after it.
export interface AttemptEvolution {
  rounds: number | null
  ran_with: number
  given: Correction[]
  learned: Correction[]
  promoted: string[]
  mock: boolean
}

// "failed" is a call that raised, "valid" or "invalid" a result the validator
// judged, "done" a result nothing checked.
export type CallOutcome = "valid" | "invalid" | "failed" | "done"

// One call of a stage. `attempt_n` is the number of the attempt it was recorded
// as, null for a call that stopped on an error before it had a result, or whose
// number could not be told.
export interface StageCall extends AttemptEvolution {
  attempt_n: number | null
  outcome: CallOutcome
}

// A stage's calls in a run, oldest first. `waiting` holds the corrections no call
// has started with yet.
export interface StageEvolution {
  stage: StageId
  calls: StageCall[]
  waiting: Correction[]
}

// GET /runs/{id}/evolution: what a run took, without its generated files. Only
// the stages with an evolution to show are listed, in pipeline order.
// `forked_from` names the run this one was forked from and the stage it was
// forked at, or is null: the work that run did on the earlier stages is not
// counted here.
export interface RunEvolution {
  run_id: string
  forked_from: { run_id: string | null; stage: StageId | null } | null
  stages: StageEvolution[]
}

export interface RerunStatusResponse {
  status: "rerun"
  stage: StageId
}

// A stage in pipeline.py's own _REQUIRES_MANUAL_START set (psm today) was
// just advanced into, but deliberately not auto-run — see PsmStagePanel's
// own "no output yet" / Generate button for the real UI consequence of
// this status.
export interface AdvancedPendingResponse {
  status: "advanced_pending"
  stage: StageId
}

export type ReviewResponse = StartedResponse | CompleteResponse | RerunStatusResponse | AdvancedPendingResponse

export interface RerunOverrides {
  seed_url?: string
  // The name uploadDocumentationPdf returned: the run reads that PDF's text
  // instead of crawling a URL. On a rerun, it replaces the run's documentation.
  document_upload?: string
  hint?: string
  exclude_urls?: string[]
  max_pages?: number
  max_depth?: number
  force_refresh?: boolean
  // Skips the real crawl, the docs stage returns canned placeholder output
  // instead — for local dev, so a run doesn't have to wait on a real crawl
  // every time.
  mock?: boolean
  // The platform's JSON Schema. Generation checks every file against it, and
  // the docs stage adds it to the documentation only when schema_in_docs is true.
  // crawl false skips the crawl: the schema alone is then the documentation.
  schema_url?: string
  schema_in_docs?: boolean
  crawl?: boolean
}

// The generation stage's check of the files it generated: "validation" in its
// call_completed data. Each file's checks are validator-agent's checklist.
export interface GenerationValidation {
  valid: boolean
  // The schema checked against: the run's own, or the one found for its platform.
  schema_url: string | null
  schema_sha256: string | null
  // Why no schema could be used, when one could not be fetched or looked up.
  schema_problem: string | null
  files: Record<string, { valid: boolean; checks: PipelineCheck[] }>
}

export interface PipelineCheck {
  id: string
  title: string
  status: "pass" | "fail" | "skipped"
  details: string[]
}

// One schema POST /schemas/find offers, best first. "schemastore" means
// SchemaStore.org hosts it, "external" means it is hosted anywhere else,
// usually by the platform itself.
export interface SchemaCandidate {
  name: string
  description: string
  url: string
  source: "external" | "schemastore"
}

// POST /message only accepts the message; the answer arrives through
// GET /events.
export interface MessageResponse {
  status: "accepted"
}

// One entry of ai-layer's model chain, for the chat's model picker. `name` is
// the entry's id, what a request names to use it; `label` is what a person
// reads: the key's name and the model. `tier` is the provider, and
// `available` is whether the entry is switched on.
export interface Provider {
  name: string
  label: string
  tier: string
  available: boolean
}

// Same shape as rerunStage's overrides, minus seed_url (a separate param at
// start time, empty for a run on the schema alone) — ai/orchestrator's
// docs stage takes these real retrieval parameters at start time too, not
// only on a retry (see ai/orchestrator's main.py StartRequest).
export type DocsOptions = Omit<RerunOverrides, "seed_url">

// POST /docs/pdf-uploads: a PDF's text, read and kept for a run to start from.
export interface UploadedDocument {
  document_upload: string
  filename: string
  // Pages read, and pages in the file: fewer were read past the page limit.
  page_count: number
  total_pages: number
}

// --- Modular prompt builder ------------------------------------------------
// Mirrors the backend's own real prompt-constraints shapes exactly: an
// attachment-based document plus a permanent learned-constraints list,
// persisted and resolved by a shared backend library every generation
// service reuses. Not psm-specific: the same shapes apply to every stage
// with a real, editable prompt constraints (psm, atl, acceleo today) - "name"
// is that stage's own mode string ("generation", "comparison", ...);
// there's exactly one config per name.

export type PromptAttachmentType = "text" | "file" | "context"

export interface PromptAttachment {
  id: string
  name: string
  type: PromptAttachmentType
  // Present depending on `type`: "content" for "text", "path" for "file",
  // "key" for "context" - never more than one of the three on a real
  // attachment, but all three stay optional here rather than a discriminated
  // union, matching the plain-dict shape the real backend actually sends.
  content?: string
  path?: string
  key?: string
}

export interface PromptConstraints {
  // No system_prompt field: a config's own first "text" attachment IS the
  // system message (see generation_toolkit.prompt_constraints.resolution's own
  // resolve_for_call) - built and reordered the same way as every other
  // attachment, not a separate field.
  attachments: PromptAttachment[]
  // Present once a config has been saved through the real API at least
  // once (see storage.save_config) - a freshly shipped, never-edited
  // default has neither.
  learned_constraints?: string[]
  _version?: string
}

// One real line, from a real line-by-line diff (computed server-side) of
// whichever field actually holds an attachment's meaningful text - never a
// raw diff-markup string a UI would have to re-parse.
export interface PromptDiffLine {
  op: "added" | "removed" | "unchanged"
  text: string
}

export interface ChangedPromptAttachment {
  id: string
  before: PromptAttachment
  after: PromptAttachment
  content_diff: PromptDiffLine[]
}

export interface PromptDiff {
  // The real, full attachment, not just its id, so a UI can show exactly
  // what was added or removed, not only that something was.
  attachments_added: PromptAttachment[]
  attachments_removed: PromptAttachment[]
  // No system_prompt_changed flag: a change to the system-message-role
  // attachment already shows up as its own entry here, the same as any
  // other edited attachment.
  attachments_changed: ChangedPromptAttachment[]
}

export interface PromptPreview {
  system_prompt: string
  user_content: string
  // Each body attachment's own real resolved content, keyed by its id -
  // the same content already folded into user_content above, exposed
  // per-attachment too so a UI can preview one file/context block in
  // isolation instead of only the fully assembled prompt.
  attachments: Record<string, string>
}

export interface BrokenReference {
  id: string
  error: string
}

// What adding/removing/promoting a learned constraint actually returns -
// just the real, current list, not a full PromptConstraints. Constraints live
// in their own separate, never-reverted store on the backend (see
// generation_toolkit.prompt_constraints.learned_constraints), entirely outside
// the versioned attachments/text a Save/Revert/Restore touches, so none of
// these three actions has a "_version" or "attachments" to plausibly hand
// back any more.
export interface LearnedConstraintsUpdate {
  learned_constraints: string[]
}

// One entry of a run's manifest: every attempt recorded for the run, across every
// stage, not just psm's. The rest is what the run's events say about the call
// that made the attempt (see AttemptEvolution), and how that call ended, left out
// for an attempt whose call did not say.
export interface ManifestEntry extends Partial<AttemptEvolution> {
  run_id: string
  stage: StageId
  attempt_n: number
  valid: boolean
  timestamp: string
  outcome?: CallOutcome
}

export interface AttemptArtifact {
  filename: string
  content: string
}

// One attempt's real persisted files (see
// cicd_platform_builder/stages/_attempts_read.py's own read_attempt).
// prompt/prompt_version are null for a stage with no real, config-driven
// prompt yet (every stage besides psm's own generation-mode calls today).
export interface AttemptDetail {
  artifact: AttemptArtifact | null
  result: Record<string, unknown>
  prompt: Record<string, string> | null
  prompt_version: string | null
}

// --- LLM settings: keys and the model chain --------------------------------
// ai-layer's own shapes (see its routes/settings.py), passed through the
// orchestrator's /settings/* unchanged. No shape ever carries a secret.

// A provider key. `hint` is the secret's last few characters, empty for a
// secret too short to show any of.
export interface ApiKey {
  id: string
  provider: string
  label: string
  added_by: string
  hint: string
  created_at: string
  // False when the key was saved under another MDDOAI_KEYS_ENCRYPTION_KEY: it
  // can't be used until its secret is replaced.
  readable: boolean
}

// One entry of the chain ai-layer tries from top to bottom: a model, and the
// key it is called with. `position` counts from 0, the top.
export interface ChainEntry {
  id: string
  key_id: string
  model: string
  enabled: boolean
  position: number
  key_label: string
  provider: string
  hint: string
  // False when its key can't be decrypted: ai-layer leaves the entry out.
  readable: boolean
}

// The answer to one tiny real call through a model and key.
export interface EntryCheck {
  ok: boolean
  error?: string
}

// One chain entry's calls over the range asked for (ai-layer's GET /usage).
// Every try counts, including those the chain fell through. An entry removed
// since still has its row, with `in_chain` false and no `key_label`.
export interface UsageRow {
  entry_id: string
  model: string
  calls: number
  succeeded: number
  rate_limited: number
  auth_failed: number
  other_failed: number
  input_tokens: number
  output_tokens: number
  // Over the calls that succeeded; null when none did.
  avg_latency_ms: number | null
  last_error_at: string | null
  last_error: string | null
  key_label: string | null
  in_chain: boolean
}
