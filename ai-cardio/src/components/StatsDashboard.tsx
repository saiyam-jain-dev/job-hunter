import { useRef, useState } from 'react';
import { CheckCircle2, Download, Flame, Trophy, Upload, Trash2 } from 'lucide-react';
import { EXERCISE_CONFIGS } from '../types';
import type { DailyStat, ExerciseType, LifetimeStats, WorkoutSession } from '../types';
import { exportData, importData, resetAllData } from '../storage';
import type { ExportData } from '../storage';
import { formatCount, formatDuration, formatSessionDate, unitLabel } from './format';
import { EXERCISE_ICONS } from './ExerciseSelector';

export interface StatsDashboardProps {
  stats: LifetimeStats[];
  recent: WorkoutSession[];
  daily: DailyStat[];
  /** Optional custom handlers. When omitted, storage-backed defaults are used. */
  onExport?: () => void | Promise<void>;
  onImport?: (file: File) => void | Promise<void>;
  onReset?: () => void | Promise<void>;
  /** Called after a built-in import/reset so the parent can refresh stats. */
  onDataChanged?: () => void | Promise<void>;
  importing?: boolean;
}

const EXERCISE_ORDER: ExerciseType[] = [
  'jumping-jacks',
  'plank',
  'spot-running',
  'spot-jumping',
  'jump-rope',
];

