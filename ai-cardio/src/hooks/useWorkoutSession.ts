import { useCallback, useEffect, useRef, useState } from 'react';
import { EXERCISE_CONFIGS } from '../types';
import type {
  AppSettings,
  CalibrationData,
  ExerciseDetector,
  ExerciseType,
  FeedbackMessage,
  NormalizedPose,
  WorkoutSession,
} from '../types';
import { createDetector } from '../exercises';
import { saveSession, updateDailyStats, updateLifetimeStats } from '../storage';
import { getVoiceCoach } from '../audio';

export type WorkoutPhase = 'idle' | 'framing' | 'countdown' | 'running' | 'paused' | 'finished';

export interface UseWorkoutSessionOptions {
  exercise: ExerciseType;
  goal: number | null;
  settings: AppSettings;
  pose: NormalizedPose | null;
  calibrationData: CalibrationData | null;
}

export interface UseWorkoutSessionReturn {
  phase: WorkoutPhase;
  count: number;
  feedback: FeedbackMessage;
  durationSec: number;
  /** 0..1 towards the goal, detector progress if no goal, else null. */
  progress: number | null;
  countdown: number | null;
  start: () => void;
  pause: () => void;
  resume: () => void;
  finish: () => void;
  reset: () => void;
  lastRepAt: number | null;
}

const READY_FEEDBACK: FeedbackMessage = { type: 'neutral', text: 'Ready when you are' };

