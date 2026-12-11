import { useCallback, useEffect, useRef } from 'react';
import {
  AlertTriangle,
  CameraOff,
  Check,
  Clock,
  Pause,
  Play,
  RefreshCcw,
  RotateCcw,
  Square,
  Trophy,
  X,
} from 'lucide-react';
import { EXERCISE_CONFIGS } from '../types';
import type { AppSettings, ExerciseType, NormalizedPose } from '../types';
import { LANDMARKS } from '../vision';
import { usePoseDetection, useWebcam, useWorkoutSession } from '../hooks';
import { CameraFeed } from './CameraFeed';
import { RepDisplay } from './RepDisplay';
import { FeedbackBadge } from './FeedbackBadge';
import { formatCount, formatDuration } from './format';

export interface FramingChecklistProps {
  pose: NormalizedPose | null;
  calibrationProgress: number;
  isCalibrated: boolean;
  isModelReady?: boolean;
  loadingProgress?: number;
}

/**
 * A pose is “fresh” if it was emitted very recently. The pose engine
 * timestamps poses with `performance.now()`, so epoch-based synthetic
 * poses (negative age) are treated as fresh.
 */
export function isPoseFresh(pose: NormalizedPose | null, maxAgeMs = 2500): boolean {
  if (!pose) return false;
  const ageMs = performance.now() - pose.timestamp;
  return ageMs < maxAgeMs;
}

const FRAMING_GROUPS: { label: string; indices: number[] }[] = [
  { label: 'Head', indices: [LANDMARKS.NOSE] },
  { label: 'Shoulders', indices: [LANDMARKS.LEFT_SHOULDER, LANDMARKS.RIGHT_SHOULDER] },
  { label: 'Hips', indices: [LANDMARKS.LEFT_HIP, LANDMARKS.RIGHT_HIP] },
  { label: 'Knees', indices: [LANDMARKS.LEFT_KNEE, LANDMARKS.RIGHT_KNEE] },
  { label: 'Ankles', indices: [LANDMARKS.LEFT_ANKLE, LANDMARKS.RIGHT_ANKLE] },
  { label: 'Wrists', indices: [LANDMARKS.LEFT_WRIST, LANDMARKS.RIGHT_WRIST] },
];

/**
 * “Step back — show your full body” framing aid: per-body-part
 * visibility checklist plus model-loading / calibration progress.
 */
export function FramingChecklist({
  pose,
  calibrationProgress,
  isCalibrated,
  isModelReady,
  loadingProgress,
}: FramingChecklistProps) {
  const fresh = isPoseFresh(pose);
  const showLoading = isModelReady === false && (loadingProgress ?? 0) < 1;
  const calibrationPercent = isCalibrated ? 100 : Math.round(Math.min(1, Math.max(0, calibrationProgress)) * 100);
  const loadingPercent = Math.round(Math.min(1, Math.max(0, loadingProgress ?? 0)) * 100);

  const isGroupVisible = (indices: number[]) =>
    fresh &&
    pose !== null &&
    indices.every((index) => {
      const landmark = pose.landmarks[index];
      return landmark !== undefined && landmark.visibility > 0.6;
    });

  return (
    <div className="space-y-3">
      <p className="text-sm font-semibold text-white">Step back — show your full body</p>

      {showLoading ? (
        <div>
          <div className="flex justify-between text-xs text-white/55">
            <span>Loading pose model…</span>
            <span className="tabular-nums">{loadingPercent}%</span>
          </div>
          <div className="mt-1 h-2 overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-gradient-to-r from-fitness-400 to-fitness-600 transition-all duration-300"
              style={{ width: `${loadingPercent}%` }}
            />
          </div>
        </div>
      ) : (
        <div>
          <div className="flex justify-between text-xs text-white/55">
            <span>{isCalibrated ? 'Calibrated — hold this framing' : 'Calibrating… stand still for a moment'}</span>
            <span className="tabular-nums">{calibrationPercent}%</span>
          </div>
          <div className="mt-1 h-2 overflow-hidden rounded-full bg-white/10">
            <div
              className="h-full rounded-full bg-gradient-to-r from-fitness-400 to-fitness-600 transition-all duration-300"
              style={{ width: `${calibrationPercent}%` }}
            />
          </div>
        </div>
      )}

      <ul className="grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-3">
        {FRAMING_GROUPS.map((group) => {
          const visible = isGroupVisible(group.indices);
          return (
            <li key={group.label} className="flex items-center gap-1.5">
              {visible ? (
                <Check size={13} className="shrink-0 text-green-400" aria-hidden="true" />
              ) : (
                <X size={13} className="shrink-0 text-red-400/80" aria-hidden="true" />
              )}
              <span className={visible ? 'text-white/80' : 'text-white/45'}>{group.label}</span>
            </li>
          );
        })}
      </ul>
      <p className="text-[11px] leading-snug text-white/40">
        Tip: place the phone a few steps away, roughly at chest height. Make sure every body part above is
        visible — the checklist ticks off as the camera sees you.
      </p>
    </div>
  );
}

