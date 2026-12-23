"""Settings that must agree across services are separate constants, one in each service. This
pins them: a limit one service holds must not be above what the service behind it accepts, and a
caller's timeout must outlast the work it waits for."""
import ast
import operator
from pathlib import Path

import yaml

AI_DIR = Path(__file__).resolve().parents[1]

_OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


def _fold(node: ast.AST):
    """A number written as a literal or as arithmetic on literals, such as 512 * 1024."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
        return _OPERATORS[type(node.op)](_fold(node.left), _fold(node.right))
    raise AssertionError(f"not a plain number: {ast.unparse(node)}")


def _constant(path: Path, name: str):
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id == name for target in node.targets):
            return _fold(node.value)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name and node.value:
            return _fold(node.value)
    raise AssertionError(f"{name} is not set in {path}")


def test_the_validator_accepts_every_pipeline_the_generator_may_produce():
    generator = _constant(AI_DIR / "pipeline_generator" / "settings.py", "MAX_PIPELINE_BYTES")
    validator = _constant(AI_DIR / "validator_agent" / "main.py", "MAX_PIPELINE_BYTES")

    assert validator >= generator


def test_a_caller_waits_longer_for_the_validator_than_the_validator_waits_for_its_own_work():
    caller = _constant(AI_DIR / "clients" / "validator_agent_client.py", "VALIDATE_TIMEOUT")
    service = _constant(AI_DIR / "validator_agent" / "validator_runner.py", "TIMEOUT_SECONDS")

    assert caller > service


def test_a_caller_waits_longer_for_the_execution_agent_than_it_waits_for_its_own_work():
    caller = _constant(AI_DIR / "clients" / "execution_agent_client.py", "EXECUTE_TIMEOUT")
    service = _constant(AI_DIR / "execution_agent" / "execution_runner.py", "TIMEOUT_SECONDS")

    assert caller > service


def test_the_journal_accepts_every_upload_a_prompt_agent_accepts():
    journal = _constant(AI_DIR / "journal" / "settings.py", "MAX_UPLOAD_BYTES")

    for agent in ("psm_agent", "atl_agent", "acceleo_agent"):
        assert journal >= _constant(AI_DIR / agent / "prompt_settings.py", "MAX_UPLOAD_BYTES"), agent


def _retrieval_setting(name: str):
    return yaml.safe_load((AI_DIR / "retrieval" / "config.yaml").read_text(encoding="utf-8"))[name]


def test_the_validator_accepts_every_schema_retrieval_may_return():
    retrieval = _retrieval_setting("MAX_SCHEMA_BYTES")
    validator = _constant(AI_DIR / "validator_agent" / "main.py", "MAX_CONTENT_BYTES")

    assert validator >= retrieval


def test_a_schema_lookup_waits_longer_at_each_caller_than_the_work_behind_it():
    catalog_and_ranking = _retrieval_setting("SCHEMA_FETCH_TIMEOUT") + _retrieval_setting("SCHEMA_RANKING_TIMEOUT")
    retrieval_caller = _constant(AI_DIR / "clients" / "retrieval_client.py", "SCHEMA_TIMEOUT")
    builder_caller = _constant(AI_DIR / "clients" / "cicd_platform_builder_client.py", "SCHEMA_FIND_TIMEOUT")

    assert builder_caller > retrieval_caller > catalog_and_ranking


def test_a_pdf_upload_waits_longer_than_reading_the_pdf_and_keeping_its_text():
    caller = _constant(AI_DIR / "clients" / "cicd_platform_builder_client.py", "PDF_UPLOAD_TIMEOUT")
    reading = _constant(AI_DIR / "clients" / "retrieval_client.py", "CONVERT_PDF_TIMEOUT")
    keeping = _constant(AI_DIR / "clients" / "journal_client.py", "UPLOAD_TIMEOUT")

    assert caller > reading + keeping


def test_a_pdf_upload_fits_the_ui_body_size_set_for_attachments():
    retrieval = _retrieval_setting("MAX_PDF_BYTES")

    assert retrieval <= _constant(AI_DIR / "journal" / "settings.py", "MAX_UPLOAD_BYTES")
