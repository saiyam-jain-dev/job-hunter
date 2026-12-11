import { useCallback, useEffect, useRef, useState } from 'react';
import { getPoseEngine } from '../vision';
import type { PoseEngine } from '../vision';
import type { CalibrationData, NormalizedPose } from '../types';

/**
 * Optional external callbacks. `onCalibration` is not part of the
 * PoseEngine callback surface (the engine exposes calibration via
 * `getCalibrationData()` / `getCalibrationProgress()`), so this hook
 * polls those getters and forwards changes here.
 */
export interface UsePoseDetectionCallbacks {
  onPose?: (pose: NormalizedPose) => void;
  onError?: (error: Error) => void;
  onLoading?: (progress: number) => void;
  onCalibration?: (data: CalibrationData | null, progress: number) => void;
}

export interface UsePoseDetectionReturn {
  pose: NormalizedPose | null;
  isModelReady: boolean;
  loadingProgress: number;
  error: string | null;
  calibrationProgress: number;
  calibrationData: CalibrationData | null;
  isCalibrated: boolean;
  attachVideo: (video: HTMLVideoElement | null) => void;
  start: () => Promise<void>;
  stop: () => void;
  resetCalibration: () => void;
}

// The PoseEngine is a singleton (getPoseEngine). Initialising the model
// is expensive, so the init promise is shared at module level: it
// survives StrictMode's simulated unmount/remount and is created at
// most once for a successfully loaded model.
let sharedInitPromise: Promise<void> | null = null;
let sharedEngineRef: PoseEngine | null = null;

function getEngine(): PoseEngine {
  const engine = getPoseEngine();
  sharedEngineRef = engine;
  return engine;
}

/**
 * Wraps the PoseEngine singleton.
 *
 * Usage: `attachVideo(videoEl)` once the <video> exists, then `start()`.
 * `start()` lazily initialises the model (once, globally), points the
 * engine at the attached video and begins detection. `stop()` halts
 * detection without disposing the model, so a remount can restart
 * cheaply. Unmounting stops detection but leaves the model loaded.
 */
