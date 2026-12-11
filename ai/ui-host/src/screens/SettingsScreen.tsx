import { useState } from 'react';
import { Button } from 'design-system';
import { SETTINGS_COPY } from '../config/settings.config';
import { BackTitle } from '../components/BackTitle';
import { AddEntryForm } from '../features/settings/AddEntryForm';
import { AddKeyForm } from '../features/settings/AddKeyForm';
import { ChainList } from '../features/settings/ChainList';
import { KeysList } from '../features/settings/KeysList';
import { UsageList } from '../features/settings/UsageList';
import { useSettings } from '../features/settings/useSettings';
import { LoadError, LoadHint } from '../features/platforms/PlatformsFeedback';
import '../features/settings/settings.css';

interface SettingsScreenProps {
  onBack: () => void;
}

/**
 * SettingsScreen - the LLM keys and the chain every LLM call in the stack
 * goes through. The chain comes first, since it is what decides which model
 * answers; how each entry has done comes next, then the keys it uses. Every change applies to the next
 * call, with no restart.
 */
export default function SettingsScreen({ onBack }: SettingsScreenProps) {
  const copy = SETTINGS_COPY;
  const { keys, chain, loadError, retry, pending, change } = useSettings();
  // A key just added, so the add-to-chain form starts on it.
  const [newKeyId, setNewKeyId] = useState<string | null>(null);

  let body;
  if (loadError) {
    body = (
      <LoadError message={loadError}>
        <Button variant="secondary" size="sm" onClick={retry}>
          {copy.retry}
        </Button>
      </LoadError>
    );
  } else if (keys === null || chain === null) {
    body = <LoadHint busy>{copy.loading}</LoadHint>;
  } else {
    body = (
      <>
        <section className="mdd-settings__section" aria-labelledby="mdd-settings-chain">
          <h2 id="mdd-settings-chain" className="mdd-settings__section-title">
            {copy.chain.title}
          </h2>
          <p className="mdd-settings__intro">{copy.chain.intro}</p>
          <ChainList chain={chain} pending={pending} change={change} />
          <h3 className="mdd-settings__subtitle">{copy.addEntry.title}</h3>
          <AddEntryForm keys={keys} preferredKeyId={newKeyId} pending={pending} change={change} />
        </section>

        <section className="mdd-settings__section" aria-labelledby="mdd-settings-usage">
          <h2 id="mdd-settings-usage" className="mdd-settings__section-title">
            {copy.usage.title}
          </h2>
          <p className="mdd-settings__intro">{copy.usage.intro}</p>
          <UsageList chain={chain} />
        </section>

        <section className="mdd-settings__section" aria-labelledby="mdd-settings-keys">
          <h2 id="mdd-settings-keys" className="mdd-settings__section-title">
            {copy.keys.title}
          </h2>
          <p className="mdd-settings__intro">{copy.keys.intro}</p>
          <KeysList keys={keys} chain={chain} pending={pending} change={change} />
          <h3 className="mdd-settings__subtitle">{copy.addKey.title}</h3>
          <AddKeyForm pending={pending} change={change} onAdded={(key) => setNewKeyId(key.id)} />
        </section>
      </>
    );
  }

  return (
    <div className="mdd-settings">
      <header className="mdd-settings__band">
        <h1>
          <BackTitle title={copy.title} hint={copy.backHint} onBack={onBack} />
        </h1>
      </header>
      <div className="mdd-settings__body">{body}</div>
    </div>
  );
}
