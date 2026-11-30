import { useId } from 'react';
import { AttemptChart, outcomeOfCall } from 'design-system';
import type { ChartAttempt } from 'design-system';
import { STAGE_LABELS } from 'orchestrator-types';
import type { StageCall, StageEvolution } from 'orchestrator-types';

function chartOf(calls: StageCall[]): ChartAttempt[] {
  return calls.map((call) => ({
    number: call.attempt_n,
    rounds: call.rounds,
    given: call.given,
    learned: call.learned,
    promoted: call.promoted,
    outcome: outcomeOfCall(call.outcome, call.attempt_n !== null),
    mock: call.mock,
  }));
}

/**
 * One stage of a run: its drafts as a row of boxes, oldest on the left, so a reader sees
 * the tries fall (or not) as the stage is given more. A chip on a box or an arrow opens the
 * rules behind its number. Rules added since the last draft, which no draft has started
 * with, hang off the end of the row.
 */
export function StageAttempts({ stage }: { stage: StageEvolution }) {
  const headingId = useId();
  const label = STAGE_LABELS[stage.stage];
  return (
    <section className="mdd-platform-evolution__stage" aria-labelledby={headingId}>
      <h3 id={headingId} className="mdd-platform-evolution__stage-name">
        {label}
      </h3>
      <AttemptChart attempts={chartOf(stage.calls)} waiting={stage.waiting} label={label} />
    </section>
  );
}
