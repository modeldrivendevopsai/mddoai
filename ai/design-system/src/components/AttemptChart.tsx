import { useState } from 'react';
import { Icon } from './Icon';
import type { IconName } from './Icon';
import { RulesDialog } from './RulesDialog';
import { CHECK_WORDS, MOCK_WORDS, count, describe, dialogOf, learnedOf, learnedWords, permanentWords, typedOf, typedWords } from './chartAttempt';
import type { ChartAttempt, ChartOutcome, Open } from './chartAttempt';
import type { CorrectionItem } from './corrections';
import './attempt-chart.css';

export type { CallEnd, ChartAttempt, ChartOutcome } from './chartAttempt';
export { outcomeOfCall } from './chartAttempt';

/**
 * AttemptChart: how a stage's drafts went, read left to right, onto a new line when the space
 * is full. A draft is a box, green when its check passed and red when it failed: its tries, a
 * small chip with the number of fixes it learned from its own failed checks (a wrench), an
 * infinity chip when a person made rules permanent after it, and a tick or a cross. An arrow
 * joins each draft to the next, and the arrow into a draft stays on that draft's line, so every
 * box has the same room before it and the boxes line up in columns. A rule a person typed
 * between two drafts sits on the arrow as a person icon with its number. Rules typed since the
 * last draft, which no draft has started with, hang off a dashed arrow after it.
 * No sentence is drawn: the words are on hover, and pressing a chip opens a dialog with the
 * rules behind its number, numbered and copyable.
 */
interface AttemptChartProps {
  attempts: ChartAttempt[];
  // Rules typed since the last draft ended, which no draft has started with yet.
  waiting?: CorrectionItem[];
  selected?: number | null;
  // When given, a draft's box is a button that selects it, as the stage panels need.
  onSelect?: (index: number) => void;
  // Names the stage in the title of the rules dialog.
  label?: string;
}

// Icon sizes in px: the small one beside a number or a mark.
const SMALL_ICON = 14;
const CHIP_ICON = 13;

// The mark at the end of a draft's box. A draft nothing checked has none.
const MARKS: Partial<Record<ChartOutcome, { name: IconName; strokeWidth: number }>> = {
  passed: { name: 'Check', strokeWidth: 3 },
  failed: { name: 'X', strokeWidth: 3 },
  error: { name: 'TriangleAlert', strokeWidth: 2.5 },
};

function Mark({ outcome }: { outcome: ChartOutcome }) {
  const drawn = MARKS[outcome];
  if (!drawn) return null;
  return (
    <span className={`mdd-attempt-chart__mark mdd-attempt-chart__mark--${outcome}`} title={CHECK_WORDS[outcome]}>
      <Icon name={drawn.name} size={SMALL_ICON} strokeWidth={drawn.strokeWidth} />
    </span>
  );
}

type ChipKind = 'learned' | 'typed' | 'permanent';

const CHIPS: Record<ChipKind, { icon: IconName; words: (n: number) => string }> = {
  learned: { icon: 'Wrench', words: learnedWords },
  typed: { icon: 'User', words: typedWords },
  permanent: { icon: 'Infinity', words: permanentWords },
};

interface ChipProps {
  kind: ChipKind;
  count: number;
  onOpen: () => void;
}

// A number of rules with its icon: a wrench for the ones a failed check taught, a person for the
// ones a person typed, an infinity mark for the ones a person made permanent. Pressing it opens
// the rules.
function Chip({ kind, count: n, onOpen }: ChipProps) {
  const words = `${CHIPS[kind].words(n)}. Press to read ${n === 1 ? 'it' : 'them'}.`;
  return (
    <button type="button" className={`mdd-attempt-chart__chip is-${kind}`} title={words} aria-label={words} onClick={onOpen}>
      <Icon name={CHIPS[kind].icon} size={CHIP_ICON} strokeWidth={2.2} />
      {n}
    </button>
  );
}

interface DraftProps {
  attempt: ChartAttempt;
  isSelected: boolean;
  onSelect?: () => void;
  onOpenLearned: () => void;
  onOpenPermanent: () => void;
}

