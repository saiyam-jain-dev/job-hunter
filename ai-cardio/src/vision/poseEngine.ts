// MediaPipe PoseLandmarker engine

import { PoseLandmarker, FilesetResolver } from '@mediapipe/tasks-vision';
import type { Landmark, NormalizedPose, CalibrationData } from '../types';
import { LandmarkSmoother } from './smoothing';
import { distance2d, midpoint } from '../utils/math';

// Must match the installed @mediapipe/tasks-vision version
// (package.json "^1.3.0"; verified installed version 1.3.0 in
// node_modules/@mediapipe/tasks-vision/package.json).
const TASKS_VISION_VERSION = '1.3.0';
const WASM_URL = `https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@${TASKS_VISION_VERSION}/wasm`;
const MODEL_URL =
  'https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task';

/** Number of high-visibility frames required to finish calibration (~1s at 30fps). */
const CALIBRATION_TARGET_FRAMES = 30;
/** Distances at/below this are treated as degenerate (avoid divide-by-zero downstream). */
const EPSILON = 1e-6;
/** Key landmarks must all exceed this visibility for a frame to count toward calibration. */
const KEY_VISIBILITY_THRESHOLD = 0.6;

// MediaPipe landmark indices
export const LANDMARKS = {
  // Face
  NOSE: 0,
  LEFT_EYE: 2,
  RIGHT_EYE: 5,
  LEFT_EAR: 7,
  RIGHT_EAR: 8,

  // Upper body
  LEFT_SHOULDER: 11,
  RIGHT_SHOULDER: 12,
  LEFT_ELBOW: 13,
  RIGHT_ELBOW: 14,
  LEFT_WRIST: 15,
  RIGHT_WRIST: 16,
  LEFT_PINKY: 17,
  RIGHT_PINKY: 18,
  LEFT_INDEX: 19,
  RIGHT_INDEX: 20,
  LEFT_THUMB: 21,
  RIGHT_THUMB: 22,

  // Lower body
  LEFT_HIP: 23,
  RIGHT_HIP: 24,
  LEFT_KNEE: 25,
  RIGHT_KNEE: 26,
  LEFT_ANKLE: 27,
  RIGHT_ANKLE: 28,
  LEFT_HEEL: 29,
  RIGHT_HEEL: 30,
  LEFT_FOOT_INDEX: 31,
  RIGHT_FOOT_INDEX: 32,
} as const;

// Connections for drawing skeleton
export const POSE_CONNECTIONS = [
  // Torso
  [LANDMARKS.LEFT_SHOULDER, LANDMARKS.RIGHT_SHOULDER],
  [LANDMARKS.LEFT_SHOULDER, LANDMARKS.LEFT_HIP],
  [LANDMARKS.RIGHT_SHOULDER, LANDMARKS.RIGHT_HIP],
  [LANDMARKS.LEFT_HIP, LANDMARKS.RIGHT_HIP],

  // Arms
  [LANDMARKS.LEFT_SHOULDER, LANDMARKS.LEFT_ELBOW],
  [LANDMARKS.LEFT_ELBOW, LANDMARKS.LEFT_WRIST],
  [LANDMARKS.RIGHT_SHOULDER, LANDMARKS.RIGHT_ELBOW],
  [LANDMARKS.RIGHT_ELBOW, LANDMARKS.RIGHT_WRIST],

  // Legs
  [LANDMARKS.LEFT_HIP, LANDMARKS.LEFT_KNEE],
  [LANDMARKS.LEFT_KNEE, LANDMARKS.LEFT_ANKLE],
  [LANDMARKS.RIGHT_HIP, LANDMARKS.RIGHT_KNEE],
  [LANDMARKS.RIGHT_KNEE, LANDMARKS.RIGHT_ANKLE],
] as const;

export interface PoseEngineCallbacks {
  onPose(pose: NormalizedPose): void;
  onError(e: Error): void;
  onLoading(p: number): void;
  onCalibration?(progress: number, data: CalibrationData | null): void;
}

