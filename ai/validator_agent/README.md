# validator_agent

Wraps `main/`'s headless model/transformation validators as an HTTP service, so other `ai/` services can validate AI-generated files without needing a JVM of their own: `.ecore` metamodels (issue #313), `.atl` transformations (issue #314), `.mtl` Acceleo templates (issue #315), and `.swarch` Software Architecture models, plus generated CI/CD pipeline files (`/validate/pipeline`, plain Python, no JVM). The real callers today are `cicd_platform_builder`'s own `pim` (`/validate/ecore`), `atl` (`/validate/atl`), and `acceleo` (`/validate/acceleo`) stage agents (`clients/validator_agent_client.py`), validating each stage's own currently-mock DSL output (see [cicd_platform_builder/README.md](../cicd_platform_builder/README.md#persisted-validation-attempts)), `pipeline_generator`, which calls `/validate/swarch` on every Software Architecture model it is given and `/validate/pipeline` on every pipeline it generates, and `psm_agent`, which calls `/validate/ecore` internally on its own generation path to check a freshly generated (real, not mock) `.ecore` before returning it — see [psm_agent/README.md](../psm_agent/README.md).

Named `validator_agent`, not `ecore_validator`, because it hosts one `/validate/<type>` route per file type behind a single FastAPI wrapper (most routes spawn a Java process, `/validate/pipeline` is plain Python), not a new microservice per file type. The `docker-compose.yml` service key stays `validator-agent` (hyphenated), matching every other service's Compose naming (`pim-agent`, `psm-agent`, `cicd-platform-builder`); only this package's own directory/import name uses an underscore.

## Why a subprocess, not an embedded JVM

Each call spawns a fresh `java` process rather than keeping one JVM warm across requests (via JPype or Py4J). EMF's validator relies on mutable global registry state (`EPackage.Registry`, `EcorePlugin`'s platform resource map) that was never designed for safe reuse across many calls in one shared JVM. A fresh JVM per call sidesteps that risk entirely — every validation starts from a clean slate — at the cost of real, but bounded and logged, per-call startup latency.

## How a request flows

1. A caller `POST`s file content (not a file path, because this service shares no filesystem with its callers) to `/validate/ecore`, `/validate/atl`, `/validate/acceleo`, or `/validate/swarch`.
2. `validator_runner.py` writes that content to a temp file, then runs `java -cp <lib>/* <FQN of the matching *ValidatorCli> ...` as a subprocess (`EcoreValidatorCli <mode> <path>`, `AtlValidatorCli <path>`, `AcceleoValidatorCli <path>`, or `SwarchValidatorCli <path>`).
3. The Java side prints one line of JSON to stdout and exits 0, whether the input is valid or not — validity lives inside the JSON, not the exit code. A nonzero exit, a timeout, or unparseable stdout is treated as an infrastructure failure, distinct from an input that's simply invalid.
4. The JSON is parsed, `duration_ms` is added, and returned as the HTTP response.

`/validate/pipeline` takes none of these steps: it is plain Python in this process, and its own section below says what it checks.

| Outcome | HTTP status |
|---|---|
| Input validated (valid or not) | `200`, `valid` field tells you which |
| Subprocess itself failed (missing `java`, timeout, crash, garbage stdout) | `500` |
| Request body over `MAX_CONTENT_BYTES` (`MAX_PIPELINE_BYTES` for `/validate/pipeline`) | `413` |
| Bad `mode` (ecore only) / missing `content` | `422` |

## API

### `POST /validate/ecore`

```json
// request
{"filename": "pimMM.ecore", "content": "<?xml ...>", "mode": "reflective"}

// response (200)
{"valid": false, "mode": "reflective", "issues": [{"severity": "ERROR", "message": "...", "source": "..."}], "duration_ms": 842, "compiled_output_kept": false}
```

