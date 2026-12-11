import { useEffect, useId, useState } from 'react';
import type { FormEvent } from 'react';
import { Button } from 'design-system';
import type { ApiKey } from 'orchestrator-types';
import { addEntry, getProviderModels } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { messageOf } from '../platforms/messageOf';

interface AddEntryFormProps {
  keys: ApiKey[];
  // The key to start on, such as one just added.
  preferredKeyId: string | null;
  pending: boolean;
  change: <T>(action: () => Promise<T>) => Promise<T>;
}

/**
 * Puts a model, with one of the keys, at the bottom of the chain. The model
 * field suggests the models LiteLLM knows for the key's provider but takes
 * any name. ai-layer makes one tiny real call before it adds the entry and
 * refuses a model or key that does not answer, with the provider's reason.
 */
export function AddEntryForm({ keys, preferredKeyId, pending, change }: AddEntryFormProps) {
  const copy = SETTINGS_COPY.addEntry;
  const ids = { key: useId(), model: useId(), suggestions: useId(), hint: useId() };
  const [chosenKeyId, setChosenKeyId] = useState('');
  const [model, setModel] = useState('');
  const [suggestions, setSuggestions] = useState<{ provider: string; models: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);

  // The key picked here, else the preferred one, else none; a key deleted since falls back too.
  const keyId = [chosenKeyId, preferredKeyId].find((id) => id && keys.some((k) => k.id === id)) ?? '';
  const provider = keys.find((k) => k.id === keyId)?.provider ?? null;

  // The suggestions are only ever for the provider they were asked for, so a
  // late answer for a provider no longer picked is never shown.
  useEffect(() => {
    if (!provider) return;
    let current = true;
    getProviderModels(provider)
      .then((models) => current && setSuggestions({ provider, models }))
      .catch(() => current && setSuggestions({ provider, models: [] }));
    return () => {
      current = false;
    };
  }, [provider]);
  const models = suggestions && suggestions.provider === provider ? suggestions.models : [];

  if (keys.length === 0) return <p className="mdd-settings__hint">{copy.noKeys}</p>;

  const submit = (event: FormEvent) => {
    event.preventDefault();
    const name = model.trim();
    if (!keyId || !name) return;
    setBusy(true);
    setError(null);
    setAdded(null);
    change(() => addEntry(keyId, name))
      .then(() => {
        setModel('');
        setAdded(copy.added(name));
      })
      .catch((err) => setError(messageOf(err, SETTINGS_COPY.actionFailed)))
      .finally(() => setBusy(false));
  };

  return (
    <form className="mdd-settings__form" onSubmit={submit}>
      <div className="mdd-settings__field">
        <label htmlFor={ids.key}>{copy.key}</label>
        <select
          id={ids.key}
          className="mdd-settings__input"
          value={keyId}
          onChange={(event) => setChosenKeyId(event.target.value)}
          required
        >
          <option value="" disabled>
            {copy.chooseKey}
          </option>
          {keys.map((key) => (
            <option key={key.id} value={key.id}>
              {`${key.label} · ${key.provider}${key.hint ? ` · ${key.hint}` : ''}`}
            </option>
          ))}
        </select>
      </div>
      <div className="mdd-settings__field mdd-settings__field--wide">
        <label htmlFor={ids.model}>{copy.model}</label>
        <input
          id={ids.model}
          className="mdd-settings__input mdd-settings__mono"
          list={ids.suggestions}
          value={model}
          placeholder={copy.modelPlaceholder}
          aria-describedby={ids.hint}
          autoComplete="off"
          spellCheck={false}
          required
          onChange={(event) => setModel(event.target.value)}
        />
        <datalist id={ids.suggestions}>
          {models.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <span id={ids.hint} className="mdd-settings__field-hint">
          {copy.modelHint}
        </span>
      </div>
      <div className="mdd-settings__form-actions">
        <Button type="submit" size="md" disabled={busy || pending || !keyId || !model.trim()}>
          {busy ? copy.busy : copy.submit}
        </Button>
      </div>
      {error && (
        <p className="mdd-settings__error mdd-settings__form-message" role="alert">
          {error}
        </p>
      )}
      {added && (
        <p className="mdd-settings__success mdd-settings__form-message" role="status">
          {added}
        </p>
      )}
    </form>
  );
}