/** Landmark at `index`, or a zero landmark if the array is shorter than expected. */
function landmarkAt(landmarks: Landmark[], index: number): Landmark {
  return landmarks[index] ?? { x: 0, y: 0, z: 0, visibility: 0 };
}

export class PoseEngine {
  private poseLandmarker: PoseLandmarker | null = null;
  private videoElement: HTMLVideoElement | null = null;
  private callbacks: PoseEngineCallbacks | null = null;
  private animationFrameId: number | null = null;
  private isRunning = false;
  private smoother: LandmarkSmoother;
  /** Last timestamp handed to detectForVideo(); kept monotonic across start/stop. */
  private lastVideoTimestamp = 0;
  private calibrationData: CalibrationData | null = null;
  private calibrationFrames = 0;
  private calibrationLandmarks: Landmark[][] = [];

  constructor() {
    this.smoother = new LandmarkSmoother(1.5, 0.005, 1.0);
  }

  async initialize(callbacks: PoseEngineCallbacks): Promise<void> {
    this.callbacks = callbacks;

    // Re-initializing: release any previous landmarker first.
    try {
      this.poseLandmarker?.close();
    } catch (error) {
      console.error('Previous PoseLandmarker close failed:', error);
    }
    this.poseLandmarker = null;

    try {
      callbacks.onLoading(0.1);

      const vision = await FilesetResolver.forVisionTasks(WASM_URL);

      callbacks.onLoading(0.3);

      const createOptions = (delegate: 'GPU' | 'CPU') => ({
        baseOptions: {
          modelAssetPath: MODEL_URL,
          delegate,
        },
        runningMode: 'VIDEO' as const,
        numPoses: 1,
        minPoseDetectionConfidence: 0.5,
        minPosePresenceConfidence: 0.5,
        minTrackingConfidence: 0.5,
        outputSegmentationMasks: false,
      });

      callbacks.onLoading(0.6);

      try {
        this.poseLandmarker = await PoseLandmarker.createFromOptions(vision, createOptions('GPU'));
      } catch (gpuError) {
        // GPU delegate unavailable (e.g. no WebGL): retry once on CPU with the same fileset.
        console.warn('PoseLandmarker GPU delegate failed, falling back to CPU:', gpuError);
        callbacks.onLoading(0.8);
        this.poseLandmarker = await PoseLandmarker.createFromOptions(vision, createOptions('CPU'));
      }

      callbacks.onLoading(1.0);
    } catch (error) {
      const err = error instanceof Error ? error : new Error(String(error));
      callbacks.onError(err);
      throw err;
    }
  }

  setVideoElement(video: HTMLVideoElement): void {
    this.videoElement = video;
  }

  setCallbacks(callbacks: PoseEngineCallbacks): void {
    this.callbacks = callbacks;
  }

  start(): void {
    if (this.isRunning || !this.videoElement || !this.poseLandmarker) return;

    this.isRunning = true;
    // Resets calibration state + smoother, and notifies onCalibration(0, null).
    this.resetCalibration();

    this.detectLoop();
  }

  stop(): void {
    this.isRunning = false;
    if (this.animationFrameId !== null) {
      cancelAnimationFrame(this.animationFrameId);
      this.animationFrameId = null;
    }
  }

  /**
   * Strictly increasing timestamp for detectForVideo().
   * MediaPipe VIDEO mode rejects non-increasing timestamps, and
   * performance.now() can repeat within the same millisecond under rAF.
   */
  private nextVideoTimestamp(): number {
    const now = performance.now();
    const timestamp = now <= this.lastVideoTimestamp ? this.lastVideoTimestamp + 1 : now;
    this.lastVideoTimestamp = timestamp;
    return timestamp;
  }

