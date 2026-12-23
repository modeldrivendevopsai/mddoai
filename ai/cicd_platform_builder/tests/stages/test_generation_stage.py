"""cicd_platform_builder/stages/generation/agent.py's real (non-placeholder)
unit tests: gen_stage actually runs this run's own real, generated ATL and
Acceleo source against a real PIM model instance, via execution_agent -
no LLM call of its own any more. No real HTTP call -
clients/execution_agent_client.execute_atl_from_pim/execute_acceleo are mocked.
PIM_SAMPLE_INSTANCE_PATH is redirected to a throwaway fixture file per test
(see _pim_sample_fixture below), so these tests never depend on this
repo's real main/ test-resources tree. The journal that keeps each attempt runs
in the test's own process over a tmp_path (cicd_platform_builder/tests/conftest.py's
autouse fixture), so real persistence tests below read back real files under
tmp_path, never this
repo's own runs/ tree.

Tests verify:
  1. gen_stage calls execute_atl_from_pim with the real atl_output/psm_output
     context and the real PIM sample instance, then execute_acceleo with
     the real acceleo_output/psm_output context and execute_atl_from_pim's own
     returned PSM instance.
  2. The real output model name is parsed out of the real atl_output text
     (matching atl_agent's own "create OUT : <Name> from IN : PIM;"
     convention), not guessed or hardcoded.
  3. A single generated file is returned directly; more than one is joined
     with each file's own name.
  4. A real, missing output model name in the given ATL source raises a
     clear error before ever calling execute_atl_from_pim.
  5. A real, successful run persists the intermediate PSM instance, every
     real generated file, and the joined primary artifact to disk.
  6. A real execution failure persists a real failure record before
     re-raising, rather than leaving no trace of what actually happened.
  7. Every generated file is checked, against the run's schema or, for a run
     with none that is not a mock run, the best match found for its platform
     that can be fetched.
"""
import hashlib
import json

import httpx
import pytest

from clients import execution_agent_client, retrieval_client, validator_agent_client
from clients.agent_service_errors import AgentServiceError
from cicd_platform_builder.stages.generation import agent as generation_agent
from cicd_platform_builder.stages.generation.agent import gen_stage
from helpers import PASSING_PIPELINE_CHECKS

_ATL_SOURCE = (
    "-- @nsURI PIM=pimMM=http://www.mddoai.com/mddoai/metamodel/pim\n"
    "-- @nsURI GitLabMM=gitlabMM=http://www.mddoai.com/mddoai/metamodel/gitlab\n\n"
    "module pim2gitlabmodel;\n"
    "create OUT : GitLabMM from IN : PIM;\n"
)


@pytest.fixture(autouse=True)
def _pipeline_checks(monkeypatch):
    """validator-agent's answer for every generated file, recorded by name."""
    seen = []

    def validate(content, filename, platform_schema=None):
        seen.append((filename, platform_schema))
        return PASSING_PIPELINE_CHECKS

    monkeypatch.setattr(validator_agent_client, "validate_pipeline", validate)
    return seen


@pytest.fixture(autouse=True)
def _pim_sample_fixture(tmp_path, monkeypatch):
    fixture_path = tmp_path / "input.pimmm"
    fixture_path.write_text("<pimMM:Pipeline/>", encoding="utf-8")
    monkeypatch.setattr(generation_agent, "PIM_SAMPLE_INSTANCE_PATH", fixture_path)


def test_gen_stage_runs_the_real_atl_then_the_real_acceleo(monkeypatch):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: {".gitlab-ci.yml": "stages: []\n"})

    output, extra = gen_stage({
        "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>",
    })

    assert output == "stages: []\n"
    assert extra["psm_instance"] == "<gitlabMM:Pipeline/>"
    assert extra["generated_files"] == {".gitlab-ci.yml": "stages: []\n"}
    # No run id, so no attempt was recorded and none is named.
    assert extra["attempt"] is None


def test_gen_stage_names_the_attempt_it_was_recorded_as(monkeypatch):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: {".gitlab-ci.yml": "stages: []\n"})

    _, extra = gen_stage({
        "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
    })

    assert extra["attempt"] == "attempt_1"


def test_gen_stage_calls_execute_atl_with_the_real_context_and_pim_sample(monkeypatch):
    calls = []
    monkeypatch.setattr(
        execution_agent_client, "execute_atl_from_pim",
        lambda *a, **k: (calls.append((a, k)), "<gitlabMM:Pipeline/>")[1],
    )
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: {".gitlab-ci.yml": "stages: []\n"})

    gen_stage({"atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>"})

    args, kwargs = calls[0]
    assert args[0] == _ATL_SOURCE
    assert args[1] == "<pimMM:Pipeline/>"
    assert args[2] == "<ecore/>"
    assert args[3] == "GitLabMM"


