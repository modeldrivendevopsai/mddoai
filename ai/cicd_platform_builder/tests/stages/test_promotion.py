"""stages/promotion.py unit tests, and that atl and acceleo record only the rules that were new,
as psm does (see test_psm_actions.py). No real HTTP call: the agent clients are mocked.
"""
from unittest.mock import patch

import pytest

from clients import acceleo_agent_client, atl_agent_client
from cicd_platform_builder import pipeline
from cicd_platform_builder.stages.acceleo.actions import promote_constraints as promote_acceleo
from cicd_platform_builder.stages.atl.actions import promote_constraints as promote_atl
from cicd_platform_builder.stages.promotion import newly_permanent


def test_newly_permanent_leaves_out_rules_already_there_and_repeats():
    assert newly_permanent(["a", "b"], ["b", "c", "a", "c", "d"]) == ["c", "d"]


def test_newly_permanent_is_empty_when_nothing_is_new():
    assert newly_permanent(["a"], ["a", "a"]) == []
    assert newly_permanent([], []) == []


@pytest.mark.parametrize(
    "stage, client, promote",
    [("atl", atl_agent_client, promote_atl), ("acceleo", acceleo_agent_client, promote_acceleo)],
)
def test_atl_and_acceleo_record_only_the_new_rules(stage, client, promote):
    run = pipeline.IntegrationRun()
    run.current_stage_index = pipeline.STAGES.index(stage)
    run.event_log.events.append({"type": "call_completed", "stage": stage, "data": {"validation": {"valid": True}}})

    with patch.object(client, "get_prompt_constraints", return_value={"learned_constraints": ["old"]}), patch.object(
        client, "add_learned_constraints", return_value={}
    ) as mock_add:
        promote(run, ["old", "new"])

    # The agent is still given everything: it keeps each rule once on its own.
    mock_add.assert_called_once_with("generation", ["old", "new"])
    promoted = [e for e in run.events if e["type"] == "constraints_promoted"]
    assert [(e["stage"], e["data"]["constraints"]) for e in promoted] == [(stage, ["new"])]