  private detectLoop = (): void => {
    if (!this.isRunning || !this.videoElement || !this.poseLandmarker) return;

    // Only process if video has data
    if (this.videoElement.readyState >= this.videoElement.HAVE_ENOUGH_DATA) {
      try {
        const timestamp = this.nextVideoTimestamp();

        // Detect pose (synchronous for VIDEO mode)
        const result = this.poseLandmarker.detectForVideo(this.videoElement, timestamp);
        const firstPose = result.landmarks[0];

        if (firstPose && firstPose.length > 0) {
          const rawLandmarks: Landmark[] = firstPose.map((lm) => ({
            x: lm.x,
            y: lm.y,
            z: lm.z,
            visibility: lm.visibility,
          }));

          // Apply smoothing
          const smoothed = this.smoother.update(
            rawLandmarks.map((l) => ({ x: l.x, y: l.y, z: l.z })),
            timestamp
          );

          // Combine smoothed positions with original visibility
          const landmarks: Landmark[] = smoothed.map((sm, i) => ({
            x: sm.x,
            y: sm.y,
            z: sm.z,
            visibility: rawLandmarks[i]?.visibility ?? 0,
          }));

          // Emit onPose on every frame a pose was found (even before calibration
          // completes, and even if some landmarks have low visibility) so the UI
          // can show framing hints. Visibility gating below applies ONLY to
          // calibration counting. The sole exception is an empty landmarks array,
          // handled by the `firstPose.length > 0` check above.
          this.callbacks?.onPose(this.normalizePose(landmarks, timestamp));

          // Calibration: only count frames where all key landmarks are visible.
          if (!this.calibrationData && this.checkKeyLandmarksVisible(landmarks)) {
            this.calibrationLandmarks.push(landmarks.map((lm) => ({ ...lm })));
            this.calibrationFrames++;

            if (this.calibrationFrames >= CALIBRATION_TARGET_FRAMES) {
              this.calibrationData = this.computeCalibration();
              this.calibrationLandmarks = [];
              if (this.calibrationData) {
                this.callbacks?.onCalibration?.(1, this.calibrationData);
              } else {
                this.callbacks?.onCalibration?.(this.getCalibrationProgress(), null);
              }
            } else {
              this.callbacks?.onCalibration?.(this.getCalibrationProgress(), null);
            }
          }
        }
      } catch (error) {
        console.error('Pose detection error:', error);
        this.callbacks?.onError(error instanceof Error ? error : new Error(String(error)));
      }
    }

    this.animationFrameId = requestAnimationFrame(this.detectLoop);
  };

  private checkKeyLandmarksVisible(landmarks: Landmark[]): boolean {
    const requiredIndices = [
      LANDMARKS.LEFT_SHOULDER,
      LANDMARKS.RIGHT_SHOULDER,
      LANDMARKS.LEFT_HIP,
      LANDMARKS.RIGHT_HIP,
      LANDMARKS.LEFT_KNEE,
      LANDMARKS.RIGHT_KNEE,
      LANDMARKS.LEFT_ANKLE,
      LANDMARKS.RIGHT_ANKLE,
      LANDMARKS.LEFT_WRIST,
      LANDMARKS.RIGHT_WRIST,
    ];

    return requiredIndices.every((i) => (landmarks[i]?.visibility ?? 0) > KEY_VISIBILITY_THRESHOLD);
  }

  /**
   * Raw distance guarded against divide-by-zero downstream: a near-zero raw
   * value falls back to the calibrated raw value, then to EPSILON.
   */
  private guardedDistance(raw: number, calibrated: number | undefined): number {
    if (raw > EPSILON) return raw;
    return calibrated !== undefined && calibrated > EPSILON ? calibrated : EPSILON;
  }

