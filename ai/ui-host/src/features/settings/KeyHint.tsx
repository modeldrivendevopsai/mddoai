import { StatusPill } from 'design-system';
import { SETTINGS_COPY } from '../../config/settings.config';

/** A key's last few characters, or a word saying none are shown. */
export function KeyHint({ hint }: { hint: string }) {
  return <span className="mdd-settings__hint-chars">{hint || SETTINGS_COPY.keys.noHint}</span>;
}

/** Marks a key saved under another encryption key; the hover says what to do. */
export function Unreadable() {
  const copy = SETTINGS_COPY.keys;
  return (
    <span className="mdd-settings__check" title={copy.unreadableHint}>
      <StatusPill variant="danger">{copy.unreadable}</StatusPill>
    </span>
  );
}
