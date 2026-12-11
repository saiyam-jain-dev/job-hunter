/** Shared display formatting for counts and durations. */

/** Formats a number of seconds as `m:ss` (or `h:mm:ss` past an hour). */
export function formatDuration(totalSeconds: number): string {
  const safe = Math.max(0, Math.floor(Number.isFinite(totalSeconds) ? totalSeconds : 0));
  const hours = Math.floor(safe / 3600);
  const minutes = Math.floor((safe % 3600) / 60);
  const seconds = safe % 60;
  const ss = String(seconds).padStart(2, '0');
  if (hours > 0) return `${hours}:${String(minutes).padStart(2, '0')}:${ss}`;
  return `${minutes}:${ss}`;
}

/**
 * Formats a workout count. Seconds are always shown as `m:ss`
 * (plank holds); reps are shown as a plain integer.
 */
export function formatCount(unit: 'reps' | 'seconds', count: number): string {
  if (unit === 'seconds') return formatDuration(count);
  return String(Math.max(0, Math.floor(count)));
}

/** Formats a goal value (seconds -> `m:ss`, reps -> integer). */
export function formatGoal(unit: 'reps' | 'seconds', goal: number | null | undefined): string {
  if (goal === null || goal === undefined) return '—';
  return formatCount(unit, goal);
}

export function unitLabel(unit: 'reps' | 'seconds'): string {
  return unit === 'seconds' ? 'seconds' : 'reps';
}

export function formatSessionDate(timestamp: number): string {
  const date = new Date(timestamp);
  if (Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}
