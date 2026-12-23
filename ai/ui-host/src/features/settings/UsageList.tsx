import { useEffect, useState } from 'react';
import { Button } from 'design-system';
import type { ChainEntry, UsageRow } from 'orchestrator-types';
import { getUsage } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { timeAgo } from '../generate/format';
import { messageOf } from '../platforms/messageOf';

interface UsageListProps {
  // Puts the rows in chain order, top first; entries removed since go last.
  chain: ChainEntry[];
}

const COUNT = new Intl.NumberFormat('en');

// Rows in chain order, then the entries no longer in it, busiest first.
function inChainOrder(rows: UsageRow[], chain: ChainEntry[]): UsageRow[] {
  const position = new Map(chain.map((entry, index) => [entry.id, index]));
  const rank = (row: UsageRow) => position.get(row.entry_id) ?? chain.length;
  return [...rows].sort((a, b) => rank(a) - rank(b) || b.calls - a.calls);
}

/**
 * How each chain entry has done over a range: calls, how many succeeded, how
 * many hit a rate limit, had their key refused or failed otherwise, tokens,
 * average time and the latest error. Every try counts, so a busy free tier
 * shows its rate limits even when the chain fell through to the next entry.
 */
export function UsageList({ chain }: UsageListProps) {
  const copy = SETTINGS_COPY.usage;
  const [hours, setHours] = useState<number | null>(copy.ranges[0].hours);
  // The answer, with the range it was for, so a late answer for a range no
  // longer picked is never shown.
  const [usage, setUsage] = useState<{ hours: number | null; rows: UsageRow[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloads, setReloads] = useState(0);

  useEffect(() => {
    let current = true;
    getUsage(hours)
      .then((rows) => {
        if (!current) return;
        setUsage({ hours, rows });
        setError(null);
      })
      .catch((err) => current && setError(messageOf(err, copy.loadFailed)));
    return () => {
      current = false;
    };
  }, [hours, reloads, copy.loadFailed]);

  const rows = usage && usage.hours === hours ? inChainOrder(usage.rows, chain) : null;
  // The model as the chain names it ("gemini/gemini-2.5-flash"); a call records
  // it without its provider, so an entry removed since shows that instead.
  const modelOf = (row: UsageRow) => chain.find((entry) => entry.id === row.entry_id)?.model ?? row.model;
  const sum = (pick: (row: UsageRow) => number) => (rows ?? []).reduce((total, row) => total + pick(row), 0);

  let body;
  if (error) {
    body = (
      <p className="mdd-settings__error" role="alert">
        {error}
      </p>
    );
  } else if (rows === null) {
    body = (
      <p className="mdd-settings__hint" role="status">
        {copy.loading}
      </p>
    );
  } else if (rows.length === 0) {
    body = <p className="mdd-settings__hint">{copy.empty}</p>;
  } else {
    body = (
      <>
        <p className="mdd-settings__usage-total">
          {copy.total(
            sum((r) => r.calls),
            sum((r) => r.rate_limited),
            sum((r) => r.auth_failed + r.other_failed)
          )}
        </p>
        <div className="mdd-settings__table-wrap">
          <table className="mdd-settings__table mdd-settings__usage">
            <thead>
              <tr>
                <th scope="col">{copy.columns.model}</th>
                <th scope="col" className="is-number">{copy.columns.calls}</th>
                <th scope="col" className="is-number">{copy.columns.succeeded}</th>
                <th scope="col" className="is-number">{copy.columns.rateLimited}</th>
                <th scope="col" className="is-number">{copy.columns.authFailed}</th>
                <th scope="col" className="is-number">{copy.columns.otherFailed}</th>
                <th scope="col" className="is-number">{copy.columns.tokens}</th>
                <th scope="col" className="is-number">{copy.columns.latency}</th>
                <th scope="col">{copy.columns.lastError}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.entry_id} className={row.in_chain ? undefined : 'is-off'}>
                  <th scope="row">
                    <span className="mdd-settings__mono">{modelOf(row)}</span>
                    <span className="mdd-settings__usage-key">{row.in_chain ? row.key_label : copy.removed}</span>
                  </th>
                  <td className="is-number">{COUNT.format(row.calls)}</td>
                  <td className="is-number">{COUNT.format(row.succeeded)}</td>
                  <td className={`is-number${row.rate_limited ? ' is-warning' : ''}`}>{COUNT.format(row.rate_limited)}</td>
                  <td className={`is-number${row.auth_failed ? ' is-danger' : ''}`}>{COUNT.format(row.auth_failed)}</td>
                  <td className={`is-number${row.other_failed ? ' is-danger' : ''}`}>{COUNT.format(row.other_failed)}</td>
                  <td className="is-number">
                    {COUNT.format(row.input_tokens)} / {COUNT.format(row.output_tokens)}
                  </td>
                  <td className="is-number">{row.avg_latency_ms === null ? copy.none : copy.seconds(row.avg_latency_ms)}</td>
                  <td>
                    {row.last_error && row.last_error_at ? (
                      <span className="mdd-settings__usage-error" title={row.last_error}>
                        <span className="mdd-settings__usage-when">{timeAgo(row.last_error_at)}</span>
                        <span className="mdd-settings__check-error">{row.last_error}</span>
                      </span>
                    ) : (
                      copy.none
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </>
    );
  }

  return (
    <>
      <div className="mdd-settings__usage-bar">
        <div className="mdd-settings__segmented" role="group" aria-label={copy.rangeLabel}>
          {copy.ranges.map((range) => (
            <button
              key={range.label}
              type="button"
              aria-pressed={range.hours === hours}
              onClick={() => setHours(range.hours)}
            >
              {range.label}
            </button>
          ))}
        </div>
        <Button variant="ghost" size="sm" icon="RefreshCw" onClick={() => setReloads((n) => n + 1)}>
          {copy.refresh}
        </Button>
      </div>
      {body}
    </>
  );
}
