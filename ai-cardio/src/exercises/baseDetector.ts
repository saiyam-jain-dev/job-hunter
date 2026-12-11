// Base exercise detector class

import type {
  CalibrationData,
  DetectorResult,
  ExerciseConfig,
  ExerciseDetector,
  ExerciseState,
  FeedbackMessage,
  Landmark,
  NormalizedPose,
} from '../types';

// Hysteresis state machine for rep counting.
// Retained as a shared utility (exported via exercises/index.ts); the
// detectors below use explicit, exercise-specific state machines.
export class HysteresisCounter {
  private state: 'idle' | 'up' | 'down' | 'bottom' = 'idle';
  private count = 0;
  private lastStateChange = 0;
  private readonly upThreshold: number;
  private readonly downThreshold: number;
  private readonly hysteresis: number;
  private readonly minDuration: number; // ms

  constructor(upThreshold: number, downThreshold: number, hysteresis: number = 10, minDuration: number = 150) {
    this.upThreshold = upThreshold;
    this.downThreshold = downThreshold;
    this.hysteresis = hysteresis;
    this.minDuration = minDuration;
  }

  update(value: number, timestamp: number): { count: number; state: 'idle' | 'up' | 'down' | 'bottom'; triggered: boolean } {
    let triggered = false;

    switch (this.state) {
      case 'idle':
        if (value >= this.upThreshold - this.hysteresis) {
          this.state = 'up';
          this.lastStateChange = timestamp;
        }
        break;

      case 'up':
        if (value <= this.downThreshold + this.hysteresis) {
          this.state = 'down';
          this.lastStateChange = timestamp;
        } else if (value < this.upThreshold - this.hysteresis) {
          this.state = 'idle';
        }
        break;

      case 'down':
        if (value <= this.downThreshold) {
          this.state = 'bottom';
          this.lastStateChange = timestamp;
        } else if (value >= this.upThreshold - this.hysteresis && timestamp - this.lastStateChange >= this.minDuration) {
          this.state = 'up';
          this.count++;
          triggered = true;
          this.lastStateChange = timestamp;
        } else if (value > this.upThreshold - this.hysteresis) {
          this.state = 'up';
          this.lastStateChange = timestamp;
        }
        break;

      case 'bottom':
        if (value >= this.upThreshold - this.hysteresis && timestamp - this.lastStateChange >= this.minDuration) {
          this.state = 'up';
          this.count++;
          triggered = true;
          this.lastStateChange = timestamp;
        } else if (value > this.downThreshold + this.hysteresis) {
          this.state = 'down';
          this.lastStateChange = timestamp;
        }
        break;
    }

    return { count: this.count, state: this.state, triggered };
  }

  getCount(): number {
    return this.count;
  }

  getState(): 'idle' | 'up' | 'down' | 'bottom' {
    return this.state;
  }

  reset(): void {
    this.state = 'idle';
    this.count = 0;
    this.lastStateChange = 0;
  }
}

// Peak detector for running/jumping.
// Retained as a shared utility (exported via exercises/index.ts).
export class PeakDetector {
  private values: number[] = [];
  private timestamps: number[] = [];
  private lastPeakTime = Number.NEGATIVE_INFINITY;
  private readonly windowSize: number;
  private readonly minProminence: number;
  private readonly refractoryPeriod: number;
  private count = 0;

  constructor(windowSize: number = 10, minProminence: number = 0.05, refractoryPeriod: number = 200) {
    this.windowSize = windowSize;
    this.minProminence = minProminence;
    this.refractoryPeriod = refractoryPeriod;
  }

  update(value: number, timestamp: number): { count: number; isPeak: boolean; prominence: number } {
    this.values.push(value);
    this.timestamps.push(timestamp);

    if (this.values.length > this.windowSize) {
      this.values.shift();
      this.timestamps.shift();
    }

    let isPeak = false;
    let prominence = 0;

    if (this.values.length >= 3) {
      const mid = this.values.length - 2;
      const left = this.values[mid - 1];
      const center = this.values[mid];
      const right = this.values[mid + 1];
      const midTime = this.timestamps[mid];

      if (left !== undefined && center !== undefined && right !== undefined && midTime !== undefined) {
        if (center > left && center > right) {
          prominence = Math.min(center - left, center - right);

          if (prominence >= this.minProminence && midTime - this.lastPeakTime >= this.refractoryPeriod) {
            isPeak = true;
            this.count++;
            this.lastPeakTime = midTime;
          }
        }
      }
    }

    return { count: this.count, isPeak, prominence };
  }

  getCount(): number {
    return this.count;
  }

