# orchestrator

The chat and REST gateway for MDDOAI: the one thing `ui-host` talks to, and the only place LLM
tool-calling and narration live. It has no knowledge of the pipeline's own state machine at
all — starting a stage, reviewing it, adding a constraint, or adding a page to the docs stage's
output are all real HTTP calls to [`ai/cicd_platform_builder/`](../cicd_platform_builder) (see
[`clients/cicd_platform_builder_client.py`](../clients/cicd_platform_builder_client.py)), never a
Python import. A human clicking a button and an LLM calling a tool end up making the exact same
HTTP call to `cicd_platform_builder`; the only thing this service adds on top is turning
`cicd_platform_builder`'s raw, structured facts into a running chat conversation.

Every real fact `cicd_platform_builder` records (a stage starting/completing/failing, a review
decision, a page added to the docs stage's output) gets a short narrated comment from "the Orchestrator"
automatically, the next time something polls `GET /events` - except `constraint_added` (see
[The chat log](#the-chat-log-chat_logpy) below for why). That same reply mechanism,
`react_to_event()`, is also what powers `POST /message`: a free-form human message is handled by
the exact same function, just with a set of real tools attached, so it can decide to act instead
of only commenting. See [The reply mechanism](#the-reply-mechanism-react_to_event--accept_message)
below.

For MVP, every stage transition is human-driven: a client calls `POST /start`, then reviews
each stage's output via `POST /review/{stage_id}` (approve or reject with a correction), or asks
for a stage to be redone via `POST /rerun/{stage_id}`. `POST /message`'s tool-calling path exists
and is fully tested, but isn't part of that primary flow yet, it's the intended upgrade path for
the Orchestrator to eventually drive the pipeline autonomously.

## Module layout

- **`main.py`** — every real FastAPI route this service exposes (see [API
  endpoints](#api-endpoints-mainpy) below), one flat file, not split into a `routes/` package the
  way `cicd_platform_builder` is: that split is `cicd_platform_builder`'s own real, established
  convention (a genuinely large, many-stage surface), not one this service has adopted. Every
  endpoint is a thin forwarding call to `clients/cicd_platform_builder_client.py` or
  `clients/ai_layer_client.py`, plus one registered exception handler
  (`CicdPlatformBuilderError`) that reconstructs `cicd_platform_builder`'s own real status code and
  message — there's no validation logic duplicated here, `cicd_platform_builder` is the one place
  that enforces busy guards and stage staleness checks, since a check made in this process
  before a mutating call to a different one would be a real race, not just a relocation. The
  prompt-constraints endpoints under `/psm/...`, `/atl/...`, and `/acceleo/...`, and the run/attempt
  ones under `/runs/...`, live here too, each just a one-line proxy into the matching function on
  `clients/cicd_platform_builder_client.py` — see [`ai/cicd_platform_builder`](../cicd_platform_builder)'s
  own README for what each proxied endpoint actually does.
- **`assistant.py`** — the one reply mechanism: `react_to_event()` (narration) and
  `accept_message()` (a human's free-form message, the tools-enabled path through the same
  function).
- **`chat_log.py`** — this run's chat transcript: mirrors `cicd_platform_builder`'s raw events in
  immediately, narrates them in the background, and holds `accept_message()`'s own turns. See
  [The chat log](#the-chat-log-chat_logpy) below.
- **`run_removal.py`**: deletes a past run. The runner removes the run and its files first, and only then does the run's chat go, so a run that is refused keeps its chat. The `DELETE /runs` route and the `delete_run` tool both go through it.
- **`chat_store.py`**: keeps each run's chat in the journal, so a restart repeats no narration.
- **`event_summarization.py`** — `summarize_for_reaction()`/`summarize_history()`: truncating
  long event fields before they're fed into an LLM prompt. Its own module, not part of
  `chat_log.py`, because both `chat_log.py`'s own narration and `assistant.py`'s `accept_message()`
  need the identical truncation, and neither one owns "how we build a prompt from event history"
  more than the other.
- **`system_prompt.py`** — the Orchestrator's system prompt template.
- **`tools/`** — the declared LLM tools, grouped by what they operate on:
  `pipeline_control.py` (generic, stage-agnostic tools) and `docs.py` (docs-stage-specific
  tools), aggregated by `tools/__init__.py`'s `get_tools()`. Split into a package, not one flat
  file: these are already two distinct, real groups today, mirrored on `cicd_platform_builder`'s
  own side by `stages/<stage>/actions.py` and `routes/<stage>.py` (see
  [ai/CLAUDE.md](../CLAUDE.md) for the full step-by-step recipe for adding a new one). A future
  agent with its own real tools (e.g. a validation agent, once a validation service's
  already-real endpoints get wired in) adds one new sibling module here, not a growing edit to
  an existing one.
- **`tool_calling.py`** — a small, generic, reusable tool-calling engine with zero knowledge of
  MDDOAI, pipelines, or stages, it would work unchanged in a different project. Stays nested
  here rather than becoming its own top-level package: its only real callers (`assistant.py`,
  `tools/pipeline_control.py`) already live inside this same service.

```
main.py ──imports──> assistant.py, chat_log.py, clients.ai_layer_client, clients.cicd_platform_builder_client
assistant.py ──imports──> chat_log.py, event_summarization.py, system_prompt.py, tools, tool_calling.py, clients.ai_layer_client, clients.cicd_platform_builder_client
chat_log.py ──imports──> event_summarization.py, clients.cicd_platform_builder_client
event_summarization.py                                    (imports none of the above)
system_prompt.py ──imports──> tools                       (stage_metadata(), lazily cached)
tools/__init__.py ──imports──> tools.pipeline_control, tools.docs, clients.cicd_platform_builder_client
tools/pipeline_control.py, tools/docs.py ──imports──> tool_calling.py, clients.cicd_platform_builder_client
tools/platforms.py ──imports──> tool_calling.py, clients.journal_client
tool_calling.py                                            (imports none of the above)
```

No import at all, in this production module graph, on `ai/cicd_platform_builder`'s Python internals,
`ai/clients/retrieval_client.py`, or `ai/serialization_agent` — those all moved into
`cicd_platform_builder`'s own container when it became a separate service (see
`cicd_platform_builder/README.md`'s own module layout). The one exception is
`tests/test_main.py`'s own test-isolation fixture, which does import `cicd_platform_builder`
directly to reset its run registry between tests — see [Test](#test) below for why that's a
test-only convenience, not a production dependency.

## The reply mechanism (`react_to_event()` / `accept_message()`)

There's one reply function, not a separate "narrator" and "judge": `assistant.react_to_event(event,
history, use_tools=False)`. With no tools it can only comment on what happened (what
`chat_log.py` calls automatically for every new raw event it notices from `cicd_platform_builder`);
given tools, it can also decide to act (what `accept_message()` calls for a human's free-form
message). Giving it tools is the *only* difference between narrating and acting, same function,
same system prompt, same dispatch code.

The system prompt (`system_prompt.py`) and the tools (`tools/`) aren't hardcoded inside
`assistant.py`/`tool_calling.py`: adding a new ability means adding one `tool_calling.Tool(...)`
entry, referencing a real function (usually an `cicd_platform_builder_client` function directly),
nothing else changes. A `Tool` bundles its schema and its real implementation as a single
object, so there's no separate config file and implementation dict that could drift apart.

A tool's optional `stages` key restricts when it's offered, only while the pipeline's current
stage is in that list. The pipeline-control tools have no `stages` key, available regardless of
stage. The docs-specific one is scoped to `stages: [docs]`, wrapping `cicd_platform_builder`'s own
`/docs/extend` endpoint, which in turn wraps `retrieval`'s real single-page fetch capability:

- **`run_stage(context)`** — start the current stage running (in the background) with new input.
- **`rerun_stage(seed_url=None, hint=None, exclude_urls=None, max_pages=None, max_depth=None, force_refresh=None, mock=None, schema_url=None, schema_in_docs=None, crawl=None)`**
  — redo the current stage, reusing its last context plus any constraints. Its schema takes no
  `stage_id` at all, but `cicd_platform_builder`'s real `POST /rerun/{stage_id}` needs one in its
  path, so this is one of the two tools with a real local wrapper (`tools/pipeline_control.py`'s
  `_rerun_stage_tool`, `start_pipeline`'s own `_start_pipeline_tool` below is the other): it
  reads the current stage fresh via `GET /status` first, the same real check a direct REST
  caller's `stage_id` gets validated against, then forwards only the override fields the LLM
  actually supplied. The optional parameters are real, structured docs-stage overrides the REST
  endpoint has always accepted (this schema just exposes them to the LLM too, so a
  chat-triggered rerun has the same real steering ability a direct REST/manual caller already
  had) — `cicd_platform_builder` rejects them with a real error on any stage but
  `docs`, surfaced as this call's own `"result": {"error": ...}`. This REPLACES the docs stage's
  whole current output with a fresh crawl; it does not add to what's already there.
- **`stage_result(stage_id, approved, correction=None)`** — record a review decision; approving
  advances the pipeline and starts the next stage immediately, same as `POST /review` does.
- **`add_constraint(stage, constraint)`** — record a correction without rerunning yet.
- **`start_pipeline(platform_description, seed_url="", model=None, hint=None, exclude_urls=None, max_pages=None, max_depth=None, force_refresh=None, mock=None, schema_url=None, schema_in_docs=None, crawl=None)`**
  — reset the pipeline and start the `docs` stage fresh for a *different* platform. The optional
  parameters steer the very first real crawl the same way `rerun_stage`'s own do for a later
  one (including `mock`, for a fast canned run with no real crawl) — real REST fields
  `POST /start` has always accepted, assembled from the tool's own flat arguments by
  `tools/pipeline_control.py`'s `_start_pipeline_tool` wrapper, the same pattern
  `_rerun_stage_tool` uses. `schema_url` is the platform's JSON Schema: generation checks every
  file against it, or, without one, against the best one it finds for the platform. Docs adds it
  to the documentation only when `schema_in_docs` is true, cut down to fit when it is too
  long. With `crawl` false there is no crawl: the schema alone is the
  documentation, and `seed_url` is not needed.
- **`find_schema(platform_name, documentation_url=None)`** (`tools/docs.py`, any stage): the JSON
  Schemas known for a platform, best first, the platform's own before SchemaStore's, for
  `start_pipeline`'s or `rerun_stage`'s `schema_url`. The same lookup as `POST /schemas/find`.
  Changes nothing.
- **`publish_platform(name=None, output_filename=None, version=None)`**: publishes the completed
  run's platform, the same action as `POST /publish`. The first two default as `GET /publish`
  describes, and `version` (`MAJOR.MINOR.PATCH`) defaults to the patch after the platform's highest.
- **`list_platforms()`** and **`purge_platform(platform_id, version=None)`** (`tools/platforms.py`, any
  stage): list the published platforms with their versions, and permanently remove one version of a
  published platform or all of them. Purging calls the journal, as `DELETE /platforms` does. A platform
  that came with the stack is refused, and the model is told to purge only when the human clearly asked.
- **`list_runs()`** and **`delete_run(run_id)`** (`tools/runs.py`, any stage): list the runs there have
  been, and delete a past one for good, the same action as `DELETE /runs/{run_id}`. The current run and a
  run a platform was published from are refused, and the model is told to delete only when the human
  clearly asked for that run.
- **`add_page_to_docs(url, force_refresh=False)`** (`docs` only) — fetch one specific page the
  human already knows the URL of, and APPEND its real content onto the docs stage's current
  pending output, for when the crawl mostly succeeded but missed one known page. Does not
  replace or redo the crawl (use `rerun_stage` for that); only valid while docs is still
  pending, not yet approved.

Because every tool that starts a stage running goes through `cicd_platform_builder`'s own REST
endpoints, the same background-thread path a direct REST call uses, answering a message never
blocks for a stage's duration. It can still take minutes: the model may call several tools in a
row, and `add_page_to_docs` fetches a whole page. So `POST /message` does not wait for the answer.

Answering a message has two steps, both in `assistant.py`:

1. **`accept_message(user_message)`** records the human's message as a `user_message` turn and
   marks a reply as in progress. It refuses a second message while one is still being answered
   (`chat_log.ReplyInProgressError`, a `409` on `POST /message`). It returns the second step.
2. **The answer step** calls `react_to_event(..., use_tools=True)`. It records each dispatched
   tool call as its own `tool_called` turn (see [The chat log](#the-chat-log-chat_logpy) below for
   why), then the reply as a `"message"` turn. For a tool that starts a stage running, the call's
   result is `{"status": "started", "stage": ...}`; the stage's output shows up in `GET /events`
   once `cicd_platform_builder`'s background thread finishes. If answering fails, it records a
   `message_failed` turn with the error instead. Either way it then marks the reply as done.

`POST /message` runs step 1, answers `202`, and runs step 2 after the response has gone out. The
UI sees the answer, and whether one is still coming (`replying`), through `GET /events`. The
answer is recorded before the reply is marked as done, so a poll never sees `replying: false`
without the answer. There is no way to cancel an answer. It can last up to the LLM call's timeout
(`LLM_CHAT_TIMEOUT`) plus that of any tool it calls, such as `DOCS_EXTEND_TIMEOUT` for a docs page.

- **One message at a time, for the whole Orchestrator.** The answer's tools act on whichever run is
  current, so while an answer runs, no message is accepted on any run, and `replying` is true in
  every run's `GET /events`.
- **A message that starts a new run.** When the answer's `start_pipeline` call starts a new run,
  the message and the answer are also recorded at the end of the new run's chat. The UI's live view
  moves on to the new run; a run opened by its id shows the answer and becomes read-only. A run
  that changes for any other reason while an answer runs (Restart, Resume) gets nothing copied.

A hallucinated/unknown tool name doesn't crash the answer, that step's `"result"` becomes
`{"error": "Unknown tool: <name>"}` instead. A tool call that WOULD mutate state while
`cicd_platform_builder` is busy gets the real `409` surfaced the same way, in that step's own
`"result"`. `/message` itself has no stage-busy guard (unlike every other mutating endpoint below): a
message that doesn't need a tool should still get a reply even while a stage is running.

## The chat log (`chat_log.py`)

`cicd_platform_builder` produces raw pipeline facts and knows nothing about chat or narration —
deliberately: a human clicking a button and an LLM calling a tool are indistinguishable to it.
This module is the one place that turns those facts into a running conversation, per run:

1. **`GET /events`** (via `chat_log.get_events()`) fetches only the raw events of a run that this
   chat has not seen, not the run's whole history, from `cicd_platform_builder`, and immediately,
   synchronously, mirrors them into this run's own `ChatLog` (an ordered, append-only list) —
   visible on this very call, even before any comment exists.
2. Only the **newest** of those new events gets a comment (a real LLM call), so there is no backlog:
   a run that moved on while nobody watched, or a burst of events, costs one call, not one per
   event. The older events are still in the transcript as facts. The comment is written **in the
   background** and never blocks the request, so it may only show up on the next poll. An event
   that arrives while a comment is being written replaces one that is still waiting.
   `constraint_added` is mirrored like any other event but never narrated
   (`chat_log._NOT_NARRATED`) - the atl/acceleo repair-and-promote loop can add a dozen or more of
   these in one go, and narrating each individually wastes a real LLM call per entry for what's
   really one bulk, automatic bookkeeping action, reading as the same comment repeated over and
   over rather than anything human-meaningful.
3. `accept_message()`'s own turns (the human's message, and the answer step's tool calls and
   reply) are appended directly to the same `ChatLog`, under the same lock. That makes it one merged,
   ordered transcript per run, not separate streams stitched together after the fact.

An earlier design considered merging `cicd_platform_builder`'s raw events with locally generated
narration by sorting on `timestamp`. Rejected: a narration's timestamp comes from this process's
clock, the raw event's from `cicd_platform_builder`'s — real clock skew between the two containers
could sort a comment before the thing it's commenting on. Keeping one single, local, append-only
list per run side-steps that entirely.

Each run's chat is kept in the journal, as a history of kind `chats` per run: the chat's turns are
its events. `chat_store.py` sends the journal only what is new, through `clients/journal_client.py`.
The chats are loaded when the service starts. They include how many of `cicd_platform_builder`'s events
are already in the chat, so after a restart nothing is mirrored or narrated twice. An event whose
narration was still being written when the service stopped is not narrated afterwards. A run with
no saved chat has all its events mirrored at its first poll, and only the newest is commented on. If the journal cannot be reached, that is logged once and
the chat goes on in memory. The next save that gets through sends everything since the last one that did.

## API endpoints (`main.py`)

The service starts at [http://localhost:8001](http://localhost:8001) (port 8000 is `ai-layer`'s,
8050 is `cicd_platform_builder`'s).

Every endpoint below that runs a stage returns `202` and starts the work running in the
background on `cicd_platform_builder`'s side, it does not wait for the stage to finish. Poll
`GET /events` to see progress. A downstream failure surfaces as a `call_failed` event via
`GET /events`, not an HTTP `500`. `500` is reserved for a genuine unhandled server bug. A chat
message is answered the same way: `POST /message` returns `202`, and the answer, or a
`message_failed` event, arrives through `GET /events`.

### `POST /start`

Resets the pipeline and starts the first stage (`docs`) running against a platform description
and its real documentation URL. `409` if a stage is currently running (`cicd_platform_builder`'s
own busy guard, surfaced here via the shared `CicdPlatformBuilderError` handler).

`hint`, `exclude_urls`, `max_pages`, `max_depth`, and `force_refresh` are optional, the same real
retrieval parameters `/rerun/docs`'s `overrides` accepts. `mock` is also optional: when set, the
docs stage skips the real crawl entirely and returns canned placeholder output instantly.
`schema_url`, `schema_in_docs` and `crawl` are optional too: see `start_pipeline` above. So is
`seed_url` when `crawl` is false.

Request (minimal):
```json
{ "platform_description": "TeamCity: A CI/CD platform using Kotlin DSL", "seed_url": "https://www.jetbrains.com/help/teamcity/" }
```

Response (`202`), immediately, before the fetch has necessarily finished:
```json
{ "status": "started", "stage": "docs" }
```

### `POST /schemas/find`

`{"platform_name", "documentation_url"}` (the URL is optional) returns `{"candidates": [{name,
description, url, source}]}`, best first, from `cicd_platform_builder`'s `POST /docs/schemas/find`.
The docs start form calls it as soon as a platform name is typed. Changes nothing. `400` with the reason for a
refused request, `502` when the catalog cannot be searched.

### `POST /reset`

Replaces the current run with a fresh, blank one: the empty-state counterpart to `/start`. The
old run isn't deleted, `GET /runs` still lists it and `POST /resume/{run_id}` can bring it back.
`409` if a stage is currently running.

### `POST /resume/{run_id}`

Makes a past run current again, picking up exactly where it left off. `404` for an unknown
`run_id`. `409` if a stage is currently running.

### `GET /events`

Returns this run's merged chat log (mirrored raw events, their narration, and chat message
turns), plus `replying`: true while a chat message is still being answered.
`?since_index=N` returns only entries from index `N` onward, for incremental polling.
`?run_id=` reads a specific (possibly past) run instead of the current one.

Response:
```json
{
  "run_id": "a1b2c3d4e5f6...",
  "events": [
    { "type": "call_started", "stage": "docs", "data": {"seed_url": "..."}, "timestamp": 1234.5 },
    { "type": "message", "stage": "docs", "text": "Fetching TeamCity's documentation now.", "model": "gemini-flash", "timestamp": 1234.6 },
    { "type": "call_completed", "stage": "docs", "data": {"stage": "docs", "output": "..."}, "timestamp": 1240.1 },
    { "type": "message", "stage": "docs", "text": "Retrieval completed: found 6 pages, confidence 0.82.", "model": "gemini-flash", "timestamp": 1240.2 }
  ],
  "current_stage": "docs",
  "busy": false,
  "replying": false,
  "model": null,
  "is_current": true
}
```

### `GET /runs`

Every run, newest first, proxying `cicd_platform_builder`'s own `GET /runs`.

### `DELETE /runs/{run_id}`

Deletes a past run for good: its history, its chat and the files of its attempts. The current run and a run
a platform was published from are refused with a `409` and the reason. `404` for an unknown run.

### `POST /review/{stage_id}`

Records a human's decision on the named stage's most recent output. `400` if `stage_id` doesn't
match the current pending stage, or if `correction` is missing on a rejection; `409` if busy.

Request (approve): `{ "approved": true }` → Response (`202`): `{ "status": "started", "stage": "psm" }`
(or `200`, `{ "status": "complete" }`, on the last stage) — **unless** the newly-current stage has
a real, UI-editable prompt constraints a human should get to review before its first real attempt fires
(`cicd_platform_builder`'s own `_REQUIRES_MANUAL_START`, today just `psm`), in which case the response
is `200`, `{ "status": "advanced_pending", "stage": "psm" }`: the stage is now current, but nothing
runs until a real `POST /rerun/{stage_id}` starts it (the panel's own "Generate" action). See
[`ai/cicd_platform_builder`](../cicd_platform_builder)'s own "The manual-start pause" for the full
mechanism.

Request (reject): `{ "approved": false, "correction": "Include a lint stage before build" }` →
Response (`200`, nothing started): `{ "status": "rerun", "stage": "psm" }`.

### `POST /rerun/{stage_id}`

Starts the current pending stage running again, reusing its last context and picking up any
constraints recorded since then, unless overrides are given — also the real trigger for a stage
that's pending a manual start (above), called with no overrides. `400` on stage mismatch, or an
override key the current stage doesn't recognize (`cicd_platform_builder`'s own
`_STAGE_OVERRIDE_KEYS`, today `docs` and `psm`); `409` if busy.

### `POST /message`

Lets an LLM decide which pipeline action a free-form human message maps to (see
[The reply mechanism](#the-reply-mechanism-react_to_event--accept_message) above) and executes it.
Returns `202` as soon as the message is recorded; the answer arrives through `GET /events`.
`409` while the previous message is still being answered. No stage-busy guard (see above
for why).

Request:
```json
{ "message": "the ATL stage output is wrong, please redo it with a lint step added" }
```

Response:
```json
{ "status": "accepted" }
```

Then, through `GET /events`, here the model called `add_constraint` then `rerun_stage`:
```json
[
  { "type": "user_message", "stage": "atl", "data": { "message": "the ATL stage output is wrong, please redo it with a lint step added" }, "timestamp": 1234.5 },
  { "type": "tool_called", "stage": "atl", "data": { "tool": "add_constraint", "arguments": { "stage": "atl", "constraint": "Add a lint step to validate the ATL transformation rules" }, "result": null }, "timestamp": 1236.1 },
  { "type": "tool_called", "stage": "atl", "data": { "tool": "rerun_stage", "arguments": {}, "result": { "status": "started", "stage": "atl" } }, "timestamp": 1236.1 },
  { "type": "message", "stage": "atl", "text": "Added the lint step and started ATL again.", "model": "gemini-flash", "timestamp": 1236.2 }
]
```

### `GET /providers`

Proxies `ai-layer`'s real `GET /providers`, so the model picker shows real, current provider/tier
options.

### `POST /model`

Changes the model for the rest of the run, not just what `/start` chose.

### `/settings/...`

The UI's Settings screen: the LLM keys, the model chain and its usage, all kept by `ai-layer`.
Every method under `/settings/keys`, `/settings/chain`, `/settings/provider-types` and
`/settings/usage` is passed on to the same path on `ai-layer`, with its query string and body (see
the table in [`ai-layer`'s README](../ai-layer/README.md#api)). Any other first segment, or a `.` or
`..` segment, is a `404`, so this can't reach `ai-layer`'s `/chat`. `ai-layer`'s own answer is
returned as it is, errors included (`404` for an unknown id, `422` for a failed check), and `502`
means `ai-layer` could not be reached.

### `GET /publish` and `POST /publish`

`POST /publish` publishes the completed run's platform, so the pipeline generator can generate for
it. The `publish_platform` chat tool does the same. `name` and `output_filename` default to what
`GET /publish` returns. `version` is `MAJOR.MINOR.PATCH`, and the patch after the platform's highest
when it is left out. The UI sends `run_id` with the run on screen, and the publish is refused if
that run is no longer the current one.

`409` means the run is not complete or `run_id` is not the current run. `400` means the journal
refused what was sent, such as a version that exists. Both carry the reason in `detail`. `502` means
a service could not be reached.

### `GET /platforms`, `GET /platforms/{id}` and `DELETE /platforms/...`

`GET /platforms` lists each platform at its latest version, with the versions it has and whether it
was published from a run. `GET /platforms/{id}` shows one platform: the same record, plus the texts of
its metamodel, transformation and template under `files`, and the run it was published from
(`source_run_id`, empty for a platform that came with the stack). It shows the latest version, or the
one named in the `version` query parameter, and answers `404` for an unknown platform or version.
`DELETE /platforms/{id}/versions/{version}` purges one published version and
`DELETE /platforms/{id}` purges every version of a published platform, in both cases through the
journal, like the `purge_platform` chat tool. The journal's refusal is passed on with its status and
reason: `404` for an unknown platform or version, `409` for a platform that came with the stack.
`502` means the journal could not be reached.

## Prompt-constraints and run-introspection endpoints

Every endpoint under `/psm/prompt-constraints/...`, `/atl/prompt-constraints/...`,
`/acceleo/prompt-constraints/...` (each service's `available-files`/`promote-constraints`/
`attachment-uploads` too), `/runs/{run_id}/manifest`, `/runs/{run_id}/evolution`, and `/runs/{run_id}/{stage}/{attempt}` is a
one-line proxy into the matching `clients/cicd_platform_builder_client.py` function, same shape as
`/review/{stage_id}` above, with no logic of its own beyond the HTTP call (the manifest and evolution routes also answer 502 when the run's history cannot be reached), and no per-endpoint
documentation duplicated here. See [`ai/cicd_platform_builder`](../cicd_platform_builder)'s own README
for the full endpoint list and what each one actually does; the path and request/response shape
are identical here, this service just sits in front of it.

## Setup

```bash
pip install -r requirements.txt
```

`AI_LAYER_URL`, `CICD_PLATFORM_BUILDER_URL` and `JOURNAL_URL` are required settings with no default: Docker
Compose sets them for the container. Running outside Docker, export them first (uvicorn does not read
`.env.example`), and run the journal first: chats are kept there. Without a setting the service
stops at start and names it.

This service's production code has no import on `ai-layer`'s or `cicd_platform_builder`'s source,
only real HTTP calls to each (see [Test](#test) below for the one test-only exception). It does
need both actually *running* and reachable: narration, `accept_message()`'s
routing decision, and `/providers` all call `ai-layer`'s `/chat`/`/providers` directly; every
other real capability (running a stage, reviewing it, adding a page to the docs stage's output)
is a real HTTP call to `cicd_platform_builder`.

## Run

```bash
uvicorn main:app --reload --port 8001
```

`main.py` imports the shared `clients/` package from the parent `ai/` directory, so
a plain local run needs `PYTHONPATH` to include it.

## Test

```bash
cd orchestrator
pytest
```

No real network calls: `clients.ai_layer_client`'s and `clients.cicd_platform_builder_client`'s
httpx calls are mocked. `tests/test_main.py` is the one file that goes further — it routes
`cicd_platform_builder_client`'s calls to a REAL, in-process `cicd_platform_builder.main.app` via
`httpx.ASGITransport`, exercising `cicd_platform_builder`'s actual validation/busy-guard code, not
a hand-mocked guess at what it would say. Its `real_cicd_platform_builder` fixture also imports
`cicd_platform_builder.runs` directly, to reset its run registry between tests — the same
test-isolation pattern `cicd_platform_builder`'s own test suite uses on itself. This is the one
place this service's test code imports `cicd_platform_builder`'s Python internals: it exists only
to give each test a clean run registry, every actual assertion still goes through the real
ASGI-routed HTTP call above, never a direct internals call.

- **`tests/test_assistant.py`** — `react_to_event()`/`accept_message()`, tool dispatch for every
  declared tool, and the multi-step `add_constraint` → `rerun_stage` sequence.
- **`tests/test_chat_log.py`** — the narration mechanism: synchronous mirroring, background
  narration of the newest event only and its history, `constraint_added` mirrored but not narrated, failure fallback,
  per-run isolation, `since_index` slicing.
- **`tests/test_chat_store.py`**: chats kept in the journal and brought back, so nothing is narrated twice.
- **`tests/test_event_summarization.py`** — `summarize_for_reaction()`/`summarize_history()`'s
  own truncation contract, independent of `chat_log.py`/`assistant.py`.
- **`tests/test_system_prompt.py`** — the system prompt template.
- **`tests/test_tools.py`** — `tools/`'s aggregation, stage-scoping, and caching; the
  `rerun_stage` wrapper's real behavior.
- **`tests/test_main.py`** — every endpoint above, against a real in-process
  `cicd_platform_builder` (see above) plus mocked `ai_layer_client`.

`ai-layer`'s and `cicd_platform_builder`'s own test suites are separate and cover only their own
endpoints, run each from its own directory, not together (each project has its own `main.py`,
running them in one pytest session causes a module-name collision).