def test_gen_stage_calls_execute_acceleo_with_the_real_psm_instance_execute_atl_produced(monkeypatch):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline real-output/>")
    calls = []
    monkeypatch.setattr(
        execution_agent_client, "execute_acceleo",
        lambda *a, **k: (calls.append((a, k)), {".gitlab-ci.yml": "stages: []\n"})[1],
    )

    gen_stage({"atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>"})

    args, kwargs = calls[0]
    assert args[0] == "[module x]"
    assert args[1] == "<gitlabMM:Pipeline real-output/>"
    assert args[2] == "<ecore/>"


def test_gen_stage_joins_more_than_one_generated_file_with_their_own_names(monkeypatch):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(
        execution_agent_client, "execute_acceleo",
        lambda *a, **k: {"a.yml": "a: 1\n", "b.yml": "b: 2\n"},
    )

    output, extra = gen_stage({"atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>"})

    assert "# a.yml" in output and "a: 1" in output
    assert "# b.yml" in output and "b: 2" in output
    assert extra["generated_files"] == {"a.yml": "a: 1\n", "b.yml": "b: 2\n"}


def test_gen_stage_raises_a_clear_error_when_the_atl_source_has_no_real_output_model_name():
    with pytest.raises(ValueError, match="output model name"):
        gen_stage({"atl_output": "not real ATL source", "acceleo_output": "[module x]", "psm_output": "<ecore/>"})


def test_gen_stage_ignores_a_commented_out_output_model_name(monkeypatch):
    # A header comment mentioning the "create OUT : X from IN : PIM;"
    # convention, above the one real declaration this ATL source actually
    # uses, must not be mistaken for it.
    atl_source = (
        "-- e.g. create OUT : WrongName from IN : PIM;\n"
        "module pim2gitlabmodel;\n"
        "create OUT : GitLabMM from IN : PIM;\n"
    )
    calls = []
    monkeypatch.setattr(
        execution_agent_client, "execute_atl_from_pim",
        lambda *a, **k: (calls.append(a), "<gitlabMM:Pipeline/>")[1],
    )
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: {".gitlab-ci.yml": "stages: []\n"})

    gen_stage({"atl_output": atl_source, "acceleo_output": "[module x]", "psm_output": "<ecore/>"})

    assert calls[0][3] == "GitLabMM"


def test_gen_stage_raises_when_the_only_output_model_name_is_commented_out():
    atl_source = "-- create OUT : GitLabMM from IN : PIM;\nmodule pim2gitlabmodel;\n"
    with pytest.raises(ValueError, match="output model name"):
        gen_stage({"atl_output": atl_source, "acceleo_output": "[module x]", "psm_output": "<ecore/>"})


