import { StatusPill } from './StatusPill';
import type { StatusPillVariant } from './StatusPill';
import './pipeline-checks.css';

// Local, structurally-matching copy of validator-agent's checklist entry
// (POST /validate/pipeline): this package never imports a consumer's types, so
// each consumer's own type just has to satisfy this shape.
export interface PipelineCheck {
  id: string;
  title: string;
  status: 'pass' | 'fail' | 'skipped';
  details: string[];
}

const CHECK_PILL: Record<PipelineCheck['status'], { variant: StatusPillVariant; label: string }> = {
  pass: { variant: 'success', label: 'Passed' },
  fail: { variant: 'danger', label: 'Failed' },
  skipped: { variant: 'info', label: 'Skipped' },
};

/**
 * PipelineChecks: a plain-language checklist for a generated pipeline file,
 * not a raw parser dump. Each row says what was checked, and a failing row
 * lists what to look at, a skipped one why it was not made.
 */
export function PipelineChecks({ checks }: { checks: PipelineCheck[] }) {
  return (
    <ul className="mdd-checks">
      {checks.map((check) => (
        <li key={check.id}>
          <div className="mdd-checks__head">
            <StatusPill variant={CHECK_PILL[check.status].variant}>{CHECK_PILL[check.status].label}</StatusPill>
            <span>{check.title}</span>
          </div>
          {check.details.length > 0 && (
            <ul className="mdd-checks__details">
              {check.details.map((detail, index) => (
                <li key={index}>{detail}</li>
              ))}
            </ul>
          )}
        </li>
      ))}
    </ul>
  );
}