`mode` is `"reflective"` (structural check only — is the metamodel well-formed) or `"codegen"` (also generates real Java from it and compiles that with a real `javac` — the only way to catch problems like an `instanceClassName` pointing at a Java class that doesn't actually exist). `codegen` always runs the reflective check first and returns immediately if that fails, so it never spends time generating code for an already-broken metamodel.

`compiled_output_kept` says whether what `codegen` mode compiled (the `.genmodel`, `src-gen` and `classes-out` output) was kept, as one zip with the attempt it was compiled for in the journal. It is `false` in `reflective` mode, when generation got nowhere (a genmodel-level failure has nothing worth keeping), when the request names no whole attempt, or when the journal could not keep it. The output is kept even when the generated source fails to compile, since that is exactly the output a human debugging the failure needs to see.

### `POST /validate/atl`

```json
// request
{"filename": "swarch2pim.atl", "content": "module ...;", "metamodel_ecore": "<ecore:EPackage .../>"}

// response (200)
{"valid": false, "issues": [{"severity": "ERROR", "message": "mismatched input '<EOF>' expecting RPAREN", "source": "swarch2pim.atl#6:3"}], "duration_ms": 310, "compiled_output_kept": false}
```

Compiles the `.atl` source with ATL's own standalone compiler (`AtlCompiler.getCompiler("atl2006")`) and reports the real parser/compiler diagnostics. This catches syntax errors, reserved-word misuse, and malformed rule structure, all with real `line:col` locations. Compiling alone does **not** catch every real problem, though: ATL's compiler does no static type checking against real metamodels (confirmed against ATL's own documented architecture), and even a reference to a real type can still crash at runtime (e.g. a lazy rule instantiating an abstract classifier directly instead of dispatching to a concrete subtype rule — confirmed against a genuine LLM-generated transformation that compiled clean and only failed once it actually ran).

`metamodel_ecore` closes that second gap: given the target platform's own real PSM `.ecore` content, `AtlValidator` also actually **runs** the compiled transformation, via `main/`'s own execution classes, against a real, fixed PIM model instance mounted into this container (`ATL_SMOKE_TEST_PIM_INSTANCE_PATH` — see [Setup](#setup) below). A real runtime-only failure is reported as an `ERROR` issue the same way a compile error is, so the regenerate loop can act on it during the calling stage's own retry rounds instead of only discovering it later, with no retries left. Optional: without it, this endpoint behaves exactly as it always has (compile-only checking).

Unlike `/validate/ecore`, there's no separate cheap mode here, compiling *is* the only validation ATL has without a target metamodel, so `compiled_output_kept` says whether the compiled `.asm` bytecode was kept whenever compilation actually produces one (win or lose, a source with real errors can still emit a partial `.asm`). A request can also carry the same `run_id` field `/validate/ecore` does, plus the calling stage's own name and its already-reserved attempt as `stage`/`attempt`, which together name the attempt the output is kept with, see [Setup](#setup) below.

### `POST /validate/acceleo`

```json
// request
{"filename": "generate.mtl", "content": "[module generate('http://...')]", "metamodel_ecore": "<ecore:EPackage .../>"}

// response (200)
{"valid": false, "issues": [{"severity": "ERROR", "message": "'for' block body isn't terminated", "source": "generate.mtl#13"}], "duration_ms": 512, "compiled_output_kept": false}
```

Compiles the `.mtl` source with Acceleo's own classic standalone compiler (`AcceleoCompilerHelper`) and reports the real compiler diagnostics, with real source-line locations. The submitted `filename` must end in `.mtl` — the compiler resolves the file to compile by scanning its source folder for that extension, not by parsing whatever single file it's handed, so a request whose `filename` doesn't end in `.mtl` is rejected as invalid up front rather than silently reporting a trivial pass.

`metamodel_ecore` is optional: the real target platform's own `.ecore` content, dynamically registered into EMF's package registry before compiling (see `AcceleoValidator.validate(String, String)`'s own comment for why this needs no genmodel or compile step). It is registered only when no package already resolves for its `nsURI`. A generated `.ecore` that reuses an `nsURI` already compiled into the Java build resolves against that compiled package instead, and never overwrites it. Without this field at all, Acceleo's compiler can only resolve the metamodels compiled into the build, so any other platform's own template, however correct, fails with `"the metamodel couldn't be resolved"`. Every real caller with a target metamodel on hand (`acceleo_agent`'s own real generation path) should always pass it; the size cap on `content` (`MAX_CONTENT_BYTES`) applies to this field too.

Since this field's content ultimately traces back to a stage-agent's own request body (not something this service generates itself), `EMFUtils.loadEPackage()` (the shared loader both this field and `/validate/ecore`'s own codegen path use) parses it with DOCTYPE declarations rejected outright and outbound network resolution disabled for any cross-document reference — see that method's own comment for the real class of attack (XXE, SSRF via EMF's own proxy resolution) this closes.

`atl_source` is optional too, and only does anything alongside `metamodel_ecore`: this run's own already-generated, already-approved ATL. Given both, `AcceleoValidator` also actually **generates** real output — it first runs `atl_source` against the same fixed PIM sample `/validate/atl`'s own execution smoke test uses to produce a real PSM model instance, then runs the compiled Acceleo module against that, catching a real runtime-only Acceleo failure (a template that compiles clean but produces no real output, say) that compiling alone can never see. A real failure anywhere in that chain, including in the given `atl_source` itself, is reported as an `ERROR` issue. Without `atl_source` (or without `metamodel_ecore`), this behaves exactly as it always has.

Same real-compiled-output behavior as `/validate/atl`: `compiled_output_kept` says whether the compiled `.emtl` module was kept, and the same optional `run_id`/`stage`/`attempt` fields name the attempt.

### `POST /validate/swarch`

```json
// request
{"filename": "app.swarch", "content": "<swarch:SoftwareArchitecture .../>"}

// response (200)
{"valid": false, "issues": [{"severity": "ERROR", "message": "The required feature 'language' of 'SoftwareArchitecture' must be set", "source": "/tmp/tmpab12cd/model.swarch"}], "duration_ms": 640}
```

Validates a Software Architecture model instance: it must hold exactly one top-level element, which must load as a SWArch model, satisfy the SWArch metamodel's own constraints (the same EMF check Eclipse's own "Validate" action runs), and have no blank value for a feature the metamodel requires. Messages name the metamodel class rather than EMF's internal implementation class, and the message text carries no file path. `source` is the path of the temporary file the content was validated from, on this service, so a caller that shows issues to a person should show the message only. `filename` is only logged: the content is always written under a fixed name, so it is recognised as a model whatever the caller calls it.

The content is untrusted, so it is parsed with DOCTYPE declarations rejected outright and outbound network resolution disabled, the same hardening `/validate/ecore` applies. There is no `run_id`, `stage` or `attempt`: nothing is compiled, so there is no output to persist or scope.

### `POST /validate/pipeline`

```json
// request
{"content": "stages: [build\n...", "filename": ".gitlab-ci.yml", "platform_schema": "{\"type\":\"object\",...}"}

// response (200)
{"valid": false, "checks": [
  {"id": "yaml", "title": "The file is valid YAML", "status": "fail", "details": ["while parsing a flow sequence, expected ',' or ']', but got '<document end>' (line 2)"]},
  {"id": "schema", "title": "The file follows the platform's schema", "status": "skipped", "details": ["The file is not valid YAML."]}
]}
```

Checks a generated pipeline file. It is plain Python, with no JVM. The file is read once, as
YAML 1.2, and both checks work on that reading. The checks, in order:

1. `yaml`: the file is valid YAML. The reader follows the YAML specification, so a key written
   twice at the same level fails. So does a file that refers to itself through an anchor, or whose
   anchors and merge keys expand to too many values.
2. `schema` (`schema_check.py`): the file follows `platform_schema`, the platform's JSON Schema
   as JSON text. Each detail is one error, as `<JSON path>: <message>`. The schema's `$ref`s are
   resolved inside the schema only, never fetched. The check runs in a separate process that is stopped after `SCHEMA_CHECK_TIMEOUT_SECONDS`, because a schema comes from outside and a pattern in it can take the regex engine practically forever. A check that is stopped, or a schema with a pattern Python's regex cannot read, is `skipped` with the reason, never `fail`. Without `platform_schema` there is no schema
   check. When the YAML check failed, it is skipped.

Only `.yml` and `.yaml` files can be checked: any other file gets one skipped check. A check that
cannot be made is `skipped`, never `pass`, and its detail says why.

A pipeline that fails its check is still a `200` with `valid: false`. The pipeline is untrusted, so
content the YAML reader cannot handle (a number too long to read, a list as a setting name, nesting
too deep) is a failed check, not an error. Content over `MAX_PIPELINE_BYTES` (512 KiB by default,
because parsing YAML costs seconds per megabyte) is a `413`, and so is a `platform_schema` over
`MAX_CONTENT_BYTES`.

### `GET /health`

Used by the Dockerfile's `HEALTHCHECK`.

## Where the Java side comes from

This service never bundles a Gradle/JDK toolchain in its own image. `ai/docker-compose.yml`'s `gradle-builder` service builds `main/`'s real distribution (`./gradlew --no-daemon build -x test installDist`, piped through `tr`+`sh` rather than run directly, since a Windows checkout's `gradlew` has CRLF endings that break it otherwise — no `clean`, `build/` is a volume mount point Gradle can't rmdir, and doesn't need to, nothing else writes to that volume) into a shared `main-build-output` volume; `validator-agent` mounts that volume read-only and points `VALIDATOR_LIB_DIR` at its `install/com.mddoai/lib` subdirectory. `validator-agent` won't start until `gradle-builder` finishes (`depends_on: condition: service_completed_successfully`), so `docker compose up --build` in an environment's folder (see `infra/README.md`) works from a clean checkout with no manual Gradle step.

## Setup

```
```

`LOG_LEVEL`, `VALIDATOR_LIB_DIR`, `JOURNAL_URL` and `SCHEMA_CHECK_TIMEOUT_SECONDS` are required, with no default: the service
stops at start if one is unset or empty. Docker Compose sets them. Outside Docker, export them (names in
`.env.example`). The limits this service holds itself to, such as the largest request body and the largest
pipeline, are named constants in `main.py`.

`ATL_SMOKE_TEST_PIM_INSTANCE_PATH` (Java-side env var, read by `AtlValidator`/`AcceleoValidator`
directly) points at the real, fixed PIM model instance their own execution smoke test runs a
candidate ATL/Acceleo pair against, once a request also gives a real target metamodel (`metamodel_ecore`
on `/validate/atl`, `metamodel_ecore` + `atl_source` on `/validate/acceleo`). In Docker this is the same
real file `cicd_platform_builder`'s own generation-stage mount already uses (`main/src/test/resources/
testCases/execution/gitlab/input.pimmm`, bind-mounted read-only) — ATL's own source metamodel never
varies by target platform, so this one real, rich fixture (11 jobs, 3 trigger kinds, matrix builds,
services, caches, artifacts) is enough to smoke-test any future platform's generated ATL, not only
the one it was originally authored against. Unset (e.g. a plain local run with no Docker mount),
this endpoint simply skips execution and falls back to compile-only checking.

The Java validators compile into a folder in scratch, which is deleted with the call: this service keeps no
folder of its own. When a request names a whole attempt (`run_id`, `stage` and `attempt`, the calling stage's own
name and its already-reserved `attempt_N`, forwarded on `psm_agent`'s own behalf for its `/validate/ecore` calls,
since it has no attempt-numbering concept of its own, see
[cicd_platform_builder's own README](../cicd_platform_builder/README.md#persisted-validation-attempts)), what the
validator compiled is zipped and handed to the journal, which keeps it with that attempt as `compiled.zip`. The answer says
whether it was kept (`compiled_output_kept`). A journal that cannot keep it is logged and does not fail the
validation. Nothing is kept for a call that names no attempt, or that compiled nothing. These artifacts are real
and reusable, not debugging output, so they are kept.

## Run

Via the full stack (recommended — builds the Java side automatically):
```
cd infra/environments/dev && docker compose up --build
```

Standalone (needs `main/`'s distribution already built):
```
cd main && ./gradlew installDist
cd ai/validator_agent && VALIDATOR_LIB_DIR=../../main/build/install/com.mddoai/lib \
    JOURNAL_URL=http://localhost:8120 \
    uvicorn main:app --port 8020
```

## Test

```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt   # Windows
pytest
```

The fast suite (`test_main.py`, `test_validator_runner.py`) mocks the subprocess boundary and needs no JDK. `test_yaml_reader.py`, `test_pipeline_checks.py`, `test_schema_check.py` and `test_pipeline_route.py` run plain Python on real YAML. `test_integration_real_jvm.py` spawns a real `java` process against real fixtures. It auto-skips unless a JDK is on `PATH` and `VALIDATOR_LIB_DIR` (or its default, `../../main/build/install/com.mddoai/lib`) actually exists, so plain `pytest` always runs standalone. To exercise the real path:
```
cd main && ./gradlew installDist
cd ai/validator_agent && VALIDATOR_LIB_DIR=../../main/build/install/com.mddoai/lib pytest
```