export interface WorkoutStageProps {
  exercise: ExerciseType;
  goal: number | null;
  settings: AppSettings;
  onSessionSaved?: () => void;
}

/**
 * Complete workout screen. Owns the webcam, pose engine and workout
 * session hooks internally; App only supplies exercise/goal/settings.
 */
export function WorkoutStage({ exercise, goal, settings, onSessionSaved }: WorkoutStageProps) {
  const config = EXERCISE_CONFIGS[exercise];

  const webcam = useWebcam();
  const poseDetection = usePoseDetection();
  const session = useWorkoutSession({
    exercise,
    goal,
    settings,
    pose: poseDetection.pose,
    calibrationData: poseDetection.calibrationData,
  });

  const { phase, count, feedback, durationSec, progress, countdown } = session;

  const initialFacingRef = useRef(settings.cameraFacing);
  const prevPhaseRef = useRef(phase);

  useEffect(() => {
    if (phase === 'finished' && prevPhaseRef.current !== 'finished') {
      onSessionSaved?.();
    }
    prevPhaseRef.current = phase;
  }, [phase, onSessionSaved]);

  const { start: startWebcam, stop: stopWebcam, videoRef } = webcam;
  const { attachVideo, start: startPose, stop: stopPose } = poseDetection;

  const startCamera = useCallback(async () => {
    const video = videoRef.current;
    if (video) attachVideo(video);
    // Load the pose model in parallel with the camera: a pending/denied
    // camera prompt must not block model loading (engine waits for frames).
    await Promise.all([
      startWebcam(initialFacingRef.current),
      startPose(),
    ]);
    attachVideo(videoRef.current);
  }, [attachVideo, startPose, startWebcam, videoRef]);

  useEffect(() => {
    void startCamera();
    return () => {
      stopPose();
      stopWebcam();
    };
  }, [startCamera, stopPose, stopWebcam]);

  const isActivePhase = phase === 'running' || phase === 'paused' || phase === 'countdown';
  const poseFresh = isPoseFresh(poseDetection.pose);
  const canStart =
    poseDetection.isCalibrated && poseDetection.pose !== null && poseFresh && webcam.error === null;

  const startHint = webcam.error
    ? 'Camera unavailable — fix the error above, then try again.'
    : !poseDetection.isModelReady
      ? 'Loading the pose model…'
      : !poseDetection.isCalibrated
        ? `Calibrating… ${Math.round(Math.min(1, poseDetection.calibrationProgress) * 100)}% — stand still in frame.`
        : !poseDetection.pose || !poseFresh
          ? 'Step into the frame so your full body is visible.'
          : 'You’re framed and ready. Hit start!';

  const handleStartAgain = () => {
    session.reset();
    session.start();
  };

  const handleRecalibrate = () => {
    if (isActivePhase) return;
    session.reset();
    poseDetection.resetCalibration();
  };

  const handleRetryPose = () => {
    stopPose();
    void startPose();
  };

  const showFramingOverlay = phase === 'idle' || phase === 'framing';

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
      {/* Camera side */}
      <div className="relative">
        <CameraFeed
          videoRef={webcam.videoRef}
          pose={poseDetection.pose}
          mirrored={settings.mirrorVideo}
          showSkeleton={settings.showSkeleton}
        />

        {/* Elapsed timer chip */}
        {(phase === 'running' || phase === 'paused' || phase === 'finished' || phase === 'countdown') && (
          <div className="absolute left-3 top-3 inline-flex items-center gap-1.5 rounded-full bg-black/60 px-3 py-1.5 text-sm font-semibold tabular-nums text-white backdrop-blur">
            <Clock size={14} aria-hidden="true" /> {formatDuration(durationSec)}
          </div>
        )}

        {/* Phase chip */}
        <div className="absolute right-3 top-3 rounded-full bg-black/60 px-3 py-1.5 text-xs font-semibold uppercase tracking-widest text-white/85 backdrop-blur">
          {phase === 'idle' || phase === 'framing'
            ? 'Get ready'
            : phase === 'countdown'
              ? 'Starting'
              : phase}
        </div>

        {/* Errors */}
        {webcam.error && (
          <div className="absolute inset-x-3 top-12 flex flex-wrap items-center justify-center gap-3 rounded-2xl border border-red-500/40 bg-red-950/85 px-4 py-3 text-center text-sm text-red-200 backdrop-blur sm:inset-x-8" role="alert">
            <CameraOff size={18} aria-hidden="true" className="shrink-0" />
            <span>{webcam.error}</span>
            <button type="button" className="btn-secondary px-3 py-1.5 text-xs" onClick={() => void startCamera()}>
              Retry camera
            </button>
          </div>
        )}
        {poseDetection.error && (
          <div className="absolute inset-x-3 top-12 flex flex-wrap items-center justify-center gap-3 rounded-2xl border border-red-500/40 bg-red-950/85 px-4 py-3 text-center text-sm text-red-200 backdrop-blur sm:inset-x-8" role="alert">
            <AlertTriangle size={18} aria-hidden="true" className="shrink-0" />
            <span>{poseDetection.error}</span>
            <button type="button" className="btn-secondary px-3 py-1.5 text-xs" onClick={handleRetryPose}>
              Retry
            </button>
          </div>
        )}

        {/* Countdown */}
        {phase === 'countdown' && countdown !== null && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <span className="text-sm font-bold uppercase tracking-[0.35em] text-white/70">Get ready</span>
            <span key={countdown} className="counter-display animate-count-up text-8xl font-black text-white sm:text-9xl">
              {countdown}
            </span>
          </div>
        )}

        {/* Paused */}
        {phase === 'paused' && (
          <div className="pointer-events-none absolute inset-0 flex items-center justify-center bg-black/35">
            <span className="rounded-2xl bg-black/70 px-6 py-3 text-3xl font-black uppercase tracking-widest text-white backdrop-blur">
              Paused
            </span>
          </div>
        )}

        {/* Finished */}
        {phase === 'finished' && (
          <div className="absolute inset-0 flex items-center justify-center bg-black/45 p-4">
            <div className="glass-card-strong pointer-events-auto max-w-sm p-6 text-center">
              <Trophy size={36} className="mx-auto text-fitness-500" aria-hidden="true" />
              <h3 className="mt-3 text-2xl font-black text-white">Workout complete!</h3>
              <p className="mt-1 text-sm text-white/65">
                {formatCount(config.unit, count)} {config.unit === 'seconds' ? 'seconds held' : 'reps'} in{' '}
                {formatDuration(durationSec)}
                {goal !== null && count >= goal ? ' — goal reached!' : '.'}
              </p>
              <div className="mt-5 flex justify-center gap-2">
                <button type="button" className="btn-primary px-5 py-2.5" onClick={handleStartAgain}>
                  Go again
                </button>
                <button type="button" className="btn-secondary px-5 py-2.5" onClick={() => session.reset()}>
                  Done
                </button>
              </div>
            </div>
          </div>
        )}

        {/* Framing checklist */}
        {showFramingOverlay && (
          <div className="pointer-events-none absolute inset-x-3 bottom-3 flex justify-center sm:inset-x-6 sm:bottom-4">
            <div className="glass-card-strong pointer-events-auto w-full max-w-lg p-4">
              <FramingChecklist
                pose={poseDetection.pose}
                calibrationProgress={poseDetection.calibrationProgress}
                isCalibrated={poseDetection.isCalibrated}
                isModelReady={poseDetection.isModelReady}
                loadingProgress={poseDetection.loadingProgress}
              />
            </div>
          </div>
        )}
      </div>

      {/* Control side */}
      <div className="glass-card space-y-5 p-6">
        <RepDisplay count={count} unit={config.unit} goal={goal} exerciseName={config.name} />

        <div className="flex min-h-10 items-center justify-center">
          <FeedbackBadge feedback={feedback} />
        </div>

        <div className="flex items-center justify-between rounded-xl bg-white/5 px-4 py-2.5 text-sm text-white/70">
          <span className="inline-flex items-center gap-1.5">
            <Clock size={15} aria-hidden="true" /> Elapsed
          </span>
          <span className="tabular-nums font-semibold text-white">{formatDuration(durationSec)}</span>
          {progress !== null && <span className="tabular-nums text-fitness-400">{Math.round(progress * 100)}%</span>}
        </div>

        {phase === 'idle' || phase === 'framing' ? (
          <div>
            <button type="button" className="btn-primary inline-flex w-full items-center justify-center gap-2" onClick={session.start} disabled={!canStart}>
              <Play size={18} aria-hidden="true" /> Start {config.name}
            </button>
            <p className="mt-2 text-center text-xs text-white/45" aria-live="polite">
              {startHint}
            </p>
          </div>
        ) : phase === 'countdown' ? (
          <div className="flex gap-2">
            <button type="button" className="btn-primary flex-1" disabled>
              Starting…
            </button>
            <button type="button" className="btn-secondary inline-flex items-center gap-2" onClick={session.pause}>
              <X size={16} aria-hidden="true" /> Cancel
            </button>
          </div>
        ) : phase === 'running' ? (
          <div className="flex gap-2">
            <button type="button" className="btn-secondary inline-flex flex-1 items-center justify-center gap-2" onClick={session.pause}>
              <Pause size={17} aria-hidden="true" /> Pause
            </button>
            <button type="button" className="btn-primary inline-flex flex-1 items-center justify-center gap-2" onClick={session.finish}>
              <Square size={16} aria-hidden="true" /> Finish
            </button>
          </div>
        ) : phase === 'paused' ? (
          <div className="flex gap-2">
            <button type="button" className="btn-primary inline-flex flex-1 items-center justify-center gap-2" onClick={session.resume}>
              <Play size={17} aria-hidden="true" /> Resume
            </button>
            <button type="button" className="btn-secondary inline-flex flex-1 items-center justify-center gap-2" onClick={session.finish}>
              <Square size={16} aria-hidden="true" /> Finish
            </button>
          </div>
        ) : (
          <div className="flex gap-2">
            <button type="button" className="btn-primary inline-flex flex-1 items-center justify-center gap-2" onClick={handleStartAgain}>
              <RotateCcw size={16} aria-hidden="true" /> Start again
            </button>
            <button type="button" className="btn-secondary flex-1" onClick={() => session.reset()}>
              Done
            </button>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-center gap-2">
          {!isActivePhase && (
            <button type="button" className="btn-ghost inline-flex items-center gap-1.5 text-xs" onClick={handleRecalibrate}>
              <RefreshCcw size={14} aria-hidden="true" /> Recalibrate
            </button>
          )}
          {isActivePhase && (
            <button type="button" className="btn-ghost inline-flex items-center gap-1.5 text-xs" onClick={() => session.reset()}>
              <RotateCcw size={14} aria-hidden="true" /> Discard &amp; reset
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
