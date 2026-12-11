// Plank Detector
// Isometric hold - tracks shoulder-hip-ankle alignment angle.
// Valid form accumulates seconds; count = floor(valid seconds).

import type { DetectorResult, Landmark, NormalizedPose } from '../types';
import { BaseDetector } from './baseDetector';
import { angle3points } from '../utils/math';
import { LANDMARKS } from '../vision';

const IDEAL_MIN = 165;
const IDEAL_MAX = 195;
const WARN_MIN = 160;
const WARN_MAX = 200;
const DT_CAP_SECONDS = 0.5;
const BAD_SPEAK_COOLDOWN_MS = 3000;

export class PlankDetector extends BaseDetector {
  private validHoldTime = 0;
  private totalTime = 0;
  private lastTimestamp: number | null = null;
  private lastAngle = 180;
  private lastHipsHigh = 0;
  private lastBadSpeakAt = Number.NEGATIVE_INFINITY;

  update(pose: NormalizedPose): DetectorResult {
    const now = pose.timestamp;

    const leftShoulder = this.getLandmark(pose, LANDMARKS.LEFT_SHOULDER);
    const leftHip = this.getLandmark(pose, LANDMARKS.LEFT_HIP);
    const leftAnkle = this.getLandmark(pose, LANDMARKS.LEFT_ANKLE);
    const rightShoulder = this.getLandmark(pose, LANDMARKS.RIGHT_SHOULDER);
    const rightHip = this.getLandmark(pose, LANDMARKS.RIGHT_HIP);
    const rightAnkle = this.getLandmark(pose, LANDMARKS.RIGHT_ANKLE);

    const leftVisible =
      leftShoulder !== undefined &&
      leftHip !== undefined &&
      leftAnkle !== undefined &&
      this.areLandmarksVisible(pose, [LANDMARKS.LEFT_SHOULDER, LANDMARKS.LEFT_HIP, LANDMARKS.LEFT_ANKLE]);
    const rightVisible =
      rightShoulder !== undefined &&
      rightHip !== undefined &&
      rightAnkle !== undefined &&
      this.areLandmarksVisible(pose, [LANDMARKS.RIGHT_SHOULDER, LANDMARKS.RIGHT_HIP, LANDMARKS.RIGHT_ANKLE]);

    if (!leftVisible && !rightVisible) {
      // Pause the clock while out of view so the gap is not counted later.
      this.lastTimestamp = now;
      return this.createResult(pose, 'neutral', 'Step into view', false, {
        debug: this.getDebugInfo(),
      });
    }

    // Side view: pick the side with the higher average visibility.
    const avgVisibility = (a: Landmark, b: Landmark, c: Landmark) =>
      (a.visibility + b.visibility + c.visibility) / 3;

    const useLeft =
      leftVisible &&
      (!rightVisible ||
        avgVisibility(leftShoulder!, leftHip!, leftAnkle!) >=
          avgVisibility(rightShoulder!, rightHip!, rightAnkle!));

    const shoulder = useLeft ? leftShoulder! : rightShoulder!;
    const hip = useLeft ? leftHip! : rightHip!;
    const ankle = useLeft ? leftAnkle! : rightAnkle!;

    // angle3points returns 0-180 (180 = perfectly straight), so both a sag
    // and a pike read < 180. Direction (raise vs lower) is resolved
    // geometrically below rather than from the magnitude alone.
    const angle = angle3points(shoulder, hip, ankle);
    this.lastAngle = angle;

    const hipsHigh = this.isHipHigh(shoulder, hip, ankle);
    this.lastHipsHigh = hipsHigh ? 1 : 0;

    const isValid = angle >= IDEAL_MIN && angle <= IDEAL_MAX;

    if (this.lastTimestamp !== null) {
      const dtRaw = (now - this.lastTimestamp) / 1000;
      const dt = Math.min(Math.max(dtRaw, 0), DT_CAP_SECONDS);
      this.totalTime += dt;
      if (isValid) {
        this.validHoldTime += dt;
      }
    }
    this.lastTimestamp = now;

    this.currentCount = Math.floor(this.validHoldTime);

    let type: 'good' | 'warn' | 'bad';
    let text: string;
    let speak = false;

    if (isValid) {
      type = 'good';
      text = 'Perfect form';
    } else if (angle < WARN_MIN || angle > WARN_MAX) {
      type = 'bad';
      // >200 can only occur if an angle helper ever returns signed
      // 0-360 values; treat it as hips-too-high per contract.
      text = angle > WARN_MAX || hipsHigh ? 'Lower your hips' : 'Raise your hips';
      if (now - this.lastBadSpeakAt >= BAD_SPEAK_COOLDOWN_MS) {
        speak = true;
        this.lastBadSpeakAt = now;
      }
    } else if (angle < IDEAL_MIN) {
      type = 'warn';
      text = hipsHigh ? 'Slightly lower hips' : 'Slightly raise hips';
    } else {
      // angle > IDEAL_MAX (warn zone above the ideal band)
      type = 'warn';
      text = 'Slightly lower hips';
    }

    const metrics = {
      angle,
      validTime: this.validHoldTime,
      totalTime: this.totalTime,
      formQuality: isValid ? 1 : 0,
      hipsHigh: this.lastHipsHigh,
    };

    return this.createResult(pose, type, text, speak, {
      additionalData: metrics,
      debug: {
        angle,
        validHoldTime: this.validHoldTime,
        totalTime: this.totalTime,
        count: this.currentCount,
        hipsHigh: this.lastHipsHigh,
      },
    });
  }

  /**
   * True when the hip sits above (image-smaller-Y than) the
   * shoulder->ankle line, i.e. the body is piked / hips too high.
   * False when the hip sags below that line.
   */
  private isHipHigh(
    shoulder: { x: number; y: number },
    hip: { x: number; y: number },
    ankle: { x: number; y: number },
  ): boolean {
    const dx = ankle.x - shoulder.x;
    if (Math.abs(dx) > 1e-4) {
      const t = (hip.x - shoulder.x) / dx;
      const expectedY = shoulder.y + t * (ankle.y - shoulder.y);
      return hip.y < expectedY;
    }
    return hip.y < (shoulder.y + ankle.y) / 2;
  }

  reset(): void {
    this.currentCount = 0;
    this.validHoldTime = 0;
    this.totalTime = 0;
    this.lastTimestamp = null;
    this.lastAngle = 180;
    this.lastHipsHigh = 0;
    this.lastBadSpeakAt = Number.NEGATIVE_INFINITY;
    this.lastFeedback = { type: 'neutral', text: '' };
    this.feedbackCooldown = 0;
  }

  getDebugInfo(): Record<string, number> {
    return {
      count: this.currentCount,
      angle: this.lastAngle,
      validHoldTime: this.validHoldTime,
      totalTime: this.totalTime,
      hipsHigh: this.lastHipsHigh,
    };
  }

  getValidHoldTime(): number {
    return this.validHoldTime;
  }

  getTotalTime(): number {
    return this.totalTime;
  }
}
