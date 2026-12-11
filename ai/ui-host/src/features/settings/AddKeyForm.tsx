import { useEffect, useId, useState } from 'react';
import type { FormEvent } from 'react';
import { Button } from 'design-system';
import type { ApiKey } from 'orchestrator-types';
import { addKey, getProviderTypes } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { messageOf } from '../platforms/messageOf';

interface AddKeyFormProps {
  pending: boolean;
  change: <T>(action: () => Promise<T>) => Promise<T>;
  // Told about the key once it is stored, so it can be put in the chain next.
  onAdded: (key: ApiKey) => void;
}

/**
 * Stores a new provider key: any provider LiteLLM supports, a name to tell it
 * apart from other keys of that provider, and the secret, which never comes
 * back. A key does nothing until a chain entry uses it.
 */
export function AddKeyForm({ pending, change, onAdded }: AddKeyFormProps) {
  const copy = SETTINGS_COPY.addKey;
  const ids = { provider: useId(), label: useId(), secret: useId() };
  const [providers, setProviders] = useState<string[]>([]);
  const [provider, setProvider] = useState('');
  const [label, setLabel] = useState('');
  const [secret, setSecret] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let current = true;
    getProviderTypes()
      .then((list) => current && setProviders(list))
      .catch((err) => current && setError(messageOf(err, SETTINGS_COPY.loadFailed)));
    return () => {
      current = false;
    };
  }, []);

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!provider || !label.trim() || !secret) return;
    setBusy(true);
    setError(null);
    change(() => addKey(provider, label.trim(), secret))
      .then((key) => {
        setLabel('');
        setSecret('');
        onAdded(key);
      })
      .catch((err) => setError(messageOf(err, SETTINGS_COPY.actionFailed)))
      .finally(() => setBusy(false));
  };

  return (
    <form className="mdd-settings__form" onSubmit={submit}>
      <div className="mdd-settings__field">
        <label htmlFor={ids.provider}>{copy.provider}</label>
        <select
          id={ids.provider}
          className="mdd-settings__input mdd-settings__mono"
          value={provider}
          onChange={(event) => setProvider(event.target.value)}
          required
        >
          <option value="" disabled>
            {copy.chooseProvider}
          </option>
          {providers.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </div>
      <div className="mdd-settings__field">
        <label htmlFor={ids.label}>{copy.label}</label>
        <input
          id={ids.label}
          className="mdd-settings__input"
          value={label}
          placeholder={copy.labelPlaceholder}
          autoComplete="off"
          required
          onChange={(event) => setLabel(event.target.value)}
        />
      </div>
      <div className="mdd-settings__field mdd-settings__field--wide">
        <label htmlFor={ids.secret}>{copy.secret}</label>
        <input
          id={ids.secret}
          type="password"
          className="mdd-settings__input mdd-settings__mono"
          value={secret}
          autoComplete="off"
          required
          onChange={(event) => setSecret(event.target.value)}
        />
      </div>
      <div className="mdd-settings__form-actions">
        <Button type="submit" variant="secondary" disabled={busy || pending || !provider || !label.trim() || !secret}>
          {busy ? copy.busy : copy.submit}
        </Button>
      </div>
      {error && (
        <p className="mdd-settings__error mdd-settings__form-message" role="alert">
          {error}
        </p>
      )}
    </form>
  );
}