  private computeCalibration(): CalibrationData | null {
    if (this.calibrationLandmarks.length === 0) return null;

    // Average the calibration frames
    const landmarkCount = this.calibrationLandmarks[0]?.length ?? 33;
    const avgLandmarks: Landmark[] = Array.from({ length: landmarkCount }, () => ({
      x: 0,
      y: 0,
      z: 0,
      visibility: 0,
    }));

    for (const frame of this.calibrationLandmarks) {
      frame.forEach((lm, i) => {
        const target = avgLandmarks[i];
        if (!target) return;
        target.x += lm.x;
        target.y += lm.y;
        target.z += lm.z;
      });
    }

    const count = this.calibrationLandmarks.length;
    avgLandmarks.forEach((lm) => {
      lm.x /= count;
      lm.y /= count;
      lm.z /= count;
    });

    const leftShoulder = landmarkAt(avgLandmarks, LANDMARKS.LEFT_SHOULDER);
    const rightShoulder = landmarkAt(avgLandmarks, LANDMARKS.RIGHT_SHOULDER);
    const leftHip = landmarkAt(avgLandmarks, LANDMARKS.LEFT_HIP);
    const rightHip = landmarkAt(avgLandmarks, LANDMARKS.RIGHT_HIP);

    const shoulderCenter = midpoint(leftShoulder, rightShoulder);
    const hipCenter = midpoint(leftHip, rightHip);

    // Exactly the CalibrationData fields (raw, averaged, image-normalized units).
    return {
      shoulderWidth: this.guardedDistance(distance2d(leftShoulder, rightShoulder), undefined),
      torsoLength: this.guardedDistance(distance2d(shoulderCenter, hipCenter), undefined),
      standingHipY: hipCenter.y,
      timestamp: Date.now(),
    };
  }

  private normalizePose(landmarks: Landmark[], timestamp: number): NormalizedPose {
    const leftShoulder = landmarkAt(landmarks, LANDMARKS.LEFT_SHOULDER);
    const rightShoulder = landmarkAt(landmarks, LANDMARKS.RIGHT_SHOULDER);
    const leftHip = landmarkAt(landmarks, LANDMARKS.LEFT_HIP);
    const rightHip = landmarkAt(landmarks, LANDMARKS.RIGHT_HIP);

    const shoulderCenter = midpoint(leftShoulder, rightShoulder);
    const hipCenter = midpoint(leftHip, rightHip);

    // Shared contract: shoulderWidth/torsoLength are the RAW current-frame
    // distances in image-normalized units (NOT ratios vs. calibration) —
    // detectors divide by them for scale invariance. Near-zero raw values
    // fall back to the calibrated raw value / EPSILON (see guardedDistance).
    const shoulderWidth = this.guardedDistance(
      distance2d(leftShoulder, rightShoulder),
      this.calibrationData?.shoulderWidth
    );
    const torsoLength = this.guardedDistance(
      distance2d(shoulderCenter, hipCenter),
      this.calibrationData?.torsoLength
    );

    return {
      landmarks,
      shoulderWidth,
      torsoLength,
      hipCenter,
      shoulderCenter,
      timestamp,
    };
  }

  getCalibrationData(): CalibrationData | null {
    return this.calibrationData;
  }

  isCalibrated(): boolean {
    return this.calibrationData !== null;
  }

  getCalibrationProgress(): number {
    if (this.calibrationData) return 1;
    return Math.min(this.calibrationFrames / CALIBRATION_TARGET_FRAMES, 1);
  }

  resetCalibration(): void {
    this.calibrationData = null;
    this.calibrationFrames = 0;
    this.calibrationLandmarks = [];
    this.smoother.reset();
    this.callbacks?.onCalibration?.(0, null);
  }

  dispose(): void {
    this.stop();
    try {
      this.poseLandmarker?.close();
    } catch (error) {
      console.error('PoseLandmarker close failed:', error);
    }
    this.poseLandmarker = null;
    this.videoElement = null;
    this.callbacks = null;
  }
}

// Singleton instance
let poseEngineInstance: PoseEngine | null = null;

export function getPoseEngine(): PoseEngine {
  if (!poseEngineInstance) {
    poseEngineInstance = new PoseEngine();
  }
  return poseEngineInstance;
}

export function disposePoseEngine(): void {
  if (poseEngineInstance) {
    poseEngineInstance.dispose();
    poseEngineInstance = null;
  }
}