function Draft({ attempt, isSelected, onSelect, onOpenLearned, onOpenPermanent }: DraftProps) {
  const words = describe(attempt);
  const learned = learnedOf(attempt).length;
  const permanent = attempt.promoted?.length ?? 0;
  const classes = ['mdd-attempt-chart__draft', `is-${attempt.outcome}`];
  if (attempt.mock) classes.push('is-mock');
  if (isSelected) classes.push('is-selected');
  return (
    <div className={classes.join(' ')} title={words} {...(onSelect ? {} : { role: 'group', 'aria-label': words })}>
      {onSelect && <button type="button" className="mdd-attempt-chart__select" aria-pressed={isSelected} aria-label={words} onClick={onSelect} />}
      {attempt.rounds !== null ? (
        <span className="mdd-attempt-chart__tries" title={count(attempt.rounds, 'try', 'tries')}>
          <Icon name="Repeat" size={SMALL_ICON} />
          {attempt.rounds}
        </span>
      ) : (
        // A stage with no loop has no tries to show, so the draft's number stands in.
        <span className="mdd-attempt-chart__tries">{attempt.number === null ? '·' : `#${attempt.number}`}</span>
      )}
      {learned > 0 && <Chip kind="learned" count={learned} onOpen={onOpenLearned} />}
      {permanent > 0 && <Chip kind="permanent" count={permanent} onOpen={onOpenPermanent} />}
      {attempt.mock && (
        <span className="mdd-attempt-chart__mock" title={MOCK_WORDS}>
          <Icon name="FlaskConical" size={SMALL_ICON} strokeWidth={2.2} />
        </span>
      )}
      <Mark outcome={attempt.outcome} />
    </div>
  );
}

interface LinkProps {
  typed: number;
  // After the last draft: dashed, with no head, since rules typed since then wait there.
  waiting?: boolean;
  onOpen: () => void;
}

// The arrow into a draft, with a chip on it when a person typed rules before the draft.
function Link({ typed, waiting = false, onOpen }: LinkProps) {
  return (
    <span className={`mdd-attempt-chart__link${waiting ? ' is-waiting' : ''}`}>
      <span className="mdd-attempt-chart__stub" />
      {typed > 0 && <Chip kind="typed" count={typed} onOpen={onOpen} />}
      {typed > 0 && !waiting && <span className="mdd-attempt-chart__stub" />}
      {!waiting && <span className="mdd-attempt-chart__head" />}
    </span>
  );
}

// The room an arrow takes, empty: before the first draft, which nothing leads to, so that its
// box lines up with the boxes after the arrows of a line that wraps.
function NoLink() {
  return <span className="mdd-attempt-chart__link" aria-hidden />;
}

export function AttemptChart({ attempts, waiting = [], selected = null, onSelect, label }: AttemptChartProps) {
  const [open, setOpen] = useState<Open | null>(null);
  // Only a rule a person typed waits for a draft. A fix a running call has learned is not typed, and
  // it shows on the draft once the call ends.
  const typedWaiting = typedOf(waiting).length;
  if (attempts.length === 0 && typedWaiting === 0) return null;
  const dialog = open ? dialogOf(open, attempts, waiting, label) : null;
  const waitingLink = typedWaiting > 0 && <Link typed={typedWaiting} waiting onOpen={() => setOpen({ kind: 'waiting' })} />;
  return (
    <div className="mdd-attempt-chart">
      <div className="mdd-attempt-chart__row" role="group" aria-label="Drafts">
        {attempts.map((attempt, index) => {
          const typed = typedOf(attempt.given).length;
          return (
            // A draft goes onto the next line together with the arrow into it, and with the arrow of rules waiting after the last.
            <div className="mdd-attempt-chart__step" key={index}>
              {index > 0 || typed > 0 ? <Link typed={typed} onOpen={() => setOpen({ kind: 'given', index })} /> : <NoLink />}
              <Draft
                attempt={attempt}
                isSelected={selected === index}
                onSelect={onSelect && (() => onSelect(index))}
                onOpenLearned={() => setOpen({ kind: 'learned', index })}
                onOpenPermanent={() => setOpen({ kind: 'permanent', index })}
              />
              {index === attempts.length - 1 && waitingLink}
            </div>
          );
        })}
        {attempts.length === 0 && <div className="mdd-attempt-chart__step">{waitingLink}</div>}
      </div>
      {dialog && dialog.items.length > 0 && <RulesDialog title={dialog.title} note={dialog.note} items={dialog.items} onClose={() => setOpen(null)} />}
    </div>
  );
}
