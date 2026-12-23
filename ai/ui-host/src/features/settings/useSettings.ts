import { useCallback, useEffect, useState } from 'react';
import type { ApiKey, ChainEntry } from 'orchestrator-types';
import { listChain, listKeys } from '@/services/orchestrator.service';
import { SETTINGS_COPY } from '../../config/settings.config';
import { messageOf } from '../platforms/messageOf';

/**
 * The keys and the chain, loaded together, and `change`, which runs one
 * change and loads both again. Changes run one at a time: `pending` is set
 * while one is in flight, so a second press cannot reorder a stale list. A
 * failed change is the caller's to show, next to what was pressed; the lists
 * are loaded again either way, since the change may have gone through.
 */
export function useSettings() {
  // null until the first answer, so "nothing yet" and "not loaded yet" differ.
  const [keys, setKeys] = useState<ApiKey[] | null>(null);
  const [chain, setChain] = useState<ChainEntry[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [pending, setPending] = useState(false);

  // State is set only when the answer arrives, so starting it from an effect is safe.
  const load = useCallback(
    () =>
      Promise.all([listKeys(), listChain()])
        .then(([k, c]) => {
          setKeys(k);
          setChain(c);
          setLoadError(null);
        })
        .catch((err) => setLoadError(messageOf(err, SETTINGS_COPY.loadFailed))),
    []
  );

  useEffect(() => {
    load();
  }, [load]);

  const retry = useCallback(() => {
    setLoadError(null);
    load();
  }, [load]);

  const change = useCallback(
    async <T>(action: () => Promise<T>): Promise<T> => {
      setPending(true);
      try {
        return await action();
      } finally {
        await load();
        setPending(false);
      }
    },
    [load]
  );

  return { keys, chain, loadError, retry, pending, change };
}
