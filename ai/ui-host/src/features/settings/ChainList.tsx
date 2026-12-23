import { useState } from 'react';
import { Button, Icon, StatusPill } from 'design-system';
import type { ChainEntry, EntryCheck } from 'orchestrator-types';
import { changeEntry, deleteEntry, reorderChain, testChainEntry } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { messageOf } from '../platforms/messageOf';
import { KeyHint, Unreadable } from './KeyHint';

interface ChainListProps {
  chain: ChainEntry[];
  pending: boolean;
  change: <T>(action: () => Promise<T>) => Promise<T>;
}

// The ids in their new order, with the entry at `from` moved to `to`.
function moved(chain: ChainEntry[], from: number, to: number): string[] {
  const ids = chain.map((entry) => entry.id);
  const [id] = ids.splice(from, 1);
  ids.splice(to, 0, id);
  return ids;
}

const ICON_SIZE = 14;

/**
 * The chain ai-layer tries from top to bottom: each entry's model and key,
 * whether it is on, and what can be done to it. Moving, switching and
 * removing change the chain at once; Test makes one tiny real call through
 * the entry alone and shows how it went on the row. Removing asks first, in
 * the row itself.
 */
export function ChainList({ chain, pending, change }: ChainListProps) {
  const copy = SETTINGS_COPY.chain;
  const [checks, setChecks] = useState<Record<string, EntryCheck | 'running'>>({});
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = (action: () => Promise<unknown>) => {
    setError(null);
    change(action).catch((err) => setError(messageOf(err, SETTINGS_COPY.actionFailed)));
  };

  const test = (entry: ChainEntry) => {
    setChecks((c) => ({ ...c, [entry.id]: 'running' }));
    testChainEntry(entry.id)
      .then((result) => setChecks((c) => ({ ...c, [entry.id]: result })))
      .catch((err) =>
        setChecks((c) => ({ ...c, [entry.id]: { ok: false, error: messageOf(err, SETTINGS_COPY.actionFailed) } }))
      );
  };

  if (chain.length === 0) return <p className="mdd-settings__hint">{copy.empty}</p>;

  return (
    <>
      {!chain.some((entry) => entry.enabled) && (
        <p className="mdd-settings__warning" role="alert">
          {copy.allOff}
        </p>
      )}
      {error && (
        <p className="mdd-settings__error" role="alert">
          {error}
        </p>
      )}
      <div className="mdd-settings__table-wrap">
        <table className="mdd-settings__table">
          <thead>
            <tr>
              <th scope="col">{copy.columns.position}</th>
              <th scope="col">{copy.columns.model}</th>
              <th scope="col">{copy.columns.key}</th>
              <th scope="col">{copy.columns.status}</th>
              <th scope="col">
                <span className="mdd-settings__visually-hidden">{copy.columns.actions}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {chain.map((entry, index) => {
              const check = checks[entry.id];
              return (
                <tr key={entry.id} className={entry.enabled ? undefined : 'is-off'}>
                  <td className="mdd-settings__position">{index + 1}</td>
                  <th scope="row">
                    <span className="mdd-settings__mono">{entry.model}</span>
                    {check && check !== 'running' && (
                      <span className="mdd-settings__check" title={check.error}>
                        <StatusPill variant={check.ok ? 'success' : 'danger'}>
                          {check.ok ? copy.works : copy.failed}
                        </StatusPill>
                        {!check.ok && check.error && <span className="mdd-settings__check-error">{check.error}</span>}
                      </span>
                    )}
                  </th>
                  <td>
                    {entry.key_label} <KeyHint hint={entry.hint} />
                    {!entry.readable && <Unreadable />}
                  </td>
                  <td>
                    <button
                      type="button"
                      className={`mdd-settings__switch${entry.enabled ? ' is-on' : ''}`}
                      role="switch"
                      aria-checked={entry.enabled}
                      aria-label={copy.use(entry.model)}
                      disabled={pending}
                      onClick={() => run(() => changeEntry(entry.id, { enabled: !entry.enabled }))}
                    >
                      <span className="mdd-settings__switch-knob" aria-hidden="true" />
                      {entry.enabled ? copy.on : copy.off}
                    </button>
                  </td>
                  <td className="mdd-settings__actions">
                    {confirming === entry.id ? (
                      <span className="mdd-settings__confirm" role="group" aria-label={copy.confirmRemove}>
                        {copy.confirmRemove}
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={pending}
                          onClick={() => {
                            setConfirming(null);
                            run(() => deleteEntry(entry.id));
                          }}
                        >
                          {copy.confirmYes}
                        </Button>
                        <Button variant="ghost" size="sm" onClick={() => setConfirming(null)}>
                          {copy.confirmNo}
                        </Button>
                      </span>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="mdd-settings__icon-button"
                          aria-label={copy.moveUp(entry.model)}
                          title={copy.moveUp(entry.model)}
                          disabled={pending || index === 0}
                          onClick={() => run(() => reorderChain(moved(chain, index, index - 1)))}
                        >
                          <Icon name="ArrowUp" size={ICON_SIZE} />
                        </button>
                        <button
                          type="button"
                          className="mdd-settings__icon-button"
                          aria-label={copy.moveDown(entry.model)}
                          title={copy.moveDown(entry.model)}
                          disabled={pending || index === chain.length - 1}
                          onClick={() => run(() => reorderChain(moved(chain, index, index + 1)))}
                        >
                          <Icon name="ArrowDown" size={ICON_SIZE} />
                        </button>
                        <Button
                          variant="secondary"
                          size="sm"
                          aria-label={copy.testOf(entry.model)}
                          disabled={check === 'running'}
                          onClick={() => test(entry)}
                        >
                          {check === 'running' ? copy.testing : copy.test}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={copy.removeOf(entry.model)}
                          disabled={pending}
                          onClick={() => setConfirming(entry.id)}
                        >
                          {copy.remove}
                        </Button>
                      </>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </>
  );
}
