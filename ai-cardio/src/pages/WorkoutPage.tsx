import { ArrowLeft } from 'lucide-react';
import { EXERCISE_CONFIGS } from '../types';
import type { AppSettings, ExerciseType } from '../types';
import { WorkoutStage } from '../components';

export interface WorkoutPageProps {
  exercise: ExerciseType;
  goal: number | null;
  settings: AppSettings;
  /** Called after a session is saved (e.g. refresh stats). */
  onSessionSaved?: () => void;
  /** When provided, a back button to the home screen is shown. */
  onExit?: () => void;
}

/**
 * Workout screen wrapper around WorkoutStage. Keyed by exercise so
 * switching exercises fully resets camera/pose/session state.
 */
export function WorkoutPage({ exercise, goal, settings, onSessionSaved, onExit }: WorkoutPageProps) {
  const config = EXERCISE_CONFIGS[exercise];

  return (
    <main className="mx-auto w-full max-w-6xl px-4 pb-16 pt-6 sm:px-6">
      <div className="mb-5 flex flex-wrap items-center gap-3">
        {onExit && (
          <button type="button" className="btn-ghost inline-flex items-center gap-1.5" onClick={onExit}>
            <ArrowLeft size={16} aria-hidden="true" /> Home
          </button>
        )}
        <div>
          <h1 className="text-2xl font-black text-white sm:text-3xl">{config.name}</h1>
          <p className="text-sm text-white/50">
            {config.description}
            {goal !== null ? (
              <>
                {' · Goal: '}
                <span className="font-semibold text-fitness-400">
                  {goal} {config.unit === 'seconds' ? 'sec' : 'reps'}
                </span>
              </>
            ) : (
              ' · Free workout (no goal)'
            )}
          </p>
        </div>
      </div>

      <WorkoutStage
        key={exercise}
        exercise={exercise}
        goal={goal}
        settings={settings}
        onSessionSaved={onSessionSaved}
      />
    </main>
  );
}
