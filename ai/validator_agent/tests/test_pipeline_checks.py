"""pipeline_checks.py: the checklist for a generated file. Real YAML in, nothing
mocked."""
import pytest

from check_results import MAX_DETAILS, check
from pipeline_checks import check_pipeline


def _statuses(result):
    return {entry["id"]: entry["status"] for entry in result["checks"]}


def test_a_file_that_parses_as_yaml_passes():
    result = check_pipeline("stages: [build]\nbuild-job:\n  stage: build\n  script: [make]\n", ".gitlab-ci.yml")

    assert result == {
        "valid": True,
        "checks": [
            {"id": "yaml", "title": "The file is valid YAML", "status": "pass", "details": []},
        ],
    }


def test_yaml_that_does_not_parse_fails_and_says_which_line():
    result = check_pipeline("stages: [build\n", ".gitlab-ci.yml")

    assert result["valid"] is False
    assert _statuses(result) == {"yaml": "fail"}
    assert "line" in result["checks"][0]["details"][0]


def test_a_job_named_twice_is_a_failed_yaml_check_that_names_it():
    result = check_pipeline("build-job:\n  script: [a]\nbuild-job:\n  script: [b]\n", ".gitlab-ci.yml")

    assert result["valid"] is False
    assert _statuses(result) == {"yaml": "fail"}
    assert "build-job" in result["checks"][0]["details"][0]


def test_a_file_the_reader_cannot_handle_is_a_failed_check_not_an_error():
    result = check_pipeline("a: " + "9" * 5000 + "\n", ".yml")

    assert result["valid"] is False
    assert _statuses(result) == {"yaml": "fail"}


def test_the_check_is_by_the_files_ending_not_its_name():
    assert check_pipeline("a: b\n", "workflow.YAML")["checks"][0]["status"] == "pass"


def test_a_file_that_is_not_yaml_is_skipped_as_a_whole_not_passed():
    result = check_pipeline("pipeline { }", "Jenkinsfile")

    assert result["valid"] is True
    assert _statuses(result) == {"format": "skipped"}


@pytest.mark.parametrize("content", ["", "   \n", "# only a comment\n"], ids=["empty", "blank", "comment"])
def test_a_file_with_nothing_in_it_is_still_valid_yaml(content):
    assert check_pipeline(content, ".yml")["valid"] is True


def test_the_schema_check_runs_only_on_valid_yaml():
    assert check_pipeline("a: [b\n", ".yml", '{"type": "object"}')["checks"][1]["details"] == ["The file is not valid YAML."]
    assert check_pipeline("a: b\n", ".yml", '{"type": "array"}')["valid"] is False


def test_a_check_with_many_problems_lists_only_the_first_few():
    entry = check("many", "A check", [f"problem {n}" for n in range(MAX_DETAILS + 5)])

    assert entry["status"] == "fail"
    assert entry["details"] == [f"problem {n}" for n in range(MAX_DETAILS)]
