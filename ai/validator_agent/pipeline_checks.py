"""Validation of a generated pipeline file: a short, plain-language checklist
rather than a raw parser dump, since the reader is not a DevOps engineer.

Pure Python, no JVM, and no knowledge of any platform. The file is read once
and every check works on that reading. The checks made are that the file is
valid YAML and, when the caller gives the platform's JSON Schema, that it
follows that schema. A file that is not YAML cannot be checked, which is
reported as skipped, never as passed, and so is a schema check on YAML that
cannot be read.
"""
import schema_check
from check_results import PipelineValidation, check, skipped
from yaml_reader import read_yaml

# The file endings a pipeline can be checked as YAML for.
_YAML_SUFFIXES = (".yml", ".yaml")


def check_pipeline(content: str, filename: str, platform_schema: str | None = None) -> PipelineValidation:
    """The checklist for a generated file. `filename` says whether it is YAML.
    `platform_schema` is the platform's JSON Schema as JSON text, if any."""
    if not filename.lower().endswith(_YAML_SUFFIXES):
        return {"valid": True, "checks": [skipped("format", "The file can be checked", ["Only YAML pipeline files can be checked."])]}
    data, problem = read_yaml(content)
    checks = [check("yaml", "The file is valid YAML", [problem] if problem else [])]
    if platform_schema is not None:
        if problem:
            checks.append(skipped(schema_check.CHECK_ID, schema_check.TITLE, ["The file is not valid YAML."]))
        else:
            checks.append(schema_check.check_schema(data, platform_schema))
    return {"valid": all(entry["status"] != "fail" for entry in checks), "checks": checks}
