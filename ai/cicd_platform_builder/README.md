# cicd_platform_builder

The pipeline state machine for MDDOAI: walks a platform description through a fixed
`docs → serialization → pim → psm → atl → acceleo → generation` pipeline, tracks a human's
review decisions, and records every real thing that happens to a run as a structured event.
It's a standalone FastAPI service with no knowledge of chat, narration, or LLM tool-calling —
a human clicking a button and an LLM calling a tool are indistinguishable to it, both just make
REST calls. `ai/orchestrator/` is the only real caller (via
[`clients/cicd_platform_builder_client.py`](../clients/cicd_platform_builder_client.py), reached only
over HTTP, never imported as a Python package); it's what turns these raw facts into a chat
conversation and an LLM tool-calling surface.

Gets its own real capabilities from `retrieval` (`POST /fetch`/`POST /fetch/page`, for the docs
stage's real crawl and the docs stage's extra add-on action, and `POST /schemas/find`/`POST
/schemas/fetch`, for the platform's JSON Schema), `serialization_agent` (`POST
/serialize`, for the serialization stage's concept labeling — its own separate service, not a
bundled import), `psm_agent` (`POST /psm`, for the `psm` stage's own real generation-or-drift-check,
routed automatically by platform — see [`ai/psm_agent`](../psm_agent)), `validator-agent` (`POST
/validate/ecore`/`/validate/atl`/`/validate/acceleo`, for the `pim`/`atl`/`acceleo` stages' own
real validation of their DSL output, and internally by `psm_agent` itself when generating a new
metamodel; `POST /validate/pipeline`, for the `generation` stage's check of its files), and `execution-agent` (`POST /execute/atl/pim`/`POST /execute/acceleo`, for the
`generation` stage's own real ATL/Acceleo execution against a real PIM model instance — see
[`ai/execution_agent`](../execution_agent)), and `journal` (`clients/journal_client.py`: keeps each run
and its attempts, and publishes a completed run's platform, see [`ai/journal`](../journal)).

## Module layout

- **`pipeline.py`** — the state machine only: `STAGES`, `validate()`, and `class IntegrationRun`
  (one run's progress, stage execution, review handling, and background-thread mechanics). Has
  no concept of "which run is current," only "how does one run advance." Composes `EventLog`
  (`event_log.py`) rather than implementing storage itself. Deliberately does not hold
  stage-specific extra actions (like `stages/docs/actions.py`'s `extend_with_page`) — see the
  class's own docstring for exactly which methods belong here (the ones that mutate the state
  machine's own core fields) versus which don't.
- **`event_log.py`** — `class EventLog`: one run's raw event storage (`record()`, `events`).
  No reaction, no narration, no LLM call, just storage — a genuinely separate concern from stage
  advancement, called from every state-transition method for every real event type this run
  produces.
- **`runs.py`** — the process-wide run registry: which run is current (`current()`), the
  history of every run (`list_runs()`, `get_run_events()`; `load_saved()` brings them back from disk at start), and the
  genuinely compound operations that need registry-level context (`reset_pipeline()`,
  `resume_run()`, `start_pipeline()` — serialized against each other by a module-level lock so
  two concurrent requests can't each swap in a different current run). Deliberately doesn't
  duplicate any of
  `IntegrationRun`'s own methods as its own proxy functions — callers fetch the real instance
  via `current()` and call its methods directly (`runs.current().review(...)`,
  `runs.current().add_constraint(...)`), so there's exactly one place each operation is
  implemented, not two.
- **`run_store.py`**: keeps each run in the journal, and reads them back when the service starts.
- **`evolution.py`**: reads a run's events and lists, per stage, every call it made, oldest first. It also joins the journal's manifest entries to those calls.
  - A **round** is one try by the model inside a call: the answer is checked and, if it fails, tried again with what was wrong. Stages with a generate-and-check loop report rounds.
  - A **call** is one run of a stage. A call that ended with a result is recorded as an **attempt** in the journal. A call that stopped on an error before it had a result records none, though `pim` and `generation` record one for a result that failed their check.
  - A **correction** is a constraint added to a stage, typed by a person or learned from the validator's errors, which the run saves by itself while a call runs.
  - Each call says how many corrections the stage had when it began (`ran_with`), which were added since the previous call ended (`given`), and which it learned while it ran (`learned`).
  - The stage agents that record an attempt return its name in the result, and on a failure in the raised exception's `extra`, so a call and its attempt join exactly. A call whose result has no attempt name is matched to the journal's attempts by order, and only when there are as many of each. The journal is asked only for stages that record attempts, and only when some call needs it.
  - It counts only what the run itself did. A run forked from another does not include the earlier run's work, and the summary says it was forked.
- **`publishing.py`**: publishes a completed run's platform to the journal, as a version of the caller's choosing or the next patch. It takes the
  three files from the recorded events of the attempt behind the approved pipeline, not from the
  run's latest context, which a later attempt can have changed.
- **`atl_source.py`**: reads facts out of a generated ATL transformation, shared by the generation
  stage and `publishing.py`.
- **`stages/`** — one folder per stage, plus the `STAGE_DESCRIPTIONS`/`stage_agents` lookups
  `IntegrationRun.run_stage()` and orchestrator's system prompt read from. See
  [Stage-based pipeline generation](#stage-based-pipeline-generation) below for the full layout
  and why each stage gets its own folder.
- **`routes/`** — the FastAPI routes (see [API endpoints](#api-endpoints) below), one module per
  the same generic/stage-specific axis `stages/` and `orchestrator/tools/` already split on:
  `core.py` (stage-agnostic pipeline-lifecycle endpoints, plus the busy-guard and `/rerun`
  stage-mismatch validation that used to live in `orchestrator/main.py` before that split — a
  check made in one process before a mutating call to a different process is a real race, not
  just a relocation), `docs.py` (the docs stage's own extra endpoint), `psm.py` (thin
  pass-throughs to `psm_agent`'s own real prompt-constraints capability, plus `promote_constraints`,
  the one run-aware action in that file — see [The manual-start
  pause](#the-manual-start-pause-psm-atl-acceleo) below), and `attempts.py`
  (read-only attempt introspection, any stage).
- **`main.py`** — just app assembly: creates the real `FastAPI` instance and includes both
  routers. Doesn't grow as new stage-specific routes are added, since those land in their own
  `routes/<stage>.py` file instead.

```
main.py ──imports──> routes/
routes/core.py ──imports──> runs.py, pipeline.py, publishing.py, stages/
publishing.py ──imports──> runs.py, atl_source.py, clients.journal_client
routes/docs.py ──imports──> runs.py, stages/docs/, clients.retrieval_client
routes/psm.py ──imports──> runs.py, stages/psm/actions.py, clients.psm_agent_client
routes/attempts.py ──imports──> clients.journal_client, runs.py
runs.py ──imports──> pipeline.py                          (constructs/holds IntegrationRun instances)
runs.py ──imports──> evolution.py
evolution.py ──imports──> pipeline.py, clients.journal_client   (the STAGES order; the manifest, only for calls that do not name their attempt)
pipeline.py ──imports──> event_log.py, stages/
stages/__init__.py ──imports──> stages/<stage>/
stages/pim/, atl/, acceleo/ (agent.py)
    ──imports──> clients.validator_agent_client, stages/_validation.py
stages/psm/ (agent.py, actions.py) ──imports──> clients.psm_agent_client, stages/_validation.py
stages/psm/, atl/, acceleo/ (actions.py) ──imports──> their agent client, stages/promotion.py   (what a promote records)
stages/generation/ (agent.py) ──imports──> clients.execution_agent_client, atl_source.py
stages/generation/ (checks.py) ──imports──> clients.validator_agent_client, clients.retrieval_client
stages/docs/ (agent.py, actions.py) ──imports──> clients.retrieval_client
stages/docs/ (agent.py) ──imports──> schema_fit.py   (cuts a long schema down for the documentation)
stages/serialization/ (agent.py) ──imports──> clients.serialization_agent_client
```

See [ai/CLAUDE.md](../CLAUDE.md) for the step-by-step recipe for adding a new stage-specific
tool or replacing a placeholder stage agent with a real implementation.

## Stage-based pipeline generation

The pipeline turns a platform description into generated CI/CD tooling through seven fixed
stages, in order:

```python
STAGES = ["docs", "serialization", "pim", "psm", "atl", "acceleo", "generation"]
```

Each stage has exactly one agent, looked up directly by stage name, no classification or
selection step. `stages/__init__.py` assembles the lookup from each stage's own folder:

```python
stage_agents = {
    "docs": docs.agent.docs_stage,
    "serialization": serialization.agent.serialization_stage,
    "pim": pim.agent.pim_stage,
    "psm": psm.agent.psm_stage,
    "atl": atl.agent.atl_stage,
    "acceleo": acceleo.agent.acceleo_stage,
    "generation": generation.agent.gen_stage,
}
```

### One folder per stage (`stages/<stage>/`)

- **`stages/docs/agent.py`** and **`stages/serialization/agent.py`** are real agents.
- `stages/docs/agent.py` calls `retrieval`'s actual `POST /fetch` via `clients/retrieval_client.py`.
  When the run has a `schema_url`, it fetches that JSON Schema first, so a bad one fails before the
  crawl. It adds the schema to the documentation as one more page only when `schema_in_docs` is
  true. A schema longer than `SCHEMA_IN_DOCS_MAX_CHARS` (set in the compose file) first loses its
  largest named parts until it fits (`stages/docs/schema_fit.py`), and is left out if it still does
  not. With `crawl` false it does not crawl, and the schema alone is the documentation. A schema
  that cannot be made to fit then fails the stage.
- `stages/serialization/agent.py` calls the
  real, separate [`ai/serialization_agent`](../serialization_agent) service's `POST /serialize`
  via `clients/serialization_agent_client.py` — it cuts the docs into sections and labels each against
  the PIM concepts, keeping all of the text and calling no model; its own container since it makes its
  own outbound call to `pim_agent`.
- **`stages/pim/agent.py`** is still a placeholder in one real sense, no real PIM *instance*
  extraction pipeline exists yet, so it ignores a run's own real SWArch/serialization input, but
  its output is MDDOAI's own real, fixed PIM metamodel (`meta_models/com.mddoai.metamodel.pim`'s
  own model), not a one-class mock standing in for one, validated for real against
  `validator-agent`'s `POST /validate/ecore` via `clients/validator_agent_client.py`, persisting
  the artifact and result to disk either way (`stages/_validation.py`, see [Persisted validation
  attempts](#persisted-validation-attempts) below). Unconditional, unlike `docs_stage`'s own
  opt-in mock: there's no real SWArch-driven PIM extraction to fall back to yet, so it always
  returns this same real metamodel, no toggle, and ignores its input context (a correction has
  nothing to act on against fixed content). This placeholder name is deliberately *not*
  `pim_agent`: that name belongs to the real, separate [`ai/pim_agent/`](../pim_agent) service —
  its callers today are `serialization_agent` (its own concept-labeling) and `psm_agent` (concept
  grounding on the generation path), neither of them the `pim` stage here.
- **`stages/psm/agent.py`**, **`atl/agent.py`**, **`acceleo/agent.py`** are each a thin proxy to a
  real, separate LLM-generation service of the same name
  ([`ai/psm_agent`](../psm_agent), [`ai/atl_agent`](../atl_agent), [`ai/acceleo_agent`](../acceleo_agent)) —
  see each service's own README for what its real `POST /generate` (or, for `psm`, `POST /psm`'s
  own generation-vs-knowledge-mode routing) actually does. Unlike `pim`'s fixed metamodel above,
  all three read their real input context (`psm` needs `context["pim_output"]`, no fallback —
  there's no reasonable stand-in PIM artifact for a caller that skips straight to `psm`; `atl`
  needs `context["pim_output"]`/`context["psm_output"]`; `acceleo` needs `context["psm_output"]`/the
  labeled platform docs) and their own recorded constraints, forwarding all of it to that stage's
  own real service via `clients/{psm,atl,acceleo}_agent_client.py`. Each persists its own artifact
  and result to disk via `stages/_validation.py`, but deliberately does not call
  `raise_if_invalid()` when its own service's real regenerate loop still ends invalid after
  exhausting every round — see each stage's own module docstring for why, and
  [Persisted validation attempts](#persisted-validation-attempts) below.
- **`stages/generation/agent.py`** actually runs this run's own real, generated ATL
  transformation and Acceleo template against a real PIM model instance, via the real, separate
  [`ai/execution_agent`](../execution_agent) service (`clients/execution_agent_client.py`), to
  produce the real generated CI/CD configuration, no LLM call of its own. Reads
  `context["atl_output"]`/`context["acceleo_output"]`/`context["psm_output"]`, no fallback for
  any of them — see the module's own docstring for why. Raises on a real execution failure
  instead of swallowing it: unlike `atl_stage`/`acceleo_stage`, this stage has no retry loop or
  attempt-persistence of its own to protect. `stages/generation/checks.py` then checks every
  generated file with `validator-agent`'s `POST /validate/pipeline`, passing the run's schema
  (`context["schema_url"]`, fetched here whether or not docs added it, and whole). A run with no
  schema, unless it is a mock run, gets the best match `retrieval` finds for its platform
  description and documentation URL that can be fetched, so leaving the schema out does not turn
  the check off. The result is `validation` in `call_completed`'s data, with the schema's SHA-256, since the file at
  a URL can change between runs. Failed checks do not fail the stage, and neither does a validator
  that cannot be reached (that file gets a failed "could be checked" entry): a person reviews the
  files either way.
- **`stages/_validation.py`** — `persist_attempt()`, which `pim`/`psm`/`atl`/`acceleo` all share,
  and `raise_if_invalid()`, which only `pim`/`atl`/`acceleo` call unconditionally — `psm`'s own
  generation-mode failure deliberately stays a normal completed result instead (see
  [Persisted validation attempts](#persisted-validation-attempts)).
- **`stages/<stage>/__init__.py`** — imports that folder's own `agent.py` (and, for `docs`,
  `actions.py`) submodule so `stages/__init__.py` can reach it by dotted attribute access.
  Imports the MODULE, not a same-named function from within it: a same-named
  `from stages.docs.agent import docs_stage` here would permanently shadow the submodule
  attribute with the function for every later importer (see `stages/__init__.py`'s own
  docstring for the full explanation of that real Python footgun).

**One folder per stage, not a shared module, so replacing a placeholder with a real agent, or
adding that stage's own extra chat tool, is a self-contained change**: `stages/docs/` already
went through the placeholder-to-real transition once (it used to be a function alongside the
placeholders, split into its own file when it went real, then into its own folder once it grew
`actions.py`). When another stage gets a real MDE implementation, the only changes are: rewrite
that one folder's `agent.py`, keep its function name and signature the same, done — nothing
elsewhere in `cicd_platform_builder` needs to change, since `pipeline.py` only ever reads
`stages.stage_agents[stage]`, never a specific stage's own module. This isn't speculative
infrastructure: every one of the seven stages is real today — `pim` runs a real validator-agent
call against its own real, fixed metamodel content, `psm`/`atl`/`acceleo` are each a real proxy
to their own real LLM-generation service, `generation` runs the real ATL/Acceleo execution the
prior two stages' output produced — this is just where the code for each one lives, shaped so the
next stage that grows its own extra tool (matching `docs`'s own `actions.py`) is a new sibling
file, not a restructuring.

- **`docs_stage(context)`** — reads `context["seed_url"]`, which a run with `crawl` false or `mock`
  can do without. Calls
  `clients.retrieval_client.fetch_documentation()`, and raises if the crawl found essentially
  nothing useful (confidence below `_DOCS_MIN_CONFIDENCE`, or zero pages fetched successfully).
  Corrections fold into retrieval's own `hint` parameter directly. Short-circuits to canned
  output, skipping retrieval entirely, when either the process-wide `ORCHESTRATOR_STUB_DOCS` env
  var is set or the caller passed `context["mock"]` (the per-run "Mock" checkbox on the
  Start/Retry form) — real crawls are slow enough during local dev that a permanent env var is
  too blunt, this is opt-in per run instead. Not the same thing as `stages/docs/actions.py`'s own
  `extend_with_page()` despite both wrapping retrieval calls — see
  [The docs stage's extra action](#the-docs-stages-extra-action-stagesdocsactionspy) below for
  exactly how and why they differ.
- **`serialization_stage(context)`** — reads `context["docs_output"]` and forwards it to the real
  `serialization_agent` service's `POST /serialize` via `clients/serialization_agent_client.py`. The
  run's model is not forwarded, since the stage calls none. No constraints support today: this stage
  has no correction-taking parameter of its own to fold one into.
- **`pim_stage(context)`** — ignores its input context (fixed content has nothing to prefer/fall
  back between). Returns MDDOAI's own real, fixed PIM metamodel content, read off
  `PIM_METAMODEL_PATH`, after validating it for real via `validator_agent_client.validate_ecore()`.
- **`psm_stage(context)`** — reads `context["pim_output"]` (no fallback), `context["docs_output"]`
  (falling back to `context["platform_description"]`), and its own recorded constraints, and
  forwards them all to `psm_agent_client.run_psm()`, which routes to a real generation call (a
  new platform) or a real comparison call (an existing one) — see [`ai/psm_agent`](../psm_agent)
  for what that actually does. Returns `(artifact, extra)`, where `extra` carries the routing
  mode and, on the generation path, the real validation/round-count data — see
  [ai/CLAUDE.md](../CLAUDE.md)'s note on `run_stage()`'s tuple return for why this stage alone
  needs it. Reserves its own attempt directory first, the same as `atl_stage`/`acceleo_stage`
  below, and forwards its own stage name and that attempt's name to `run_psm()` too: on the
  generation path, `psm_agent`'s own real generate-validate-retry loop carries those two values
  through unchanged into its own validator-agent call, once per regeneration round, so every
  round's real compiled Ecore classes are kept by `validator_agent` under that one stage and
  attempt, not scattered under the run.
- **`atl_stage(context)`** — reads `context["pim_output"]`/`context["psm_output"]` (no fallback
  for either) and its own recorded constraints, forwarding them to `atl_agent_client.run_atl()`,
  which runs a real generate-validate-retry loop against `atl_agent`'s own real `/generate`
  capability, forwarding `run_id` so `validator_agent` keeps the real compiled `.asm` bytecode
  that call produces scoped under this run, in its own folder. Returns `(artifact, extra)`, the
  same shape `psm_stage` does and for the same reason.
- **`acceleo_stage(context)`** — reads `context["psm_output"]` (no fallback) and the labeled
  platform docs (preferring `context["serialization_output"]`, then `context["docs_output"]`, then
  `context["platform_description"]`), forwarding them to `acceleo_agent_client.run_acceleo()`,
  which runs the same shape of real generate-validate-retry loop `atl_stage` does, against
  `acceleo_agent`'s own real `/generate` capability, forwarding `run_id` the same way `atl_stage`
  does for the real compiled `.emtl` module that call produces. Returns `(artifact, extra)` too.
- **`gen_stage(context)`** — reads `context["atl_output"]`, `context["acceleo_output"]`, and
  `context["psm_output"]` (no fallback for any of the three), plus a real, rich sample PIM model
  instance read directly off disk. Runs this run's own real, generated ATL transformation and
  Acceleo template against that PIM instance for real, via `execution_agent_client`, to produce
  the real generated CI/CD configuration, no LLM call of its own. Raises on a real execution
  failure rather than swallowing it: unlike `atl_stage`/`acceleo_stage`, this stage has no retry
  loop or attempt-persistence of its own to protect.

### Kept attempts and runs

`pim_stage`/`psm_stage`/`atl_stage`/`acceleo_stage`/`gen_stage` each keep their own artifact and
validation result in the journal before returning (or, for `pim`/`atl`/`acceleo`, before raising): a
failed attempt is exactly the record this exists to keep, not something to skip on failure. For
`pim`/`atl`/`acceleo` that result comes from a direct `validator-agent` call; for `psm` it comes
from `psm_agent`'s own response (real `validator-agent` output on the generation path, a
trivial always-valid record on the knowledge/comparison path, since there's nothing to validate
against an existing `.ecore`). `stages/_validation.py` calls `clients/journal_client.py` and
keeps no files itself:

- **`persist_attempt(run_id, stage, filename, content, result, attempt=None, prompt=None,
  prompt_version=None, extra_files=None)`** records the attempt, before the caller decides
  pass/fail, and the journal adds it to the run's manifest. It never overwrites a prior attempt.
  `attempt` is the one the caller reserved (below). Omitted, it reserves its own. `prompt` and
  `prompt_version`, when given, record the prompt that produced the attempt. `psm`, `atl` and
  `acceleo` pass them, since each has a prompt resolved from config. `pim` omits them. `extra_files`
  are other files the try produced, by path inside the attempt: the generation stage passes its
  intermediate PSM instance and each generated file, whose names can carry a subfolder.
- **`reserve_attempt(run_id, stage)`** claims the next attempt number of the stage in the run, in the
  journal, and returns an `Attempt(run_id, stage, name)`. It is public so `atl_stage`,
  `acceleo_stage` and `psm_stage` can reserve before calling out: `atl_stage` and `acceleo_stage`
  call `validator_agent_client`, and `psm_stage` calls `psm_agent_client.run_psm()`, whose
  generation code calls validator-agent. That call writes the real compiled output (`.asm`,
  `.emtl`, Ecore classes), and `validator_agent` needs the stage name and the attempt's name to
  scope it in its own folder. Without the stage, two stages' attempts with the same number
  would collide. See [validator_agent's own README](../validator_agent/README.md#setup).
- **`reserved_attempt(run_id, stage)`** is a context manager for exactly that pattern: reserve, make
  a fallible downstream call, then `persist_attempt()`. If the call raises before the attempt was
  recorded (a `validator-agent` timeout or restart, a network blip), the journal releases the
  reservation, so the failure leaves no stray attempt and does not push the next real attempt
  to the next number. A recorded attempt is kept. If the journal cannot release it, that is logged
  and the error being raised is not hidden. Yields `None` when there is no `run_id`.
- **`raise_if_invalid(stage, result)`** turns a `result["valid"] is False` into a real raised
  `RuntimeError` carrying the real `issues`, the same `call_failed` reporting path every stage
  already goes through (see [Reporting a stage result](#reporting-a-stage-result) below). It is never
  called for an infra failure, which `validator_agent_client` itself already raises before
  `persist_attempt` runs.

`routes/attempts.py` reads attempts back through the journal. An unknown run or attempt is the journal's
own `404`, which the app's `AgentServiceError` handler passes on.

**Runs.** `run_store.py` keeps each run in the journal as a history: the run's events are the history's
events, and the rest of the run, such as the stage it is at, is its state. `clients/journal_client.py`'s
`HistoryClient` sends only what the journal does not have, which is the events recorded since the last
save and the state fields that changed. When the service starts it loads every run, and the one with the
latest activity becomes the current run. A stage that was running when the service stopped comes back as
failed, and can be retried. A history that is not a saved run is skipped with a log line. If the journal
cannot be reached, that is logged once and the run goes on in memory. The next save that gets through
sends everything since the last one that did. The service needs no folder setting for any of this: it
mounts no run folder, and `JOURNAL_URL` says where the journal is.

**Concurrent mutating requests.** Every mutating endpoint keeps a fast-path `if run.busy` check
(a double-click, a client retry, the orchestrator and a human both acting could otherwise both
pass it and both start a stage against the same run, racing on `last_output` / `last_context` /
`current_stage_index`), but that check alone isn't atomic. `IntegrationRun.claim_busy()` is the
real atomic check-and-set, under a lock: the loser gets a `BusyError`, which the handler turns
into the same `409`, with no state half-changed. `run_stage_async()` (the one path `/start`,
`/rerun`, and `/stage/run` all start a stage through) and `/docs/extend` both call it directly.
`/review` claims it for every outcome, not just one that starts a stage: two near-simultaneous
reviews of the same stage (a double-click, a client retry) must not both mutate state, so a
rejection recorded twice doesn't double the correction, and approving the final stage twice
doesn't double-advance past it, even though neither one spawns a thread on its own. It's claimed
before `record_review()` mutates anything, so an approval can never record-and-advance and then
fail to start, and released again once `record_review()` returns unless that outcome started a
stage, in which case the background worker releases it when the stage finishes.

`reset_pipeline()`/`resume_run()` (`/reset`, `/resume/{run_id}`, and `start_pipeline()`'s own
reset-when-not-blank branch) claim and immediately release busy on the run being replaced before
swapping `runs._default`, the same atomic backstop applied to reassigning which run is current
rather than to starting a stage. Without it, a run claimed busy by another request in the gap
between the route's own pre-flight check and the swap would be silently orphaned mid-execution,
with nothing pointing at it as current anymore. `start_pipeline()` claims busy on the current run
before deciding whether to reuse it or reset it, not just before starting the stage: `busy` flips
true (inside a concurrent `claim_busy()` elsewhere) strictly before that caller's first event is
ever recorded, so reading `events` to make that decision without claiming busy first could still
mistake an already-claimed run for a blank slate.

### Reporting a stage result

No new reporting path for pass/fail: a stage agent that returns normally becomes a
`call_completed` event; one that raises (`docs_stage`'s own crawl failure, or
`raise_if_invalid()` above) becomes a `call_failed` event carrying `str(e)` — orchestrator
already narrates either generically from `GET /events`, with no per-stage special-casing to
update when a placeholder's own failure mode changes shape.

If a stage was previously rejected with a correction, that correction is appended to the
agent's input automatically, so a rerun of the stage takes the human's feedback into account.

A brand-new crawl with different parameters (a different `hint`, excluding known-bad pages, a
narrower/wider crawl) also goes through the normal rerun mechanism, `POST /rerun/docs` (the
`rerun_stage` tool's real target — see `ai/orchestrator/tools/pipeline_control.py`), which
already accepts the docs stage's real structured overrides (`hint`, `exclude_urls`, `max_pages`,
`max_depth`, `force_refresh`, `schema_url`, `schema_in_docs`, `crawl`). That replaces the docs stage's
whole output with a fresh crawl. `schema_url` stays in the run's context, so generation checks
against the new schema too.

### The docs stage's extra action (`stages/docs/actions.py`)

`stages/docs/actions.py`'s `extend_with_page()` is **not** a stage agent — it's not looked up
from the `stage_agents` dict or called by `run_stage()`. It's the real target behind
`POST /docs/extend` (`routes/docs.py`), which orchestrator exposes as an LLM-callable tool
(`add_page_to_docs`, offered only while `docs` is the pending stage — see
`ai/orchestrator/tools/docs.py`) so a chat message can add one specific known page to the docs
stage's current pending output, for when the crawl mostly succeeded but missed one page whose
URL is already known, without redoing the whole crawl.

It wraps the same underlying `clients/retrieval_client.fetch_page()` call, but with a genuinely
different contract from `docs_stage()`'s own crawl, not a naming accident:

| | `stages/docs/agent.py`'s `docs_stage()` | `stages/docs/actions.py`'s `extend_with_page()` |
|---|---|---|
| Called by | `run_stage()`, as part of actually running the docs stage | An LLM tool call or a direct `POST /docs/extend`, any time docs is pending |
| Effect | REPLACES `last_output` with a fresh crawl's full formatted content | APPENDS one page's real content onto whatever `last_output` already has |
| On a failed fetch | Raises — a human should never review a near-empty stage result | Raises too, but doesn't append anything — the existing output is untouched |
| Valid when | Docs is the current stage (dispatched by `run_stage()`, which already only runs the current stage) | Only while docs is still the current, not-yet-approved pending stage — raises `ValueError` otherwise, since there'd be no reviewable output to extend, or it would silently corrupt an already-approved run |

Because `docs_stage()` needs the crawl's raw content to build its own formatted output and
`extend_with_page()` needs the same for the one page it's adding, both do real, meaningful work
with the fetch result — the real difference is *replace* versus *append*, not one being a
lesser echo of the other. Retroactively amending an *already-approved* docs output once later
stages have run is real, bigger future work (it would need to cascade re-runs downstream), not
attempted here.

Nothing here is duplicated between `cicd_platform_builder` and `orchestrator`: the real logic (the
retrieval call, appending to `last_output`, recording the event) lives here, in exactly one
place. `orchestrator`'s side
([`clients/cicd_platform_builder_client.py`](../clients/cicd_platform_builder_client.py)) is a pure
HTTP POST wrapper with no business logic of its own; `orchestrator/tools/docs.py` only adds the
LLM-facing schema (name/description/parameters), a different kind of thing (chat-layer metadata,
not a second implementation).

### The event log: every real action becomes a real, persisted event

Every `IntegrationRun` instance holds its own `EventLog` (`event_log.py`, exposed as the
`events: list[dict]` property), an ordered, append-only log of everything real that's happened
to this run: `call_started`/`call_completed`/`call_failed` (a stage running),
`review_approved`/`review_rejected` (a human's decision), `constraint_added` (a correction
recorded), and `documentation_extended` (the docs stage's extra add-a-page action). Neither
`EventLog` nor `IntegrationRun.record_event()` (a thin delegate to it) has any concept of
narration — recording just appends the raw fact and returns it. Turning that into a
human-readable comment is `ai/orchestrator/chat_log.py`'s job, done by polling `GET /events`,
never by this module calling out to anything.

`run_stage_async(context)` is the one way a stage ever starts running: it claims the run busy
(`claim_busy()`, raising `BusyError` if a stage is already in flight), spawns a real background
thread that records `call_started`, runs the stage, records `call_completed`/`call_failed` and
releases the claim, and returns immediately (see the
[Persisted validation attempts](#persisted-validation-attempts) section above for the full
atomic-claim picture, including `/review`'s own claim and `/reset`/`/resume`'s). `/review`,
`/rerun`, `/start`, `/reset`, `/resume`, `/stage/run`, and `/docs/extend` all keep a fast-path
`if busy` check and return `409` when a stage is genuinely still running — a guard against a double-click,
not a task queue.

### The human review loop

Progress through `STAGES` is tracked by an `IntegrationRun` instance
(`current_stage_index`, `constraints`, `last_context`, `last_output`, `last_completed_stage`,
`events`, `busy`); a module-level default instance in `runs.py` (reached via `runs.current()`)
backs the REST API.

1. **`run_stage(context)`** — looks up the current stage's agent, calls it, and returns
   `{"stage": ..., "output": ...}`. It clears `last_completed_stage` when the attempt starts and
   sets it to this stage only on success. `/review`'s approval path checks that field and
   refuses to approve a stage whose last real attempt failed or is still running. So a failure
   can never silently forward stale output onward: neither the previous stage's output under the
   failed stage's own name, nor this stage's own earlier output after a retry of it failed.
   Doesn't advance the pipeline; the current stage stays pending until a human reviews it.
2. A human reviews the stage's `output` (via `POST /review/{stage_id}`, below) — optionally
   after adding one more known page via `POST /docs/extend` first, on the docs stage.
3. **Approve** → `record_review()` advances `current_stage_index` and, if there's a next stage,
   returns `{"status": "advanced", "stage": ..., "context": ...}` with that stage's context
   built from `last_context` plus `{stage_id}_output: last_output`, without running it.
   `review()` wraps `record_review()` and, on `"advanced"`, either immediately calls
   `run_stage_async()` on that context (returning `{"status": "started", ...}`), or, if the new
   current stage is in `_REQUIRES_MANUAL_START`, stores the context and returns
   `{"status": "advanced_pending", "stage": ...}` without running it — see [The manual-start
   pause](#the-manual-start-pause-psm-atl-acceleo) below. If `generation` was just
   approved, both return `{"status": "complete"}`.
4. **Reject** → `add_constraint(stage, correction)` records the correction; the same stage
   stays current and must be rerun via `POST /rerun/{stage_id}`, which reads the live
   `constraints` dict fresh, so the just-added correction is folded in automatically.

### The manual-start pause (psm, atl, acceleo)

A stage with a real, UI-editable prompt constraints (`_REQUIRES_MANUAL_START` in `pipeline.py`,
`{"psm", "atl", "acceleo"}`) does not auto-run the moment a human approves the stage before it —
arriving at one of these leaves it current but not running, `busy` false, so a human gets to
review, and possibly edit, that stage's own prompt constraints (see
[`ai/psm_agent`](../psm_agent)'s/[`ai/atl_agent`](../atl_agent)'s/[`ai/acceleo_agent`](../acceleo_agent)'s
own "Prompt constraints") before its very first real attempt ever fires, not only after seeing a
first result. Named and commented, not derived automatically; extend this one entry at a time as
`generation` gets a real implementation of its own too.

Starting the stage for real is the same `rerun()`/`POST /rerun/{stage_id}` mechanism a normal
retry already uses, called with no overrides — the "Generate" button on a pending manual-start
stage's initial screen and the "Retry" button after a result both wire to this one endpoint, no
separate backend action exists for "start for the first time" versus "run again."

`rerun()`'s own override guard (`_STAGE_OVERRIDE_KEYS`, also in `pipeline.py`) is a separate,
related concept: a mapping from each stage to the exact real override keys its own stage agent
recognizes. `docs` wraps a real API (retrieval's `/fetch`) with several typed parameters; `psm`,
`atl`, and `acceleo` each recognize one, `mock` (each stage's own `context.get("mock")`, forwarded
to that stage's own real generate() call — see each service's own `POST /generate` docs for
exactly what it skips and what it still runs for real). A stage absent from the mapping rejects
any override outright, and any stage rejects a key it doesn't itself recognize (a docs-shaped
override sent while `psm` is current, say) — extend the mapping, with the new stage's own real
override shape, the same way `psm`'s was, don't just delete the guard.

## API endpoints

The service starts at `http://localhost:8050`.

### `routes/core.py` — generic, stage-agnostic

| Endpoint | Notes |
|---|---|
| `GET /events?since_index=&run_id=` | Raw events (no narration) from `since_index` on, for the current run or a specific past one. Includes `run_id`, so orchestrator can key its own chat log by it, `offset` (where the events returned start) and `total` (how many events the run has), so a poller asks only for what it has not seen. |
| `GET /status` | Cheap `{current_stage, busy, model, run_id, is_current}`, no events array. |
| `GET /stages` | Static `{stages: [...], descriptions: {...}}`, orchestrator's real source for its system prompt and tool schemas. |
| `GET /runs` | Every run, newest first, each with `started_at` (when it began, or null when nothing happened on it). |
| `GET /runs/{run_id}/evolution` | How the run went, without its generated files: per stage with an evolution to show, in pipeline order, its `calls` oldest first and its `waiting` corrections, plus `forked_from` (the source run and the stage it was forked at, or null). A call has `attempt_n` (null when it is not known), `outcome` (`valid`, `invalid`, `failed` or `done`), `rounds`, `mock`, `ran_with`, `given`, `learned` and `promoted` (the texts a person made permanent after it). A mock call called no model, so its `rounds` are left out of any comparison. A correction is `text` and `learned` (true for a fix the validator's errors produced). `404` for an unknown run, `502` when the journal cannot be reached for the attempt numbers. |
| `DELETE /runs/{run_id}` | Deletes a past run for good, with the files of its attempts. `404` for an unknown run. `409` for the current run, a busy one, or a run a platform was published from (the journal keeps it, the reason is in `detail`). `502` if the journal is unreachable. |
| `GET /publish` | What `POST /publish` uses when given nothing: `name` (the run's platform description) and `output_filename` (the one file generation produced, or null if it produced several). |
| `POST /publish` | Body: optional `name`, `output_filename`, `version` (`MAJOR.MINOR.PATCH`, the patch after the highest when left out), `run_id`. Publishes the completed run's platform to the journal, records a `platform_published` event, and returns the published `id`, `name`, `version` and `output_filename`. The run is busy while it publishes. `409` if busy, if `run_id` is not the current run, or if the run cannot be published (the reason is in `detail`). `400` if the journal refuses what was sent, such as a version that exists. `502` if it is unreachable. |
| `POST /start` | Resets the pipeline and starts the docs stage. `409` if busy. |
| `POST /reset` | Replaces the current run with a fresh, blank one. `409` if busy. |
| `POST /resume/{run_id}` | Makes a past run current again. `404` unknown run, `409` if busy. |
| `POST /review/{stage_id}` | Records a review decision; approving starts the next stage, or, for a stage in `_REQUIRES_MANUAL_START`, advances without starting it (`{"status": "advanced_pending", ...}` — see [The manual-start pause](#the-manual-start-pause-psm-atl-acceleo)). `400` on stage mismatch or missing correction, `409` if busy. |
| `POST /rerun/{stage_id}` | Reruns the current stage — also the real "Generate" trigger for a stage that's pending a manual start. `400` on stage mismatch, an unsupported stage, or an override key the current stage doesn't recognize; `409` if busy. Accepts each stage's own real structured overrides (`_STAGE_OVERRIDE_KEYS`): docs (`hint`, `exclude_urls`, `max_pages`, `max_depth`, `force_refresh`, `mock`, `schema_url`, `schema_in_docs`, `crawl`), psm (`mock`). |
| `POST /constraint/{stage}` | Records a correction without rerunning — the `add_constraint` tool's real target. |
| `POST /stage/run` | Runs the current stage with new context — the `run_stage` tool's real target. `409` if busy. |
| `POST /model` | Changes the model for the rest of the run. |

### `routes/docs.py` — docs-stage-specific

| Endpoint | Notes |
|---|---|
| `POST /docs/extend` | Fetches one specific page for real and appends it to the docs stage's current pending output — the `add_page_to_docs` tool's real target. `400` if docs isn't the current pending stage, or if the fetch itself failed; `409` if busy. |
| `POST /docs/schemas/find` | The JSON Schemas known for a platform, best first, from retrieval's `POST /schemas/find`: the `find_schema` tool's and the start form's target. Changes nothing, works with or without a run. `400` with retrieval's reason for a request it refuses; `502` when the catalog cannot be searched. |

### `routes/psm.py` — psm-stage-specific

Two different kinds of real HTTP surface: thin pass-throughs to `psm_agent`'s own real
prompt-constraints capability (no run awareness: a prompt-constraints set is editable any time, independent of
any one run), and `promote_constraints`, which IS run-aware.

| Endpoint | Notes |
|---|---|
| `GET /psm/prompt-constraints/{name}` | Proxies `psm_agent`'s own `GET /prompt-constraints/{name}`. |
| `PUT /psm/prompt-constraints/{name}` | Proxies `PUT /prompt-constraints/{name}`. |
| `GET /psm/prompt-constraints/{name}/history` | Proxies the version-history listing. |
| `GET /psm/prompt-constraints/{name}/diff?a=&b=` | Proxies the structural diff between two versions. |
| `POST /psm/prompt-constraints/{name}/restore/{version}` | Proxies restoring a past version - "revert to default" is this same route called with `version=shipped`, not a separate endpoint. |
| `GET /psm/prompt-constraints/{name}/check-references` | Proxies on-demand drift detection against the currently loaded config. |
| `POST /psm/prompt-constraints/{name}/preview` | Proxies the exact text a real call would send the LLM, no real call spent. |
| `POST /psm/prompt-constraints/{name}/learned-constraints` | Proxies adding permanent constraints. |
| `DELETE /psm/prompt-constraints/{name}/learned-constraints` | Proxies removing one. |
| `PUT /psm/prompt-constraints/{name}/learned-constraints/reorder` | Proxies persisting a human reordering of the list - rejects anything but a permutation of the current set. |
| `GET /psm/available-files` | Proxies the real-file picker for a "file" attachment. |
| `POST /psm/promote-constraints` | Promotes the current run's own latest, real, successfully-validated psm result's corrections into `psm_agent`'s permanent config — see `stages/psm/actions.py`'s own docstring for the exact gate. `400` when there's no verified result to promote from; `409` if busy. The run records only the rules that were not already permanent, and records nothing when every one was. |

See [`ai/psm_agent`](../psm_agent)'s own README for what each proxied endpoint actually does —
this router adds no logic beyond the HTTP call itself.

### `routes/attempts.py` — attempt introspection, any stage

| Endpoint | Notes |
|---|---|
| `GET /runs/{run_id}/manifest` | The flat `manifest.json` [Persisted validation attempts](#persisted-validation-attempts) already describes, over HTTP, each entry with what the run's events say about the call that made it (`rounds`, `ran_with`, `given`, `learned`, `promoted`, `mock`) and how that call ended (`outcome`: `valid`, `invalid`, `failed` or `done`), left out for an attempt whose call did not say. `404` for an unknown `run_id`. |
| `GET /runs/{run_id}/{stage}/{attempt}` | One real attempt's persisted artifact, `result.json`, and `prompt.json` (when the stage that produced it is prompt-driven) — the real per-attempt record a UI's "attempts" view reads directly, linked back to the exact config that produced it via `prompt_version`. `404` for an unknown run/stage/attempt. |

`run_id`/`stage`/`attempt` are validated as plain path segments (no `/`, no path traversal) via
`generation_toolkit.attachments.files.validate_path_segment` before touching the filesystem —
these are user-suppliable route parameters into a real directory lookup, the same class of risk a
"file" attachment's own path already has, reusing that package's existing check rather than a
second implementation of it.

## Setup

```bash
pip install -r requirements.txt
```

Every link to another service, and the two PIM files, are required settings with no default: Docker
Compose sets them for the container. Running outside Docker, export each one listed in `.env.example`
first (uvicorn does not read that file), and run the journal first: runs and attempts are kept there.
Without a setting the service stops at start and names it.

## Run

```bash
uvicorn main:app --reload --port 8050
```

Because `main.py` imports its sibling `clients/` package, which lives outside this folder,
`PYTHONPATH` needs to include the parent `ai/` directory too — the same reason
`cicd_platform_builder/Dockerfile` sets `ENV PYTHONPATH=/app/cicd_platform_builder:/app` for the real
deployed container:

```bash
# from ai/cicd_platform_builder/
PYTHONPATH=.. uvicorn main:app --reload --port 8050
```

## Test

```bash
cd cicd_platform_builder
pytest
```

`pytest.ini` sets `pythonpath = . .. tests` (the last entry lets test files nested under
`tests/stages/` still resolve `tests/helpers.py`/`tests/conftest.py`, which pytest's own
per-file rootless import resolution wouldn't otherwise reach). No real network calls by default —
`retrieval_client.httpx`, `validator_agent_client`'s validate functions, and each real
LLM-generation proxy's own client (`psm_agent_client`/`atl_agent_client`/`acceleo_agent_client`/
`execution_agent_client`) are mocked (the real-dependency-gated exception,
`test_mock_validated_stages_real_validator.py`, is listed separately below). `record_event()`
has no reactor concept, so exactly one real call happens per stage transition (the stage agent's
own), never one for narration too — narration lives entirely in `orchestrator/chat_log.py`.
`conftest.py`'s autouse fixture runs the real journal in the test's own process, over folders of that test
alone (`clients/journal_testing.py`), so runs and attempts are kept for real and nothing here touches a
real folder.

- **`tests/test_pipeline.py`** — the state machine: `STAGES`, `validate()`, `IntegrationRun`'s
  `run_stage`/`rerun`/`advance_stage`/`add_constraint`/`review`/`record_review`/`record_event`/
  `run_stage_async`.
- **`tests/test_event_log.py`** — `EventLog`'s own storage contract, independent of
  `IntegrationRun`.
- **`tests/test_runs.py`** — the run registry: run identity/history, `start_pipeline()`,
  `current()`.
- **`tests/test_run_store.py`**: runs kept in the journal and brought back at start.
- **`tests/stages/test_docs_agent.py`** — the real `docs_stage` agent (`stages/docs/agent.py`).
- **`tests/stages/test_docs_actions.py`** — `extend_with_page()`'s real appending behavior and
  event recording, against a real `IntegrationRun` (`stages/docs/actions.py`).
- **`tests/stages/test_serialization_agent.py`** — the `serialization_stage` wrapper
  (`stages/serialization/agent.py`); the real sectioning and labeling logic it calls out to has its
  own tests in `ai/serialization_agent/tests/test_serialization_agent.py`.
- **`tests/stages/test_generation_stage.py`** — the real (non-placeholder) `gen_stage` agent
  (`stages/generation/agent.py`): it calls `execution_agent_client.execute_atl_from_pim()` then
  `execute_acceleo()` with the real context and PIM sample instance, joins more than one generated
  file by name, and raises a clear error when the given ATL source has no real output model name.
  Also the check of the generated files (`stages/generation/checks.py`): with the run's schema, one
  looked up for the platform (the next match when one cannot be fetched, none for a mock run), none
  found, a schema that cannot be fetched or looked up, and failed checks that still complete the
  stage.
- **`tests/stages/test_docs_schema_fit.py`** — `stages/docs/schema_fit.py`: a schema within the
  limit is unchanged, a longer one loses its largest named parts first and only as many as it
  takes, and one that cannot fit gives none.
- **`tests/stages/test_mock_validated_stages.py`** — `pim`'s own real, fixed metamodel content +
  validation + persistence, `validator_agent_client` mocked. `psm`/`atl`/`acceleo` aren't part of
  this file: each is a real proxy to its own real service, not fixed content — see
  `tests/stages/test_psm_stage.py`/`test_atl_stage.py`/`test_acceleo_stage.py` instead.
- **`tests/stages/test_mock_chain_real_engines.py`** — the mock chain (`generation_toolkit`'s
  `mock_chain`) through the real `validator-agent` and `execution-agent`: each artifact compiles, and
  the chain runs on the sample PIM the generation stage uses and writes its file. Auto-skips when
  either isn't reachable.
- **`tests/stages/test_mock_validated_stages_real_validator.py`** — the real end-to-end
  exception for `pim`: no mocking of `validator_agent_client`, a real HTTP call to a real running
  `validator-agent`. Auto-skips when it isn't reachable (`docker compose up validator-agent`, or
  directly via `uvicorn` against a built `main/` distribution — see
  [`ai/validator_agent/README.md`](../validator_agent/README.md)).
- **`tests/stages/test_psm_stage.py`** — the real `psm_stage` agent (`stages/psm/agent.py`) as a
  thin proxy: `psm_agent_client.run_psm()` mocked, asserting the `(artifact, extra)` tuple shape,
  the input-context precedence (`pim_output` over `docs_output` over `platform_description`,
  preserving the placeholder agent's own already-tested precedence), that constraints/model are
  forwarded, and that it reserves its own attempt directory and forwards its own stage name plus
  that attempt's name the same way `atl_stage`/`acceleo_stage` do (an attempt reserved in the journal, not
  just a mocked call, and the second reserved attempt name on a retry). The real generation/comparison logic itself
  has its own tests in `ai/psm_agent/tests/`.
- **`tests/stages/test_validation.py`**: `stages/_validation.py`'s own contract against the real journal:
  `persist_attempt()`, `reserve_attempt()` and `reserved_attempt()` (including release on failure), the
  manifest, and `raise_if_invalid()`, independent of any one stage.
- **`tests/stages/test_stages_registry.py`** — `stages/__init__.py`'s own `stage_agents`/
  `STAGE_DESCRIPTIONS` assembly.

`tests/routes/` doesn't exist yet — `main.py`'s own endpoints (`routes/core.py`, `routes/docs.py`)
have no dedicated test file in this service's own suite today, a real, pre-existing gap (they're
only indirectly exercised via `orchestrator/tests/test_main.py`'s real in-process ASGI calls).
When that coverage gets written, it belongs there, mirroring `routes/`'s own layout.