  reset(): void {
    this.values = [];
    this.timestamps = [];
    this.lastPeakTime = Number.NEGATIVE_INFINITY;
    this.count = 0;
  }
}

// Base detector class
export abstract class BaseDetector implements ExerciseDetector {
  protected config!: ExerciseConfig;
  protected calibration!: CalibrationData;
  /** Current rep/second count. Subclasses update this; createResult() reports it. */
  protected currentCount = 0;
  protected lastFeedback: FeedbackMessage = { type: 'neutral', text: '' };
  protected feedbackCooldown = 0;
  protected readonly FEEDBACK_COOLDOWN = 2000; // ms

  abstract update(pose: NormalizedPose): DetectorResult;
  abstract reset(): void;
  abstract getDebugInfo(): Record<string, number>;

  initialize(config: ExerciseConfig, calibration: CalibrationData): void {
    this.config = config;
    this.calibration = calibration;
    this.currentCount = 0;
    // Polymorphic: subclasses' reset() must reset currentCount and all
    // detector-local state (counters, calibration, timestamps, feedback).
    this.reset();
  }

  protected createFeedback(type: FeedbackMessage['type'], text: string, speak: boolean = false): FeedbackMessage {
    const feedback: FeedbackMessage = { type, text, speak };
    this.lastFeedback = feedback;
    this.feedbackCooldown = Date.now();
    return feedback;
  }

  /**
   * Build a DetectorResult from the current detector state.
   * The count comes from `currentCount` (subclasses keep it updated),
   * unless `options.count` is supplied, in which case currentCount is
   * synced to it. `speak` is only present on the feedback when true, so
   * a rep frame speaks exactly once (the caller handles milestones).
   */
  protected createResult(
    pose: NormalizedPose,
    type: FeedbackMessage['type'],
    text: string,
    speak: boolean = false,
    options: {
      count?: number;
      progress?: number;
      isActive?: boolean;
      feedback?: FeedbackMessage;
      additionalData?: Record<string, number>;
      debug?: Record<string, number>;
    } = {},
  ): DetectorResult {
    void pose;

    if (options.count !== undefined) {
      this.currentCount = options.count;
    }
    const count = this.currentCount;

    const feedback: FeedbackMessage =
      options.feedback !== undefined
        ? { ...options.feedback }
        : speak
          ? { type, text, speak: true }
          : { type, text };
    this.lastFeedback = feedback;

    const state: ExerciseState = {
      count,
      isActive: options.isActive ?? true,
      feedback,
      progress: options.progress ?? 0,
    };
    if (options.additionalData !== undefined) {
      state.additionalData = options.additionalData;
    }

    return options.debug !== undefined ? { count, state, debug: options.debug } : { count, state };
  }

  protected getLandmark(pose: NormalizedPose, index: number) {
    return pose.landmarks[index];
  }

  protected getRequiredLandmarks(pose: NormalizedPose, indices: number[]): Landmark[] {
    return indices
      .map((i) => pose.landmarks[i])
      .filter((l): l is Landmark => l !== undefined && l.visibility > 0.6);
  }

  protected areLandmarksVisible(pose: NormalizedPose, indices: number[], threshold: number = 0.6): boolean {
    return indices.every((i) => (pose.landmarks[i]?.visibility ?? 0) > threshold);
  }

  /**
   * Resolve a scale (shoulder width / torso length) for normalizing a raw
   * distance. Per contract NormalizedPose carries RAW distances in image
   * units (~0.1-0.5), so the live pose value is preferred. If the live
   * value looks already-normalized (~1, as some pose engines emit), fall
   * back to the raw calibration value so thresholds stay in normalized units.
   */
  protected resolveScale(rawValue: number, calibrationValue: number | undefined): number {
    if (Number.isFinite(rawValue) && rawValue > 0.02 && rawValue < 0.85) return rawValue;
    if (
      calibrationValue !== undefined &&
      Number.isFinite(calibrationValue) &&
      calibrationValue > 0.02 &&
      calibrationValue < 0.85
    ) {
      return calibrationValue;
    }
    if (Number.isFinite(rawValue) && rawValue > 0) return rawValue;
    if (calibrationValue !== undefined && Number.isFinite(calibrationValue) && calibrationValue > 0) {
      return calibrationValue;
    }
    return 1;
  }

  protected effectiveShoulderWidth(pose: NormalizedPose): number {
    return this.resolveScale(pose.shoulderWidth, this.calibration?.shoulderWidth);
  }

  protected effectiveTorsoLength(pose: NormalizedPose): number {
    return this.resolveScale(pose.torsoLength, this.calibration?.torsoLength);
  }
}
