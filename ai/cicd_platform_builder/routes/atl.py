"""atl-stage-specific routes: two different kinds of real HTTP surface,
kept in one file since both are atl's own, neither generic enough for
core.py nor big enough yet to split further. Mirrors routes/psm.py, minus
resolve-mode (there's no generation-vs-knowledge-mode duality for atl).

1. Thin pass-throughs to atl_agent's own real prompt-constraints capability
   (clients/atl_agent_client.py), the same "cicd_platform_builder proxies,
   atl_agent owns the actual data" shape stages/atl/agent.py's own real
   /generate call already uses. No run awareness at all: a prompt-constraints set
   is editable any time, independent of any one run.
2. promote_constraints, which IS run-aware (stages/atl/actions.py), the
   real HTTP target for turning a verified run's own live corrections into
   atl_agent's permanent config.
"""
from fastapi import APIRouter, HTTPException, UploadFile
from pydantic import BaseModel

from clients import atl_agent_client

from cicd_platform_builder import runs
from cicd_platform_builder.stages.atl import actions

router = APIRouter(prefix="/atl")

_BUSY_DETAIL = "A stage is still running, try again shortly."


class SaveConfigRequest(BaseModel):
    # No system_prompt field: a config's own first "text" attachment IS
    # the system message (see atl_agent's own PromptConstraintsBody, the real
    # schema this pass-through mirrors). No learned_constraints field
    # either: those live in their own separate, never-reverted store, not
    # in what Save/Preview's own body carries.
    attachments: list[dict]


class LearnedConstraintsRequest(BaseModel):
    constraints: list[str]


class RemoveLearnedConstraintRequest(BaseModel):
    constraint: str


class ReorderLearnedConstraintsRequest(BaseModel):
    constraints: list[str]


class PromoteConstraintsRequest(BaseModel):
    constraints: list[str]


@router.get("/prompt-constraints/{name}")
def get_prompt_constraints_endpoint(name: str):
    return atl_agent_client.get_prompt_constraints(name)


@router.put("/prompt-constraints/{name}")
def save_prompt_constraints_endpoint(name: str, request: SaveConfigRequest):
    return atl_agent_client.save_prompt_constraints(name, request.model_dump())


@router.get("/prompt-constraints/{name}/history")
def prompt_constraints_history_endpoint(name: str):
    return {"versions": atl_agent_client.get_prompt_constraints_history(name)}


@router.get("/prompt-constraints/{name}/diff")
def prompt_constraints_diff_endpoint(name: str, a: str, b: str):
    return atl_agent_client.diff_prompt_constraints_versions(name, a, b)


@router.post("/prompt-constraints/{name}/restore/{version}")
def restore_prompt_constraints_endpoint(name: str, version: str):
    return atl_agent_client.restore_prompt_constraints_version(name, version)


@router.get("/prompt-constraints/{name}/check-references")
def check_prompt_constraints_references_endpoint(name: str):
    return {"broken": atl_agent_client.check_prompt_constraints_references(name)}


@router.post("/prompt-constraints/{name}/preview")
def preview_prompt_constraints_endpoint(name: str, request: SaveConfigRequest | None = None):
    return atl_agent_client.preview_prompt_constraints(name, request.model_dump() if request is not None else None)


@router.post("/prompt-constraints/{name}/learned-constraints")
def add_learned_constraints_endpoint(name: str, request: LearnedConstraintsRequest):
    return atl_agent_client.add_learned_constraints(name, request.constraints)


@router.delete("/prompt-constraints/{name}/learned-constraints")
def remove_learned_constraint_endpoint(name: str, request: RemoveLearnedConstraintRequest):
    return atl_agent_client.remove_learned_constraint(name, request.constraint)


@router.put("/prompt-constraints/{name}/learned-constraints/reorder")
def reorder_learned_constraints_endpoint(name: str, request: ReorderLearnedConstraintsRequest):
    return atl_agent_client.reorder_learned_constraints(name, request.constraints)


@router.get("/available-files")
def available_files_endpoint():
    return {"files": atl_agent_client.list_available_files()}


@router.post("/attachment-uploads")
async def upload_attachment_endpoint(file: UploadFile):
    content = await file.read()
    return {"path": atl_agent_client.upload_attachment_file(file.filename or "upload", content)}


@router.post("/promote-constraints")
def promote_constraints_endpoint(request: PromoteConstraintsRequest):
    """Promotes constraints from the current run's own latest, real,
    successfully-validated atl result into atl_agent's permanent config -
    the real HTTP target for a human clicking "Make permanent" in the UI. 409 while a stage is running (the "latest
    result" this reads could be mid-write); 400 when there's no verified
    result to promote from (see actions.promote_constraints's own
    docstring for the exact gate)."""
    if runs.current().busy:
        raise HTTPException(status_code=409, detail=_BUSY_DETAIL)
    try:
        return actions.promote_constraints(runs.current(), request.constraints)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
