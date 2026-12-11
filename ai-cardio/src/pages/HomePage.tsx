import { useMemo } from 'react';
import { Play, Sparkles } from 'lucide-react';
import { EXERCISE_CONFIGS } from '../types';
import type { AppSettings, DailyStat, ExerciseType, LifetimeStats, WorkoutSession } from '../types';
import { ExerciseSelector, SettingsPanel, StatsDashboard } from '../components';

export interface HomePageProps {
  exercise: ExerciseType;
  onExerciseChange: (type: ExerciseType) => void;
  goal: number | null;
  onGoalChange: (goal: number | null) => void;
  settings: AppSettings;
  onUpdateSettings: (partial: Partial<AppSettings>) => void | Promise<void>;
  stats: LifetimeStats[];
  recent: WorkoutSession[];
  daily: DailyStat[];
  /** Optional: when provided a big “Start workout” CTA is shown. */
  onStartWorkout?: () => void;
  onExport?: () => void | Promise<void>;
  onImport?: (file: File) => void | Promise<void>;
  onReset?: () => void | Promise<void>;
  onDataChanged?: () => void | Promise<void>;
  importing?: boolean;
}

/**
 * Home screen: hero + workout CTA, exercise/goal picker, stats
 * dashboard and settings. Purely presentational — App owns the
 * settings/stats hooks and the page-switching state.
 */
export function HomePage({
  exercise,
  onExerciseChange,
  goal,
  onGoalChange,
  settings,
  onUpdateSettings,
  stats,
  recent,
  daily,
  onStartWorkout,
  onExport,
  onImport,
  onReset,
  onDataChanged,
  importing,
}: HomePageProps) {
  const lifetime = useMemo(() => {
    const record: Record<string, LifetimeStats | undefined> = {};
    for (const entry of stats) record[entry.exerciseId] = entry;
    return record;
  }, [stats]);

  const selectedConfig = EXERCISE_CONFIGS[exercise];

  return (
    <div className="mx-auto w-full max-w-6xl space-y-8 px-4 pb-16 pt-8 sm:px-6">
      <header className="text-center">
        <p className="inline-flex items-center gap-1.5 rounded-full bg-fitness-500/15 px-3 py-1 text-xs font-semibold uppercase tracking-widest text-fitness-400">
          <Sparkles size={13} aria-hidden="true" /> AI pose-powered cardio
        </p>
        <h1 className="mt-4 text-4xl font-black tracking-tight text-white sm:text-5xl">
          AI <span className="text-gradient">Cardio</span>
        </h1>
        <p className="mx-auto mt-3 max-w-xl text-sm leading-relaxed text-white/60 sm:text-base">
          Your camera counts your reps and coaches your form — no wearables, no manual tallying. Pick an
          exercise, set a goal, step into frame and move.
        </p>
        {onStartWorkout && (
          <button type="button" className="btn-primary mt-6 inline-flex items-center gap-2" onClick={onStartWorkout}>
            <Play size={18} aria-hidden="true" /> Start {selectedConfig.name}
          </button>
        )}
      </header>

      <ExerciseSelector
        selected={exercise}
        onSelect={onExerciseChange}
        goal={goal}
        onGoalChange={onGoalChange}
        lifetime={lifetime}
      />

      <StatsDashboard
        stats={stats}
        recent={recent}
        daily={daily}
        onExport={onExport}
        onImport={onImport}
        onReset={onReset}
        onDataChanged={onDataChanged}
        importing={importing}
      />

      <div className="grid items-start gap-5 lg:grid-cols-2">
        <SettingsPanel settings={settings} onUpdate={onUpdateSettings} />
        <div className="glass-card p-6">
          <h2 className="text-xl font-bold text-white">How it works</h2>
          <ol className="mt-4 list-decimal space-y-3 pl-5 text-sm leading-relaxed text-white/65">
            <li>
              <span className="font-semibold text-white">Allow camera access</span> when you start a workout —
              video never leaves your device.
            </li>
            <li>
              <span className="font-semibold text-white">Step back</span> until the framing checklist ticks every
              body part and calibration completes.
            </li>
            <li>
              <span className="font-semibold text-white">Follow the countdown</span>, then exercise. The coach
              beeps every rep and calls out milestones and your goal.
            </li>
            <li>
              <span className="font-semibold text-white">Finish</span> to save the session — lifetime totals,
              streaks and history update instantly.
            </li>
          </ol>
          <p className="mt-4 text-xs text-white/40">
            Tip: good lighting and a plain background make pose tracking much more reliable.
          </p>
        </div>
      </div>
    </div>
  );
}