def test_gen_stage_persists_the_psm_instance_every_generated_file_and_the_primary_artifact(monkeypatch, tmp_path):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline real-output/>")
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: {".gitlab-ci.yml": "stages: []\n"})

    gen_stage({
        "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
    })

    attempt_dir = tmp_path / "runs" / "run-1" / "generation" / "attempt_1"
    assert (attempt_dir / "psm_instance.xmi").read_text(encoding="utf-8") == "<gitlabMM:Pipeline real-output/>"
    assert (attempt_dir / ".gitlab-ci.yml").read_text(encoding="utf-8") == "stages: []\n"
    assert (attempt_dir / "output.yaml").read_text(encoding="utf-8") == "stages: []\n"
    result = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8"))
    assert result["valid"] is True
    manifest = json.loads((tmp_path / "runs" / "run-1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[-1] == {"run_id": "run-1", "stage": "generation", "attempt_n": 1, "valid": True,
                             "timestamp": manifest[-1]["timestamp"]}


def test_gen_stage_persists_a_generated_file_nested_in_its_own_subdirectory(monkeypatch, tmp_path):
    # A real platform's own generated file name can carry a subdirectory
    # (e.g. Woodpecker's real ".woodpecker/pipeline.yaml" convention) -
    # confirmed for real: writing straight to attempt_dir/name failed with
    # "No such file or directory" since nothing had created
    # attempt_dir/.woodpecker/ yet.
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(
        execution_agent_client, "execute_acceleo",
        lambda *a, **k: {".woodpecker/pipeline.yaml": "steps: []\n"},
    )

    gen_stage({
        "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
    })

    attempt_dir = tmp_path / "runs" / "run-1" / "generation" / "attempt_1"
    assert (attempt_dir / ".woodpecker" / "pipeline.yaml").read_text(encoding="utf-8") == "steps: []\n"


def test_gen_stage_rejects_a_generated_file_name_that_escapes_the_attempt_directory(monkeypatch):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(
        execution_agent_client, "execute_acceleo",
        lambda *a, **k: {"../../escape.yaml": "stages: []\n"},
    )

    # The journal refuses a file name that would leave the attempt's folder.
    with pytest.raises(AgentServiceError, match="not a path for an extra file"):
        gen_stage({
            "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
        })


def test_gen_stage_persists_a_real_atl_failure_labeled_by_phase(monkeypatch, tmp_path):
    # A bare "execution-agent unreachable" tells a human nothing about
    # which real phase broke - the message itself must say ATL, since
    # pipeline.py's own call_failed event carries nothing else (see
    # gen_stage()'s own comment).
    monkeypatch.setattr(
        execution_agent_client, "execute_atl_from_pim",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("execution-agent unreachable")),
    )

    with pytest.raises(RuntimeError, match="ATL execution failed: execution-agent unreachable") as exc_info:
        gen_stage({
            "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
        })

    # The failure says which attempt it was recorded as, so the run's events do too.
    assert exc_info.value.extra == {"attempt": "attempt_1"}

    attempt_dir = tmp_path / "runs" / "run-1" / "generation" / "attempt_1"
    assert (attempt_dir / "error.txt").read_text(encoding="utf-8") == "ATL execution failed: execution-agent unreachable"
    result = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8"))
    assert result["valid"] is False
    assert "ATL execution failed" in result["issues"][0]["message"]


def test_gen_stage_persists_a_real_acceleo_failure_labeled_by_phase_and_keeps_the_psm_instance(monkeypatch, tmp_path):
    # Acceleo failing after ATL already succeeded is a real, distinct case:
    # the message must say Acceleo (not ATL), and the real psm_instance ATL
    # already produced - genuinely not the problem - must survive on disk
    # for a human debugging why Acceleo failed, not be silently discarded.
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline real-output/>")
    monkeypatch.setattr(
        execution_agent_client, "execute_acceleo",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("template crashed")),
    )

    with pytest.raises(RuntimeError, match="Acceleo execution failed \\(ATL succeeded\\): template crashed") as exc_info:
        gen_stage({
            "atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", "run_id": "run-1",
        })

    # The real psm_instance also rides along on the raised exception's own
    # "extra" attribute - pipeline.py's own run_stage_async worker threads
    # this into the real call_failed event's data, so a human looking at
    # the failed run in the chat-ui (not digging through the attempt
    # directory on disk) can still see the real, valid model ATL produced.
    assert exc_info.value.extra == {"psm_instance": "<gitlabMM:Pipeline real-output/>", "attempt": "attempt_1"}
    attempt_dir = tmp_path / "runs" / "run-1" / "generation" / "attempt_1"
    assert (attempt_dir / "psm_instance.xmi").read_text(encoding="utf-8") == "<gitlabMM:Pipeline real-output/>"
    assert (attempt_dir / "error.txt").read_text(encoding="utf-8") == "Acceleo execution failed (ATL succeeded): template crashed"
    result = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8"))
    assert result["valid"] is False
    assert "Acceleo execution failed" in result["issues"][0]["message"]


# --- The check of what was generated -------------------------------------------

_FAILING = {"valid": False, "checks": [
    {"id": "yaml", "title": "The file is valid YAML", "status": "pass", "details": []},
    {"id": "schema", "title": "The file follows the platform's schema", "status": "fail",
     "details": ["$: 'steps' is a required property"]},
]}


def _generate(monkeypatch, context: dict, files=None):
    monkeypatch.setattr(execution_agent_client, "execute_atl_from_pim", lambda *a, **k: "<gitlabMM:Pipeline/>")
    monkeypatch.setattr(execution_agent_client, "execute_acceleo", lambda *a, **k: files or {".gitlab-ci.yml": "stages: []\n"})
    return gen_stage({"atl_output": _ATL_SOURCE, "acceleo_output": "[module x]", "psm_output": "<ecore/>", **context})


