import {
  ArrowBigUp,
  CheckCircle2,
  Footprints,
  HeartPulse,
  Repeat,
  Timer,
} from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { EXERCISE_CONFIGS } from '../types';
import type { ExerciseType, LifetimeStats } from '../types';
import { formatCount, unitLabel } from './format';

export interface ExerciseSelectorProps {
  selected: ExerciseType;
  onSelect: (type: ExerciseType) => void;
  goal: number | null;
  onGoalChange: (goal: number | null) => void;
  lifetime: Record<string, LifetimeStats | undefined>;
}

export const EXERCISE_ICONS: Record<ExerciseType, LucideIcon> = {
  'jumping-jacks': HeartPulse,
  plank: Timer,
  'spot-running': Footprints,
  'spot-jumping': ArrowBigUp,
  'jump-rope': Repeat,
};

const EXERCISE_ORDER: ExerciseType[] = [
  'jumping-jacks',
  'plank',
  'spot-running',
  'spot-jumping',
  'jump-rope',
];

/**
 * Grid of exercise cards plus the goal editor for the selected
 * exercise. Goal can be any positive number or “no goal”.
 */
export function ExerciseSelector({ selected, onSelect, goal, onGoalChange, lifetime }: ExerciseSelectorProps) {
  const selectedConfig = EXERCISE_CONFIGS[selected];
  const noGoal = goal === null;

  const handleGoalInput = (raw: string) => {
    if (raw.trim() === '') {
      onGoalChange(null);
      return;
    }
    const parsed = Number.parseInt(raw, 10);
    if (Number.isFinite(parsed) && parsed > 0) onGoalChange(parsed);
  };

  return (
    <section aria-label="Choose an exercise">
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {EXERCISE_ORDER.map((type) => {
          const config = EXERCISE_CONFIGS[type];
          const Icon = EXERCISE_ICONS[type];
          const isSelected = type === selected;
          const total = lifetime[type];

          return (
            <button
              key={type}
              type="button"
              onClick={() => onSelect(type)}
              aria-pressed={isSelected}
              className={`exercise-card text-left ${isSelected ? 'selected' : ''}`}
            >
              <div className="relative z-10">
                <div className="flex items-start justify-between gap-3">
                  <span
                    className="inline-flex h-12 w-12 items-center justify-center rounded-xl"
                    style={{ backgroundColor: `${config.color}26`, color: config.color }}
                  >
                    <Icon size={24} aria-hidden="true" />
                  </span>
                  {isSelected && <CheckCircle2 size={20} className="text-fitness-500" aria-label="Selected" />}
                </div>

                <h3 className="mt-4 text-lg font-bold text-white">{config.name}</h3>
                <p className="mt-1 text-sm text-white/60">{config.description}</p>

                <div className="mt-4 flex flex-wrap items-center gap-2 text-xs font-medium">
                  <span className="rounded-full bg-white/10 px-2.5 py-1 text-white/70">
                    {unitLabel(config.unit)}
                  </span>
                  <span className="rounded-full bg-white/10 px-2.5 py-1 text-white/70">
                    Default goal: {formatCount(config.unit, config.defaultGoal)}
                  </span>
                </div>

                <p className="mt-3 text-xs text-white/45">
                  {total && total.sessions > 0
                    ? `Lifetime: ${formatCount(config.unit, total.totalCount)} ${unitLabel(config.unit)} · ${total.sessions} session${total.sessions === 1 ? '' : 's'}`
                    : 'No sessions yet — be the first!'}
                </p>
              </div>
            </button>
          );
        })}
      </div>

      <div className="glass-card mt-5 flex flex-wrap items-end gap-5 p-5">
        <div className="min-w-44 flex-1">
          <label htmlFor="exercise-goal" className="text-sm font-semibold text-white">
            Goal for {selectedConfig.name}
          </label>
          <input
            id="exercise-goal"
            type="number"
            min={1}
            step={1}
            inputMode="numeric"
            className="input-field mt-2 disabled:cursor-not-allowed disabled:opacity-40"
            placeholder={String(selectedConfig.defaultGoal)}
            value={goal ?? ''}
            disabled={noGoal}
            onChange={(event) => handleGoalInput(event.target.value)}
          />
          <p className="mt-1.5 text-xs text-white/45">
            {selectedConfig.unit === 'seconds' ? 'Enter seconds (60 = 1 minute).' : 'Enter a rep target.'}
          </p>
        </div>

        <label className="flex cursor-pointer items-center gap-2 pb-2 text-sm font-medium text-white/80">
          <input
            type="checkbox"
            className="h-4 w-4 accent-fitness-500"
            checked={noGoal}
            onChange={(event) => onGoalChange(event.target.checked ? null : selectedConfig.defaultGoal)}
          />
          No goal (free workout)
        </label>

        <button
          type="button"
          className="btn-secondary"
          onClick={() => onGoalChange(selectedConfig.defaultGoal)}
        >
          Use default ({formatCount(selectedConfig.unit, selectedConfig.defaultGoal)})
        </button>
      </div>
    </section>
  );
}