function makeSessionId(): string {
  try {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
  } catch {
    // Fall through to the timestamp id below.
  }
  return `workout-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

/**
 * Core workout state machine.
 *
 * `start()` (from idle/framing/finished) creates a fresh detector,
 * runs a 3-2-1 countdown with beeps/voice, then feeds every new pose
 * to the detector while `running`. Count increases beep and announce
 * milestones (every 10, halfway, goal). `pause()` freezes both the
 * detector feed and the clock. `finish()` persists the session via
 * storage (fire-and-forget) and moves to `finished`.
 */
export function useWorkoutSession(opts: UseWorkoutSessionOptions): UseWorkoutSessionReturn {
  const { exercise, goal, settings, pose, calibrationData } = opts;

  const [phase, setPhase] = useState<WorkoutPhase>('idle');
  const [count, setCount] = useState(0);
  const [feedback, setFeedback] = useState<FeedbackMessage>(READY_FEEDBACK);
  const [durationSec, setDurationSec] = useState(0);
  const [countdown, setCountdown] = useState<number | null>(null);
  const [lastRepAt, setLastRepAt] = useState<number | null>(null);
  const [detectorProgress, setDetectorProgress] = useState(0);

  // Latest-value refs so timer/interval callbacks never close over stale data.
  const exerciseRef = useRef<ExerciseType>(exercise);
  const goalRef = useRef<number | null>(goal);
  const settingsRef = useRef<AppSettings>(settings);
  const poseRef = useRef<NormalizedPose | null>(pose);
  const calibrationRef = useRef<CalibrationData | null>(calibrationData);
  const phaseRef = useRef<WorkoutPhase>('idle');
  const countRef = useRef(0);
  const feedbackRef = useRef<FeedbackMessage>(READY_FEEDBACK);
  const detectorRef = useRef<ExerciseDetector | null>(null);
  const lastFedTimestampRef = useRef<number | null>(null);
  const lastSpokenFeedbackRef = useRef<{ type: string; text: string } | null>(null);
  const goalAnnouncedRef = useRef(false);

  const countdownIntervalRef = useRef<number | null>(null);
  const wallStartRef = useRef<number | null>(null);
  const accumulatedPauseMsRef = useRef(0);
  const pausedAtRef = useRef<number | null>(null);
  const startedRef = useRef(false);
  const usedCalibrationRef = useRef<CalibrationData | null>(null);
  const prevExerciseRef = useRef<ExerciseType>(exercise);

  useEffect(() => {
    exerciseRef.current = exercise;
    goalRef.current = goal;
    settingsRef.current = settings;
    poseRef.current = pose;
    calibrationRef.current = calibrationData;
  });

  const coach = useCallback(() => {
    try {
      return getVoiceCoach(settingsRef.current);
    } catch {
      return null;
    }
  }, []);

  const transitionPhase = useCallback((next: WorkoutPhase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  const setFeedbackBoth = useCallback((next: FeedbackMessage) => {
    feedbackRef.current = next;
    setFeedback(next);
  }, []);

  const computeDurationSec = useCallback((): number => {
    const wallStart = wallStartRef.current;
    if (wallStart === null) return 0;
    const end = pausedAtRef.current ?? Date.now();
    const elapsedMs = end - wallStart - accumulatedPauseMsRef.current;
    return Math.max(0, Math.floor(elapsedMs / 1000));
  }, []);

  const clearCountdownTimer = useCallback(() => {
    if (countdownIntervalRef.current !== null) {
      window.clearInterval(countdownIntervalRef.current);
      countdownIntervalRef.current = null;
    }
  }, []);

  const reset = useCallback(() => {
    clearCountdownTimer();
    try {
      detectorRef.current?.reset();
    } catch {
      // Detector reset is best-effort; it is recreated on next start.
    }
    detectorRef.current = null;
    countRef.current = 0;
    setCount(0);
    setFeedbackBoth(READY_FEEDBACK);
    setDurationSec(0);
    setDetectorProgress(0);
    setCountdown(null);
    setLastRepAt(null);
    lastFedTimestampRef.current = null;
    lastSpokenFeedbackRef.current = null;
    goalAnnouncedRef.current = false;
    wallStartRef.current = null;
    accumulatedPauseMsRef.current = 0;
    pausedAtRef.current = null;
    startedRef.current = false;
    usedCalibrationRef.current = null;
    transitionPhase('idle');
  }, [clearCountdownTimer, setFeedbackBoth, transitionPhase]);

  // Surface `framing` once the camera sees the user and we are idle.
  useEffect(() => {
    if (pose && phaseRef.current === 'idle') transitionPhase('framing');
  }, [pose, transitionPhase]);

  // Switching exercise while not actively working resets the counters.
  useEffect(() => {
    if (prevExerciseRef.current === exercise) return;
    prevExerciseRef.current = exercise;
    const current = phaseRef.current;
    if (current === 'idle' || current === 'framing' || current === 'finished') {
      reset();
    }
  }, [exercise, reset]);

  // Clear timers on unmount.
  useEffect(() => {
    return () => clearCountdownTimer();
  }, [clearCountdownTimer]);

  // Active-work clock: ticks only while running, paused time excluded.
  useEffect(() => {
    if (phase !== 'running') return;
    const tick = () => {
      const next = computeDurationSec();
      setDurationSec((prev) => (prev === next ? prev : next));
    };
    tick();
    const id = window.setInterval(tick, 250);
    return () => window.clearInterval(id);
  }, [phase, computeDurationSec]);

  const enterRunning = useCallback(() => {
    clearCountdownTimer();
    if (wallStartRef.current === null) wallStartRef.current = Date.now();
    pausedAtRef.current = null;
    startedRef.current = true;
    setCountdown(null);
    transitionPhase('running');
    const voice = coach();
    voice?.playCountdownBeep(0);
    voice?.speak('Go!', true);
  }, [clearCountdownTimer, coach, transitionPhase]);

  const start = useCallback(() => {
    const current = phaseRef.current;
    if (current === 'running' || current === 'countdown' || current === 'paused') return;

    const config = EXERCISE_CONFIGS[exerciseRef.current];
    const currentPose = poseRef.current;
    const calibration: CalibrationData = calibrationRef.current ?? {
      shoulderWidth: currentPose?.shoulderWidth ?? 0.2,
      torsoLength: currentPose?.torsoLength ?? 0.3,
      standingHipY: currentPose?.hipCenter.y ?? 0.5,
      timestamp: Date.now(),
    };

    let detector: ExerciseDetector;
    try {
      // A fresh detector per start — never reuse counting state.
      detector = createDetector(exerciseRef.current);
      detector.initialize(config, calibration);
    } catch (err) {
      setFeedbackBoth({
        type: 'bad',
        text: err instanceof Error ? `Could not start: ${err.message}` : 'Could not start this exercise.',
      });
      transitionPhase('framing');
      return;
    }

    detectorRef.current = detector;
    usedCalibrationRef.current = calibration;
    countRef.current = 0;
    setCount(0);
    setDurationSec(0);
    setDetectorProgress(0);
    setLastRepAt(null);
    setFeedbackBoth({ type: 'neutral', text: 'Get ready…' });
    lastFedTimestampRef.current = null;
    lastSpokenFeedbackRef.current = null;
    goalAnnouncedRef.current = false;
    wallStartRef.current = null;
    accumulatedPauseMsRef.current = 0;
    pausedAtRef.current = null;
    startedRef.current = false;

    transitionPhase('countdown');
    setCountdown(3);
    const voice = coach();
    voice?.playCountdownBeep(3);
    voice?.speak('3', true);

    clearCountdownTimer();
    let remaining = 3;
    countdownIntervalRef.current = window.setInterval(() => {
      remaining -= 1;
      if (remaining > 0) {
        setCountdown(remaining);
        const v = coach();
        v?.playCountdownBeep(remaining);
        v?.speak(String(remaining), true);
      } else {
        clearCountdownTimer();
        if (phaseRef.current === 'countdown') enterRunning();
      }
    }, 1000);
  }, [clearCountdownTimer, coach, enterRunning, setFeedbackBoth, transitionPhase]);

  const pause = useCallback(() => {
    if (phaseRef.current === 'countdown') {
      clearCountdownTimer();
      setCountdown(null);
      transitionPhase('framing');
      coach()?.speak('Cancelled', true);
      return;
    }
    if (phaseRef.current !== 'running') return;
    pausedAtRef.current = Date.now();
    setDurationSec(computeDurationSec());
    transitionPhase('paused');
    const voice = coach();
    voice?.playPauseBeep();
    voice?.speak('Paused', true);
  }, [clearCountdownTimer, coach, computeDurationSec, transitionPhase]);

  const resume = useCallback(() => {
    if (phaseRef.current !== 'paused') return;
    if (pausedAtRef.current !== null && wallStartRef.current !== null) {
      accumulatedPauseMsRef.current += Date.now() - pausedAtRef.current;
    }
    pausedAtRef.current = null;
    transitionPhase('running');
    const voice = coach();
    voice?.playStartBeep();
    voice?.speak('Resumed', true);
  }, [coach, transitionPhase]);

  const finish = useCallback(() => {
    if (phaseRef.current === 'finished') return;
    clearCountdownTimer();
    setCountdown(null);

    if (!startedRef.current || wallStartRef.current === null) {
      // Never actually ran (e.g. finished during countdown) — nothing to save.
      reset();
      return;
    }

    const finalCount = countRef.current;
    const finalDuration = computeDurationSec();
    setDurationSec(finalDuration);

    const currentGoal = goalRef.current;
    const config = EXERCISE_CONFIGS[exerciseRef.current];
    const session: WorkoutSession = {
      id: makeSessionId(),
      exerciseId: exerciseRef.current,
      startTime: wallStartRef.current,
      endTime: Date.now(),
      duration: finalDuration,
      count: finalCount,
      goal: currentGoal ?? undefined,
      goalReached: currentGoal !== null && finalCount >= currentGoal,
      calibrationData: usedCalibrationRef.current ?? calibrationRef.current ?? undefined,
    };

    transitionPhase('finished');
    const voice = coach();
    voice?.speak(
      `Workout complete. ${finalCount} ${config.unit === 'seconds' ? 'seconds' : 'reps'}.`,
      true,
    );

    // Fire-and-forget persistence; failures must not break the UI.
    void (async () => {
      try {
        await saveSession(session);
        await updateLifetimeStats(session);
        await updateDailyStats(session);
      } catch (err) {
        console.error('Failed to save workout session:', err);
      }
    })();
  }, [clearCountdownTimer, coach, computeDurationSec, reset, transitionPhase]);

  // Feed each new pose to the detector while running.
  useEffect(() => {
    if (phase !== 'running' || !pose) return;
    const detector = detectorRef.current;
    if (!detector) return;
    if (pose.timestamp === lastFedTimestampRef.current) return;
    lastFedTimestampRef.current = pose.timestamp;

    let nextCount: number;
    let nextFeedback: FeedbackMessage | undefined;
    let nextProgress = 0;
    try {
      const result = detector.update(pose);
      nextCount = result.count;
      nextFeedback = result.state?.feedback;
      nextProgress = typeof result.state?.progress === 'number' ? result.state.progress : 0;
    } catch (err) {
      console.error('Exercise detector failed:', err);
      return;
    }

    const clampedProgress = clamp01(nextProgress);
    setDetectorProgress((prev) => (prev === clampedProgress ? prev : clampedProgress));

    if (
      nextFeedback &&
      (nextFeedback.text !== feedbackRef.current.text || nextFeedback.type !== feedbackRef.current.type)
    ) {
      setFeedbackBoth(nextFeedback);
    }

    // Plank form coaching: speak good/bad corrections when they change.
    if (
      exerciseRef.current === 'plank' &&
      nextFeedback?.speak &&
      (nextFeedback.type === 'bad' || nextFeedback.type === 'good') &&
      nextFeedback.text &&
      (lastSpokenFeedbackRef.current?.text !== nextFeedback.text ||
        lastSpokenFeedbackRef.current?.type !== nextFeedback.type)
    ) {
      lastSpokenFeedbackRef.current = { type: nextFeedback.type, text: nextFeedback.text };
      coach()?.speak(nextFeedback.text);
    }

    const prevCount = countRef.current;
    if (nextCount === prevCount) return;
    countRef.current = nextCount;
    setCount(nextCount);
    if (nextCount <= prevCount) return;

    setLastRepAt(Date.now());
    const voice = coach();
    voice?.playRepBeep();

    const currentGoal = goalRef.current;
    if (
      currentGoal !== null &&
      currentGoal > 0 &&
      prevCount < currentGoal &&
      nextCount >= currentGoal &&
      !goalAnnouncedRef.current
    ) {
      goalAnnouncedRef.current = true;
      voice?.playGoalBeep();
      voice?.speak(`Goal reached! ${nextCount}.`, true);
      return;
    }

    let milestoneAnnounced = false;
    if (currentGoal !== null && currentGoal >= 4) {
      const halfway = Math.ceil(currentGoal / 2);
      if (halfway > 1 && prevCount < halfway && nextCount >= halfway) {
        voice?.playMilestoneBeep();
        voice?.speak(`Halfway there: ${nextCount}.`, true);
        milestoneAnnounced = true;
      }
    }
    if (!milestoneAnnounced && Math.floor(nextCount / 10) > Math.floor(prevCount / 10)) {
      voice?.playMilestoneBeep();
      voice?.speak(`${nextCount}`);
    }
  }, [phase, pose, coach, setFeedbackBoth]);

  const progress: number | null =
    goal !== null && goal > 0
      ? clamp01(count / goal)
      : detectorProgress > 0
        ? detectorProgress
        : null;

  return {
    phase,
    count,
    feedback,
    durationSec,
    progress,
    countdown,
    start,
    pause,
    resume,
    finish,
    reset,
    lastRepAt,
  };
}
