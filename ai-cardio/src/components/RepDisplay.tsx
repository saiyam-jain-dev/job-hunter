import { formatCount, formatGoal, unitLabel } from './format';

export interface RepDisplayProps {
  count: number;
  unit: 'reps' | 'seconds';
  goal: number | null;
  exerciseName: string;
}

/**
 * Huge animated rep/seconds counter with goal progress.
 * Seconds (plank) are always formatted as m:ss.
 */
export function RepDisplay({ count, unit, goal, exerciseName }: RepDisplayProps) {
  const formatted = formatCount(unit, count);
  const hasGoal = goal !== null && goal > 0;
  const percent = hasGoal ? Math.min(100, Math.round((count / goal) * 100)) : null;
  const ariaText = `${exerciseName}: ${formatted} ${unitLabel(unit)}${hasGoal ? ` of ${formatGoal(unit, goal)} goal` : ''}`;

  return (
    <div className="text-center" aria-live="polite" aria-label={ariaText}>
      <div className="text-xs font-semibold uppercase tracking-[0.25em] text-white/50">{exerciseName}</div>
      <div
        key={count}
        className="counter-display animate-count-up text-7xl font-black leading-none text-white sm:text-8xl lg:text-9xl"
      >
        {formatted}
      </div>
      <div className="mt-2 text-sm font-medium text-white/60">
        {unit === 'seconds' ? 'seconds held' : unitLabel(unit)}
      </div>

      {percent !== null && goal !== null ? (
        <div className="mx-auto mt-5 w-full max-w-xs">
          <div className="h-3 overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-gradient-to-r from-fitness-400 to-fitness-600 transition-all duration-500 ease-out"
              style={{ width: `${percent}%` }}
            />
          </div>
          <div className="mt-2 flex items-center justify-between text-xs font-medium text-white/50">
            <span>
              {formatted} / {formatGoal(unit, goal)} {unit === 'seconds' ? '' : unitLabel(unit)}
            </span>
            <span className="tabular-nums text-fitness-400">{percent}%</span>
          </div>
        </div>
      ) : (
        <div className="mt-3 text-xs font-medium uppercase tracking-widest text-white/40">No goal — keep going</div>
      )}
    </div>
  );
}
