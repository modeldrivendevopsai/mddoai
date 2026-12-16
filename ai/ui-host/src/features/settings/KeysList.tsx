import { useState } from 'react';
import type { FormEvent } from 'react';
import { Button } from 'design-system';
import type { ApiKey, ChainEntry } from 'orchestrator-types';
import { changeKey, deleteKey } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { messageOf } from '../platforms/messageOf';
import { KeyHint, Unreadable } from './KeyHint';

interface KeysListProps {
  keys: ApiKey[];
  chain: ChainEntry[];
  pending: boolean;
  change: <T>(action: () => Promise<T>) => Promise<T>;
}

/**
 * The provider keys: each one's name, provider, last few characters and how
 * many chain entries use it. A key's secret can be replaced in place, which
 * every entry using it picks up at once. Deleting a key also removes its
 * chain entries, so it asks first and says how many.
 */
export function KeysList({ keys, chain, pending, change }: KeysListProps) {
  const copy = SETTINGS_COPY.keys;
  const [replacing, setReplacing] = useState<string | null>(null);
  const [secret, setSecret] = useState('');
  const [confirming, setConfirming] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = (action: () => Promise<unknown>) => {
    setError(null);
    return change(action).catch((err) => {
      setError(messageOf(err, SETTINGS_COPY.actionFailed));
      throw err;
    });
  };

  const save = (event: FormEvent, keyId: string) => {
    event.preventDefault();
    if (!secret) return;
    run(() => changeKey(keyId, { secret }))
      .then(() => {
        setReplacing(null);
        setSecret('');
      })
      .catch(() => undefined);
  };

  if (keys.length === 0) return <p className="mdd-settings__hint">{copy.empty}</p>;

  const usedBy = (keyId: string) => chain.filter((entry) => entry.key_id === keyId).length;

  return (
    <>
      {error && (
        <p className="mdd-settings__error" role="alert">
          {error}
        </p>
      )}
      <div className="mdd-settings__table-wrap">
        <table className="mdd-settings__table">
          <thead>
            <tr>
              <th scope="col">{copy.columns.label}</th>
              <th scope="col">{copy.columns.provider}</th>
              <th scope="col">{copy.columns.hint}</th>
              <th scope="col">{copy.columns.usedBy}</th>
              <th scope="col">
                <span className="mdd-settings__visually-hidden">{copy.columns.actions}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {keys.map((key) => {
              const count = usedBy(key.id);
              return (
                <tr key={key.id}>
                  <th scope="row">{key.label}</th>
                  <td className="mdd-settings__mono">{key.provider}</td>
                  <td>
                    <KeyHint hint={key.hint} />
                    {!key.readable && <Unreadable />}
                  </td>
                  <td>{copy.usedBy(count)}</td>
                  <td className="mdd-settings__actions">
                    {replacing === key.id ? (
                      <form className="mdd-settings__inline-form" onSubmit={(event) => save(event, key.id)}>
                        <input
                          type="password"
                          className="mdd-settings__input mdd-settings__input--sm mdd-settings__mono"
                          aria-label={copy.newSecret}
                          placeholder={copy.newSecret}
                          autoComplete="off"
                          value={secret}
                          autoFocus
                          onChange={(event) => setSecret(event.target.value)}
                        />
                        <Button type="submit" size="sm" disabled={pending || !secret}>
                          {copy.save}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => {
                            setReplacing(null);
                            setSecret('');
                          }}
                        >
                          {copy.cancel}
                        </Button>
                      </form>
                    ) : confirming === key.id ? (
                      <span className="mdd-settings__confirm" role="group" aria-label={copy.confirmDelete(count)}>
                        {copy.confirmDelete(count)}
                        <Button
                          variant="danger"
                          size="sm"
                          disabled={pending}
                          onClick={() => {
                            setConfirming(null);
                            run(() => deleteKey(key.id)).catch(() => undefined);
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
                        <Button
                          variant="secondary"
                          size="sm"
                          aria-label={copy.replaceOf(key.label)}
                          disabled={pending}
                          onClick={() => {
                            setConfirming(null);
                            setSecret('');
                            setReplacing(key.id);
                          }}
                        >
                          {copy.replace}
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          aria-label={copy.deleteOf(key.label)}
                          disabled={pending}
                          onClick={() => {
                            setReplacing(null);
                            setConfirming(key.id);
                          }}
                        >
                          {copy.delete}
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