export function usePoseDetection(
  callbacks?: UsePoseDetectionCallbacks,
): UsePoseDetectionReturn {
  const [pose, setPose] = useState<NormalizedPose | null>(null);
  const [isModelReady, setIsModelReady] = useState(false);
  const [loadingProgress, setLoadingProgress] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [calibrationProgress, setCalibrationProgress] = useState(0);
  const [calibrationData, setCalibrationData] = useState<CalibrationData | null>(null);
  const [isCalibrated, setIsCalibrated] = useState(false);

  const callbacksRef = useRef<UsePoseDetectionCallbacks | undefined>(callbacks);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const runningRef = useRef(false);
  const startPromiseRef = useRef<Promise<void> | null>(null);
  const pollRef = useRef<number | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    callbacksRef.current = callbacks;
  }, [callbacks]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      // Stop detection loops/intervals only — never dispose the shared
      // singleton/model here (StrictMode remounts reuse it).
      if (pollRef.current !== null) {
        window.clearInterval(pollRef.current);
        pollRef.current = null;
      }
      runningRef.current = false;
      try {
        sharedEngineRef?.stop();
      } catch {
        // Engine may not be initialised yet; nothing to stop.
      }
    };
  }, []);

  const syncCalibrationState = useCallback(() => {
    const engine = sharedEngineRef;
    if (!engine || !mountedRef.current) return;
    const progress = engine.getCalibrationProgress();
    const data = engine.getCalibrationData();
    const calibrated = engine.isCalibrated();
    setCalibrationProgress(progress);
    setCalibrationData(data);
    setIsCalibrated(calibrated);
    callbacksRef.current?.onCalibration?.(data, progress);
  }, []);

  const startPolling = useCallback(() => {
    if (pollRef.current !== null) return;
    syncCalibrationState();
    pollRef.current = window.setInterval(syncCalibrationState, 200);
  }, [syncCalibrationState]);

  const attachVideo = useCallback((video: HTMLVideoElement | null) => {
    videoRef.current = video;
    if (video) {
      try {
        getEngine().setVideoElement(video);
      } catch {
        // Engine not created yet; start() will attach again.
      }
    }
  }, []);

  // Engine callbacks bound to *this* hook instance. Installed on first
  // init and re-installed on every start() via setCallbacks(), so a
  // later mount (after navigating away and back) takes over the
  // singleton engine from the previous, unmounted instance.
  const buildEngineCallbacks = useCallback(
    () => ({
      onPose: (nextPose: NormalizedPose) => {
        if (!mountedRef.current) return;
        setPose(nextPose);
        // Poses are emitted before calibration completes (for framing
        // hints); calibration state comes from onCalibration/polling.
        callbacksRef.current?.onPose?.(nextPose);
      },
      onCalibration: (progress: number, data: CalibrationData | null) => {
        if (!mountedRef.current) return;
        setCalibrationProgress(progress);
        setCalibrationData(data);
        setIsCalibrated(progress >= 1 && data !== null);
        callbacksRef.current?.onCalibration?.(data, progress);
      },
      onLoading: (progress: number) => {
        if (!mountedRef.current) return;
        setLoadingProgress(progress);
        if (progress >= 1) setIsModelReady(true);
        callbacksRef.current?.onLoading?.(progress);
      },
      onError: (err: Error) => {
        if (!mountedRef.current) return;
        setError(err instanceof Error ? err.message : String(err));
        callbacksRef.current?.onError?.(err);
      },
    }),
    [],
  );

  const ensureInitialized = useCallback(async (): Promise<PoseEngine> => {
    const engine = getEngine();

    if (!sharedInitPromise) {
      const promise = engine.initialize(buildEngineCallbacks());
      sharedInitPromise = promise;
      // Allow a retry after a failed load instead of caching the rejection.
      promise.catch(() => {
        if (sharedInitPromise === promise) sharedInitPromise = null;
      });
    }

    await sharedInitPromise;
    if (mountedRef.current) {
      setIsModelReady(true);
      setLoadingProgress(1);
    }
    return engine;
  }, [buildEngineCallbacks]);

  const start = useCallback(async (): Promise<void> => {
    if (runningRef.current) return;
    if (startPromiseRef.current) return startPromiseRef.current;

    const run = async (): Promise<void> => {
      setError(null);
      try {
        const engine = await ensureInitialized();
        if (!mountedRef.current) return;
        // Re-bind engine callbacks to this instance (see above) and
        // re-attach the current video element before starting.
        engine.setCallbacks(buildEngineCallbacks());
        const video = videoRef.current;
        if (video) engine.setVideoElement(video);
        engine.start();
        runningRef.current = true;
        startPolling();
        syncCalibrationState();
      } catch (err) {
        if (mountedRef.current) {
          setError(
            err instanceof Error
              ? `Could not load the pose model: ${err.message}`
              : 'Could not load the pose model.',
          );
        }
        callbacksRef.current?.onError?.(err instanceof Error ? err : new Error(String(err)));
      }
    };

    const promise = run();
    startPromiseRef.current = promise;
    try {
      await promise;
    } finally {
      if (startPromiseRef.current === promise) startPromiseRef.current = null;
    }
  }, [buildEngineCallbacks, ensureInitialized, startPolling, syncCalibrationState]);

  const stop = useCallback(() => {
    runningRef.current = false;
    if (pollRef.current !== null) {
      window.clearInterval(pollRef.current);
      pollRef.current = null;
    }
    try {
      sharedEngineRef?.stop();
    } catch {
      // Not initialised yet.
    }
  }, []);

  const resetCalibration = useCallback(() => {
    try {
      getEngine().resetCalibration();
    } catch {
      // Engine unavailable; local state is reset below regardless.
    }
    setCalibrationData(null);
    setCalibrationProgress(0);
    setIsCalibrated(false);
    setPose(null);
    callbacksRef.current?.onCalibration?.(null, 0);
  }, []);

  return {
    pose,
    isModelReady,
    loadingProgress,
    error,
    calibrationProgress,
    calibrationData,
    isCalibrated,
    attachVideo,
    start,
    stop,
    resetCalibration,
  };
}