def test_gen_stage_checks_every_generated_file_without_a_schema_when_the_run_has_no_platform(monkeypatch, _pipeline_checks):
    _, extra = _generate(monkeypatch, {}, files={"a.yml": "a: 1\n", "b.yml": "b: 2\n"})

    assert _pipeline_checks == [("a.yml", None), ("b.yml", None)]
    assert extra["validation"] == {
        "valid": True, "schema_url": None, "schema_sha256": None, "schema_problem": None,
        "files": {"a.yml": PASSING_PIPELINE_CHECKS, "b.yml": PASSING_PIPELINE_CHECKS},
    }


def test_gen_stage_checks_against_the_runs_schema_even_when_docs_left_it_out(monkeypatch, _pipeline_checks):
    fetched = []
    monkeypatch.setattr(retrieval_client, "fetch_schema", lambda url: fetched.append(url) or {"url": url, "content": '{"type":"object"}'})

    _, extra = _generate(monkeypatch, {"schema_url": "https://schemas.example/ci.json", "schema_in_docs": False})

    assert fetched == ["https://schemas.example/ci.json"]
    assert _pipeline_checks == [(".gitlab-ci.yml", '{"type":"object"}')]
    assert extra["validation"]["schema_url"] == "https://schemas.example/ci.json"
    assert extra["validation"]["schema_sha256"] == hashlib.sha256(b'{"type":"object"}').hexdigest()


def test_gen_stage_keeps_its_files_when_the_validator_cannot_check_them(monkeypatch, tmp_path):
    def down(*args):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(validator_agent_client, "validate_pipeline", down)

    output, extra = _generate(monkeypatch, {"run_id": "run-1"})

    assert output == "stages: []\n"
    assert extra["validation"]["valid"] is False
    assert extra["validation"]["files"][".gitlab-ci.yml"]["checks"] == [{
        "id": "checked", "title": "The file could be checked", "status": "fail",
        "details": ["validator-agent did not answer (ConnectError)."],
    }]
    result = json.loads((tmp_path / "runs" / "run-1" / "generation" / "attempt_1" / "result.json").read_text(encoding="utf-8"))
    assert result["issues"][0]["message"].startswith(".gitlab-ci.yml: The file could be checked:")


