import { useCallback, useEffect, useState } from 'react'
import { Activity } from 'lucide-react'
import { HomePage, WorkoutPage } from './pages'
import { useLifetimeStats } from './hooks/useLifetimeStats'
import { useSettings } from './hooks/useSettings'
import { exportData, importData, resetAllData, type ExportData } from './storage'
import {
  DEFAULT_SETTINGS,
  EXERCISE_CONFIGS,
  type AppSettings,
  type ExerciseType,
} from './types'

type View = 'home' | 'workout'

const EXERCISE_STORAGE_KEY = 'ai-cardio:selected-exercise'
const GOAL_STORAGE_KEY = 'ai-cardio:goal'

function isExerciseType(value: string | null): value is ExerciseType {
  return value !== null && value in EXERCISE_CONFIGS
}

function loadInitialExercise(): ExerciseType {
  try {
    const stored = window.localStorage.getItem(EXERCISE_STORAGE_KEY)
    if (isExerciseType(stored)) return stored
  } catch {
    // localStorage may be unavailable (e.g. private browsing); fall through.
  }
  return 'jumping-jacks'
}

function loadInitialGoal(exercise: ExerciseType): number | null {
  try {
    const stored = window.localStorage.getItem(GOAL_STORAGE_KEY)
    if (stored !== null && stored.trim() !== '') {
      const parsed = Number(stored)
      if (Number.isFinite(parsed) && parsed > 0) return parsed
    }
  } catch {
    // Ignore unavailable storage and use the exercise default below.
  }
  return EXERCISE_CONFIGS[exercise].defaultGoal
}

