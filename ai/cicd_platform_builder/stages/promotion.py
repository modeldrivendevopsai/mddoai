"""What the stages' promote actions record about the rules a person made permanent.

A person submits a list of rules, and the stage's agent keeps each one once: a rule
that was already permanent is not added again. The run records only the rules that
were new, so what it says was made permanent is what changed, and so the chart's
count does not grow by a rule that was there already.
"""


def newly_permanent(before: list[str], submitted: list[str]) -> list[str]:
    """The submitted rules the agent did not already have, each once, in the order given."""
    known = set(before)
    return [rule for rule in dict.fromkeys(submitted) if rule not in known]


def record_promotion(run, stage: str, before: list[str], submitted: list[str]) -> None:
    """Records the rules made permanent as a `constraints_promoted` event, unless none of
    them was new, in which case nothing was made permanent and nothing is recorded."""
    added = newly_permanent(before, submitted)
    if added:
        run.record_event("constraints_promoted", stage, {"constraints": added})