async function downloadExport(): Promise<void> {
  const data = await exportData();
  const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  const today = new Date().toISOString().split('T')[0] ?? '';
  link.href = url;
  link.download = `ai-cardio-export-${today}.json`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

async function importExportFile(file: File): Promise<void> {
  const text = await file.text();
  const parsed = JSON.parse(text) as ExportData;
  if (!parsed || !Array.isArray(parsed.sessions) || !Array.isArray(parsed.lifetimeStats)) {
    throw new Error('That file is not a valid AI Cardio export.');
  }
  await importData({
    version: parsed.version,
    exportDate: parsed.exportDate,
    sessions: parsed.sessions,
    lifetimeStats: parsed.lifetimeStats,
    dailyStats: Array.isArray(parsed.dailyStats) ? parsed.dailyStats : [],
    settings: parsed.settings,
  });
}

/**
 * Lifetime totals, today's activity, streak and recent sessions,
 * with JSON export / import and a confirmed full reset.
 * Custom handlers may be supplied; otherwise storage defaults run
 * and `onDataChanged` is notified after import/reset.
 */
export function StatsDashboard({
  stats,
  recent,
  daily,
  onExport,
  onImport,
  onReset,
  onDataChanged,
  importing,
}: StatsDashboardProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const isBusy = busy || importing === true;

  const todayKey = new Date().toISOString().split('T')[0] ?? '';
  const todayStats = daily.filter((entry) => entry.date === todayKey);
  const todayCount = todayStats.reduce((sum, entry) => sum + entry.count, 0);
  const todayDuration = todayStats.reduce((sum, entry) => sum + entry.duration, 0);
  const streak = stats.reduce((max, entry) => Math.max(max, entry.dailyStreak), 0);
  const longestStreak = stats.reduce((max, entry) => Math.max(max, entry.longestStreak), 0);
  const totalSessions = stats.reduce((sum, entry) => sum + entry.sessions, 0);
  const bestStat = stats.reduce<LifetimeStats | null>(
    (best, entry) => (best === null || entry.bestSession > best.bestSession ? entry : best),
    null,
  );

  const runAction = async (action: () => Promise<void>, success: string) => {
    setError(null);
    setStatus(null);
    setBusy(true);
    try {
      await action();
      setStatus(success);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  const handleExport = () => {
    void runAction(async () => {
      if (onExport) await onExport();
      else await downloadExport();
    }, 'Export downloaded.');
  };

  const handleImportFile = (file: File) => {
    void runAction(async () => {
      if (onImport) {
        await onImport(file);
      } else {
        await importExportFile(file);
        await onDataChanged?.();
      }
    }, 'Data imported.');
  };

  const handleReset = () => {
    const confirmed = window.confirm(
      'Reset all AI Cardio data? This permanently deletes every workout, stat and setting.',
    );
    if (!confirmed) return;
    void runAction(async () => {
      if (onReset) {
        await onReset();
      } else {
        await resetAllData();
        await onDataChanged?.();
      }
    }, 'All data has been reset.');
  };

  return (
    <section aria-label="Your stats" className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-xl font-bold text-white">Your progress</h2>
        <div className="flex flex-wrap gap-2">
          <button type="button" className="btn-secondary inline-flex items-center gap-2" onClick={handleExport} disabled={isBusy}>
            <Download size={16} aria-hidden="true" /> Export JSON
          </button>
          <button
            type="button"
            className="btn-secondary inline-flex items-center gap-2"
            disabled={isBusy}
            onClick={() => fileInputRef.current?.click()}
          >
            <Upload size={16} aria-hidden="true" /> {importing ? 'Importing…' : 'Import JSON'}
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept="application/json,.json"
            className="hidden"
            aria-label="Import AI Cardio export file"
            onChange={(event) => {
              const file = event.target.files?.[0];
              event.target.value = '';
              if (file) handleImportFile(file);
            }}
          />
          <button
            type="button"
            className="btn-ghost inline-flex items-center gap-2 text-red-400 hover:text-red-300"
            onClick={handleReset}
            disabled={isBusy}
          >
            <Trash2 size={16} aria-hidden="true" /> Reset all data
          </button>
        </div>
      </div>

      {status && (
        <p className="rounded-xl border border-green-500/30 bg-green-500/10 px-4 py-2 text-sm text-green-300" role="status">
          {status}
        </p>
      )}
      {error && (
        <p className="rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-2 text-sm text-red-300" role="alert">
          {error}
        </p>
      )}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="stat-card">
          <div className="text-xs font-semibold uppercase tracking-widest text-white/45">Today</div>
          <div className="mt-1 text-2xl font-black tabular-nums text-white">
            {todayCount}
            <span className="ml-2 text-sm font-medium text-white/50">count</span>
          </div>
          <div className="mt-1 text-xs text-white/50">{formatDuration(todayDuration)} active today</div>
        </div>
        <div className="stat-card">
          <div className="text-xs font-semibold uppercase tracking-widest text-white/45">Current streak</div>
          <div className="mt-1 flex items-center gap-2 text-2xl font-black tabular-nums text-white">
            <Flame size={22} className="text-fitness-500" aria-hidden="true" />
            {streak}
            <span className="text-sm font-medium text-white/50">{streak === 1 ? 'day' : 'days'}</span>
          </div>
          <div className="mt-1 text-xs text-white/50">Longest: {longestStreak} days</div>
        </div>
        <div className="stat-card">
          <div className="text-xs font-semibold uppercase tracking-widest text-white/45">Workouts</div>
          <div className="mt-1 text-2xl font-black tabular-nums text-white">{totalSessions}</div>
          <div className="mt-1 text-xs text-white/50">sessions completed</div>
        </div>
        <div className="stat-card">
          <div className="text-xs font-semibold uppercase tracking-widest text-white/45">Best session</div>
          <div className="mt-1 flex items-center gap-2 text-2xl font-black tabular-nums text-white">
            <Trophy size={20} className="text-fitness-500" aria-hidden="true" />
            {bestStat ? formatCount(EXERCISE_CONFIGS[bestStat.exerciseId].unit, bestStat.bestSession) : '—'}
          </div>
          <div className="mt-1 text-xs text-white/50">
            {bestStat ? EXERCISE_CONFIGS[bestStat.exerciseId].name : 'Finish a workout to set a record'}
          </div>
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-5">
        {EXERCISE_ORDER.map((type) => {
          const config = EXERCISE_CONFIGS[type];
          const Icon = EXERCISE_ICONS[type];
          const entry = stats.find((stat) => stat.exerciseId === type);
          return (
            <div key={type} className="stat-card">
              <div className="flex items-center gap-2">
                <span
                  className="inline-flex h-8 w-8 items-center justify-center rounded-lg"
                  style={{ backgroundColor: `${config.color}26`, color: config.color }}
                >
                  <Icon size={16} aria-hidden="true" />
                </span>
                <span className="text-sm font-semibold text-white">{config.name}</span>
              </div>
              <div className="mt-3 text-xl font-black tabular-nums text-white">
                {entry ? formatCount(config.unit, entry.totalCount) : '0'}
                <span className="ml-1.5 text-xs font-medium text-white/50">{unitLabel(config.unit)}</span>
              </div>
              <dl className="mt-2 space-y-0.5 text-xs text-white/50">
                <div className="flex justify-between"><dt>Sessions</dt><dd className="tabular-nums text-white/75">{entry?.sessions ?? 0}</dd></div>
                <div className="flex justify-between"><dt>Best</dt><dd className="tabular-nums text-white/75">{entry ? formatCount(config.unit, entry.bestSession) : '—'}</dd></div>
                <div className="flex justify-between"><dt>Time</dt><dd className="tabular-nums text-white/75">{entry ? formatDuration(entry.totalTime) : '0:00'}</dd></div>
                <div className="flex justify-between">
                  <dt>Streak</dt>
                  <dd className="inline-flex items-center gap-1 tabular-nums text-white/75">
                    <Flame size={12} className="text-fitness-500" aria-hidden="true" /> {entry?.dailyStreak ?? 0}d
                  </dd>
                </div>
              </dl>
            </div>
          );
        })}
      </div>

      <div className="glass-card p-5">
        <h3 className="text-base font-bold text-white">Recent sessions</h3>
        {recent.length === 0 ? (
          <p className="mt-2 text-sm text-white/50">No workouts yet. Pick an exercise above and get moving!</p>
        ) : (
          <ul className="mt-3 divide-y divide-dark-border">
            {recent.map((session) => {
              const config = EXERCISE_CONFIGS[session.exerciseId];
              return (
                <li key={session.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                  <div>
                    <div className="flex items-center gap-2 font-medium text-white">
                      {config.name}
                      {session.goalReached && (
                        <span className="inline-flex items-center gap-1 text-xs font-semibold text-green-400">
                          <CheckCircle2 size={14} aria-hidden="true" /> Goal reached
                        </span>
                      )}
                    </div>
                    <div className="text-xs text-white/45">{formatSessionDate(session.startTime)}</div>
                  </div>
                  <div className="flex items-center gap-5 text-sm">
                    <span className="tabular-nums text-white">
                      {formatCount(config.unit, session.count)}
                      <span className="ml-1 text-xs text-white/50">{unitLabel(config.unit)}</span>
                      {session.goal !== undefined && (
                        <span className="ml-1 text-xs text-white/40">/ {formatCount(config.unit, session.goal)}</span>
                      )}
                    </span>
                    <span className="tabular-nums text-white/60">{formatDuration(session.duration)}</span>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </div>
    </section>
  );
}
