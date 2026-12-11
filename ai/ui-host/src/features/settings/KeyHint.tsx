import { SETTINGS_COPY } from '../../config/settings.config';

/** A key's last few characters, or a word saying none are shown. */
export function KeyHint({ hint }: { hint: string }) {
  return <span className="mdd-settings__hint-chars">{hint || SETTINGS_COPY.keys.noHint}</span>;
}
