/**
 * The copy of the Settings screen, as data: the provider keys, and the
 * chain of models ai-layer tries from top to bottom.
 */
export const SETTINGS_COPY = {
  title: 'Settings',
  backHint: 'Back to the start screen',
  // The way in, at the bottom of the sidebar on every screen.
  openSettings: 'Settings',

  chain: {
    title: 'Model chain',
    // On hover over the title: the screen itself carries no explanatory text.
    about:
      'Every LLM call tries these from the top. When one fails, the next one is tried. Changes apply to the next call, with no restart.',
    empty: 'The chain is empty, so every LLM call fails. Add a model below.',
    allOff: 'Every entry is switched off, so every LLM call fails. Switch one on.',
    columns: {
      position: '#',
      model: 'Model',
      key: 'Key',
      status: 'Status',
      actions: 'Actions',
    },
    on: 'On',
    off: 'Off',
    // The on/off switch's name; On or Off beside it is its state.
    use: (model: string) => `Use ${model}`,
    moveUp: (model: string) => `Move ${model} up`,
    moveDown: (model: string) => `Move ${model} down`,
    test: 'Test',
    testing: 'Testing…',
    testOf: (model: string) => `Test ${model}`,
    works: 'Works',
    failed: 'Failed',
    remove: 'Remove',
    removeOf: (model: string) => `Remove ${model} from the chain`,
    confirmRemove: 'Remove from the chain?',
    confirmYes: 'Remove',
    confirmNo: 'Keep',
  },

  addEntry: {
    title: 'Add a model to the chain',
    key: 'Key',
    chooseKey: 'Choose a key',
    model: 'Model',
    modelPlaceholder: 'provider/model, e.g. gemini/gemini-2.5-flash',
    // On hover over the model field.
    modelHint: 'Pick a suggestion or type any model name the provider offers.',
    submit: 'Add to chain',
    // ai-layer makes one tiny real call before it adds the entry.
    busy: 'Testing the model…',
    noKeys: 'Add a key first, below.',
    added: (model: string) => `${model} was added at the bottom of the chain.`,
  },

  keys: {
    title: 'Keys',
    about: 'Keys are stored encrypted. Only their last characters are ever shown.',
    empty: 'No key yet. Add one below.',
    columns: {
      label: 'Name',
      provider: 'Provider',
      hint: 'Key',
      usedBy: 'In chain',
      actions: 'Actions',
    },
    // A secret too short to show any of.
    noHint: 'hidden',
    // A key saved under another encryption key; the hover says what to do.
    unreadable: 'Unreadable',
    unreadableHint: 'Saved under another encryption key, so it is skipped. Replace the key.',
    usedBy: (count: number) => (count === 0 ? 'Not used' : count === 1 ? '1 entry' : `${count} entries`),
    replace: 'Replace key',
    replaceOf: (label: string) => `Replace key of ${label}`,
    newSecret: 'New key',
    save: 'Save',
    cancel: 'Cancel',
    delete: 'Delete',
    deleteOf: (label: string) => `Delete ${label}`,
    confirmDelete: (count: number) =>
      count === 0 ? 'Delete this key?' : `Delete this key and its ${count === 1 ? 'chain entry' : `${count} chain entries`}?`,
    confirmYes: 'Delete',
    confirmNo: 'Keep',
  },

  addKey: {
    title: 'Add a key',
    provider: 'Provider',
    chooseProvider: 'Choose a provider',
    label: 'Name',
    labelPlaceholder: 'e.g. Gemini free tier',
    secret: 'API key',
    submit: 'Add key',
    busy: 'Adding…',
  },

  usage: {
    title: 'Usage',
    about:
      'Every try through each chain entry, including the ones the chain fell through. Rate limits are the free tiers saying "too many calls", and the next entry takes over.',
    // The ranges offered, in hours. null asks for all ai-layer keeps, so how
    // long that is stays set in ai-layer only (KEEP_DAYS).
    ranges: [
      { hours: 24, label: 'Last 24 hours' },
      { hours: 24 * 7, label: 'Last 7 days' },
      { hours: null, label: 'Everything kept' },
    ] as { hours: number | null; label: string }[],
    rangeLabel: 'Range',
    refresh: 'Refresh',
    total: (calls: number, rateLimited: number, failed: number) =>
      `${calls} ${calls === 1 ? 'call' : 'calls'}, ${rateLimited} rate limited, ${failed} other ${failed === 1 ? 'failure' : 'failures'}.`,
    empty: 'No calls in this range yet.',
    loading: 'Loading the usage…',
    loadFailed: 'Could not load the usage.',
    removed: 'Removed from the chain',
    columns: {
      model: 'Model',
      calls: 'Calls',
      succeeded: 'Succeeded',
      rateLimited: 'Rate limited',
      authFailed: 'Key refused',
      otherFailed: 'Other errors',
      tokens: 'Tokens in / out',
      latency: 'Avg time',
      lastError: 'Last error',
    },
    seconds: (ms: number) => `${(ms / 1000).toFixed(1)} s`,
    none: '–',
  },

  loading: 'Loading the settings…',
  loadFailed: 'Could not load the settings.',
  actionFailed: 'That did not work. Try again.',
  retry: 'Try again',
} as const;