def test_gen_stage_records_a_failed_check_and_still_completes(monkeypatch, tmp_path):
    monkeypatch.setattr(retrieval_client, "fetch_schema", lambda url: {"url": url, "content": '{"type":"object"}'})
    monkeypatch.setattr(validator_agent_client, "validate_pipeline", lambda *a: _FAILING)

    output, extra = _generate(monkeypatch, {"schema_url": "https://schemas.example/ci.json", "run_id": "run-1"})

    assert output == "stages: []\n"
    assert extra["validation"]["valid"] is False
    result = json.loads((tmp_path / "runs" / "run-1" / "generation" / "attempt_1" / "result.json").read_text(encoding="utf-8"))
    assert result["valid"] is False
    assert result["issues"] == [{
        "severity": "ERROR",
        "message": ".gitlab-ci.yml: The file follows the platform's schema: $: 'steps' is a required property",
    }]
    assert result["validation"]["files"] == {".gitlab-ci.yml": _FAILING}
    manifest = json.loads((tmp_path / "runs" / "run-1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest[-1]["valid"] is False


def test_gen_stage_says_why_a_schema_could_not_be_used(monkeypatch, _pipeline_checks, tmp_path):
    def refuse(url):
        raise AgentServiceError(422, f"{url} answered 404.")

    monkeypatch.setattr(retrieval_client, "fetch_schema", refuse)

    _, extra = _generate(monkeypatch, {"schema_url": "https://schemas.example/gone.json", "run_id": "run-1"})

    assert _pipeline_checks == [(".gitlab-ci.yml", None)]
    assert extra["validation"]["valid"] is True
    assert extra["validation"]["schema_problem"] == "The schema could not be used: https://schemas.example/gone.json answered 404."
    result = json.loads((tmp_path / "runs" / "run-1" / "generation" / "attempt_1" / "result.json").read_text(encoding="utf-8"))
    assert result["issues"] == [{"severity": "WARNING", "message": extra["validation"]["schema_problem"]}]


def test_gen_stage_says_when_retrieval_did_not_answer(monkeypatch, _pipeline_checks):
    def down(url):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr(retrieval_client, "fetch_schema", down)

    _, extra = _generate(monkeypatch, {"schema_url": "https://schemas.example/ci.json"})

    assert "did not answer" in extra["validation"]["schema_problem"]


# --- A run with no schema of its own --------------------------------------------

def _found(urls):
    return [{"name": "CI", "description": "", "url": url, "source": "schemastore"} for url in urls]


def _fetch_all_but(*refused):
    def fetch(url):
        if url in refused:
            raise AgentServiceError(422, f"{url} answered 404.")
        return {"url": url, "content": '{"type":"object"}'}
    return fetch


def test_gen_stage_checks_a_run_without_a_schema_against_the_best_one_found_for_its_platform(monkeypatch, _pipeline_checks):
    asked = []
    monkeypatch.setattr(retrieval_client, "find_schemas", lambda *a: asked.append(a) or _found(["https://schemas.example/best.json", "https://schemas.example/next.json"]))
    monkeypatch.setattr(retrieval_client, "fetch_schema", _fetch_all_but())

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI", "seed_url": "https://docs.gitlab.com/ci/"})

    assert asked == [("GitLab CI", "https://docs.gitlab.com/ci/")]
    assert _pipeline_checks == [(".gitlab-ci.yml", '{"type":"object"}')]
    assert extra["validation"]["schema_url"] == "https://schemas.example/best.json"
    assert extra["validation"]["schema_problem"] is None


def test_gen_stage_checks_against_the_next_match_when_the_best_cannot_be_fetched(monkeypatch, _pipeline_checks):
    monkeypatch.setattr(retrieval_client, "find_schemas", lambda *a: _found(["https://schemas.example/gone.json", "https://schemas.example/copy.json"]))
    monkeypatch.setattr(retrieval_client, "fetch_schema", _fetch_all_but("https://schemas.example/gone.json"))

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI"})

    assert _pipeline_checks == [(".gitlab-ci.yml", '{"type":"object"}')]
    assert extra["validation"]["schema_url"] == "https://schemas.example/copy.json"
    assert extra["validation"]["schema_problem"] is None


def test_gen_stage_says_why_when_no_match_found_can_be_fetched(monkeypatch, _pipeline_checks):
    urls = ["https://schemas.example/gone.json", "https://schemas.example/also-gone.json"]
    monkeypatch.setattr(retrieval_client, "find_schemas", lambda *a: _found(urls))
    monkeypatch.setattr(retrieval_client, "fetch_schema", _fetch_all_but(*urls))

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI"})

    assert _pipeline_checks == [(".gitlab-ci.yml", None)]
    assert extra["validation"]["schema_url"] == "https://schemas.example/gone.json"
    assert extra["validation"]["schema_sha256"] is None
    assert extra["validation"]["schema_problem"] == "The schema could not be used: https://schemas.example/gone.json answered 404."


def test_gen_stage_looks_nothing_up_for_a_run_with_its_own_schema(monkeypatch):
    def find(*args):
        raise AssertionError("looked up a schema the run already has")

    monkeypatch.setattr(retrieval_client, "find_schemas", find)
    monkeypatch.setattr(retrieval_client, "fetch_schema", _fetch_all_but())

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI", "schema_url": "https://schemas.example/ci.json"})

    assert extra["validation"]["schema_url"] == "https://schemas.example/ci.json"


def test_gen_stage_looks_nothing_up_for_a_mock_run(monkeypatch, _pipeline_checks):
    def find(*args):
        raise AssertionError("a mock run made a lookup")

    monkeypatch.setattr(retrieval_client, "find_schemas", find)

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI", "mock": True})

    assert _pipeline_checks == [(".gitlab-ci.yml", None)]
    assert extra["validation"]["schema_url"] is None


def test_gen_stage_checks_without_a_schema_when_none_is_found_for_its_platform(monkeypatch, _pipeline_checks):
    monkeypatch.setattr(retrieval_client, "find_schemas", lambda *a: [])

    _, extra = _generate(monkeypatch, {"platform_description": "Jenkins"})

    assert _pipeline_checks == [(".gitlab-ci.yml", None)]
    assert extra["validation"]["schema_url"] is None
    assert extra["validation"]["schema_problem"] is None


@pytest.mark.parametrize("failure, reason", [
    (AgentServiceError(502, "the model did not answer."), "the model did not answer."),
    (httpx.ConnectError("refused"), "the lookup failed (ConnectError)."),
])
def test_gen_stage_says_why_no_schema_could_be_looked_up(monkeypatch, _pipeline_checks, failure, reason):
    def find(*args):
        raise failure

    monkeypatch.setattr(retrieval_client, "find_schemas", find)

    _, extra = _generate(monkeypatch, {"platform_description": "GitLab CI"})

    assert _pipeline_checks == [(".gitlab-ci.yml", None)]
    assert extra["validation"]["valid"] is True
    assert extra["validation"]["schema_problem"] == f"No schema could be looked up for the platform: {reason}"