export default function App() {
  const [view, setView] = useState<View>('home')
  const [selectedExercise, setSelectedExercise] = useState<ExerciseType>(
    loadInitialExercise,
  )
  const [goal, setGoal] = useState<number | null>(() =>
    loadInitialGoal(loadInitialExercise()),
  )

  const { settings, update: updateSettings, loading: settingsLoading } =
    useSettings()
  const {
    stats,
    recent,
    daily,
    refresh,
    loading: statsLoading,
  } = useLifetimeStats()

  useEffect(() => {
    try {
      window.localStorage.setItem(EXERCISE_STORAGE_KEY, selectedExercise)
    } catch {
      // Persistence is a convenience only; ignore storage failures.
    }
  }, [selectedExercise])

  useEffect(() => {
    try {
      if (goal === null) {
        window.localStorage.removeItem(GOAL_STORAGE_KEY)
      } else {
        window.localStorage.setItem(GOAL_STORAGE_KEY, String(goal))
      }
    } catch {
      // Persistence is a convenience only; ignore storage failures.
    }
  }, [goal])

  const handleSelectExercise = useCallback((exercise: ExerciseType) => {
    setSelectedExercise(exercise)
    setGoal(EXERCISE_CONFIGS[exercise].defaultGoal)
  }, [])

  const handleSessionSaved = useCallback(() => {
    void refresh()
  }, [refresh])

  const handleExport = useCallback(async () => {
    const data = await exportData()
    const blob = new Blob([JSON.stringify(data, null, 2)], {
      type: 'application/json',
    })
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url
    link.download = 'ai-cardio-backup.json'
    document.body.appendChild(link)
    link.click()
    link.remove()
    URL.revokeObjectURL(url)
  }, [])

  const handleImport = useCallback(
    async (file: File) => {
      const text = await file.text()
      const parsed = JSON.parse(text) as ExportData
      await importData(parsed)
      await refresh()
    },
    [refresh],
  )

  const handleReset = useCallback(async () => {
    const confirmed = window.confirm(
      'Reset all AI Cardio data? This will delete every workout session and statistic and restore default settings. This cannot be undone.',
    )
    if (!confirmed) return
    await resetAllData()
    await updateSettings(DEFAULT_SETTINGS)
    await refresh()
  }, [refresh, updateSettings])

  const handleSettingsUpdate = useCallback(
    (partial: Partial<AppSettings>) => {
      void updateSettings(partial)
    },
    [updateSettings],
  )

  const isLoading = settingsLoading || statsLoading

  return (
    <div className="min-h-screen bg-dark-bg font-display text-white antialiased">
      <header className="sticky top-0 z-40 border-b border-dark-border/60 bg-dark-bg/90 backdrop-blur-xl">
        <div className="mx-auto flex w-full max-w-6xl flex-wrap items-center gap-3 px-4 py-4 sm:px-6">
          <div className="flex items-center gap-3">
            <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-fitness-500 to-fitness-600 shadow-[0_0_24px_rgba(220,112,50,0.35)]">
              <Activity className="h-6 w-6 text-white" aria-hidden="true" />
            </span>
            <div>
              <p className="text-lg font-bold leading-tight tracking-tight">
                AI Cardio
              </p>
              <p className="text-xs text-white/60">
                Private AI Fitness Coach
              </p>
            </div>
          </div>

          <span className="ml-auto hidden rounded-full border border-fitness-500/40 bg-fitness-500/10 px-3 py-1 text-xs font-medium text-fitness-300 sm:inline-flex">
            100% Private · No account · Video never leaves your device
          </span>

          <nav
            className="flex w-full items-center gap-2 sm:ml-2 sm:w-auto"
            aria-label="Primary"
          >
            <button
              type="button"
              onClick={() => setView('home')}
              aria-pressed={view === 'home'}
              className={
                view === 'home'
                  ? 'btn-primary flex-1 px-5 py-2.5 sm:flex-none'
                  : 'btn-secondary flex-1 px-5 py-2.5 sm:flex-none'
              }
            >
              Home
            </button>
            <button
              type="button"
              onClick={() => setView('workout')}
              aria-pressed={view === 'workout'}
              className={
                view === 'workout'
                  ? 'btn-primary flex-1 px-5 py-2.5 sm:flex-none'
                  : 'btn-secondary flex-1 px-5 py-2.5 sm:flex-none'
              }
            >
              Workout
            </button>
          </nav>
        </div>
        <p className="border-t border-dark-border/40 px-4 py-1.5 text-center text-[11px] text-fitness-300 sm:hidden">
          100% Private · No account · Video never leaves your device
        </p>
      </header>

      <main className="w-full animate-fade-in">
        {isLoading && (
          <div className="mx-auto w-full max-w-6xl px-4 pt-4 sm:px-6">
            <p className="text-sm text-white/50" role="status">
              Loading your settings and stats…
            </p>
          </div>
        )}

        {view === 'home' ? (
          <HomePage
            exercise={selectedExercise}
            onExerciseChange={handleSelectExercise}
            goal={goal}
            onGoalChange={setGoal}
            settings={settings}
            onUpdateSettings={handleSettingsUpdate}
            stats={stats}
            recent={recent}
            daily={daily}
            onStartWorkout={() => setView('workout')}
            onExport={() => {
              void handleExport()
            }}
            onImport={(file: File) => {
              void handleImport(file)
            }}
            onReset={() => {
              void handleReset()
            }}
          />
        ) : (
          <WorkoutPage
            exercise={selectedExercise}
            goal={goal}
            settings={settings}
            onSessionSaved={handleSessionSaved}
            onExit={() => setView('home')}
          />
        )}
      </main>

      <footer className="border-t border-dark-border/60">
        <div className="mx-auto w-full max-w-6xl px-4 py-6 text-center text-xs leading-relaxed text-white/45 sm:px-6">
          <p>
            AI Cardio runs entirely on your device. Workout video is processed
            locally and never leaves your device; no account or sign-up is
            required.
          </p>
          <p className="mt-1">
            Your sessions and stats live in this browser (IndexedDB /
            localStorage). Export a JSON backup from the stats section to
            move or save them.
          </p>
        </div>
      </footer>
    </div>
  )
}
