// Jumping Jacks Detector
// Tracks ankle spread and wrist height relative to the hips.
// State machine: CLOSED -> OPEN -> CLOSED = 1 rep (counted once, on the
// OPEN -> CLOSED transition, with a 250ms refractory).

import type { DetectorResult, NormalizedPose } from '../types';
import { BaseDetector } from './baseDetector';
import { distance2d } from '../utils/math';
import { LANDMARKS } from '../vision';

// Normalized thresholds (ankle spread in shoulder widths: standing ~1.0,
// fully open ~1.8-2.5; wrist height in torso lengths: 0 at hips, 1 at
// shoulders, >=1.3 overhead). Wide hysteresis between open and close so
// jitter near a threshold cannot manufacture reps.
const OPEN_ANKLE_SPREAD = 1.35;
const OPEN_WRIST_HEIGHT = 0.85;
const CLOSED_ANKLE_SPREAD = 1.2;
const CLOSED_WRIST_HEIGHT = 0.55;
const REP_COOLDOWN_MS = 250;

export class JumpingJacksDetector extends BaseDetector {
  private phase: 'closed' | 'open' = 'closed';
  private lastRepTime = Number.NEGATIVE_INFINITY;
  private lastAnkleSpread = 0;
  private lastWristHeight = 0;

  update(pose: NormalizedPose): DetectorResult {
    const now = pose.timestamp;

    const leftAnkle = this.getLandmark(pose, LANDMARKS.LEFT_ANKLE);
    const rightAnkle = this.getLandmark(pose, LANDMARKS.RIGHT_ANKLE);
    const leftWrist = this.getLandmark(pose, LANDMARKS.LEFT_WRIST);
    const rightWrist = this.getLandmark(pose, LANDMARKS.RIGHT_WRIST);
    const leftHip = this.getLandmark(pose, LANDMARKS.LEFT_HIP);
    const rightHip = this.getLandmark(pose, LANDMARKS.RIGHT_HIP);

    if (
      !leftAnkle ||
      !rightAnkle ||
      !leftWrist ||
      !rightWrist ||
      !leftHip ||
      !rightHip ||
      !this.areLandmarksVisible(pose, [
        LANDMARKS.LEFT_ANKLE,
        LANDMARKS.RIGHT_ANKLE,
        LANDMARKS.LEFT_WRIST,
        LANDMARKS.RIGHT_WRIST,
        LANDMARKS.LEFT_HIP,
        LANDMARKS.RIGHT_HIP,
      ])
    ) {
      return this.createResult(pose, 'neutral', 'Step into view', false, {
        debug: this.getDebugInfo(),
      });
    }

    // Normalized ankle spread: standing ~1.0, open ~1.8-2.5.
    const shoulderScale = this.effectiveShoulderWidth(pose);
    const ankleSpread = shoulderScale > 0 ? distance2d(leftAnkle, rightAnkle) / shoulderScale : 0;

    // Normalized wrist height: 0 at hips, 1 at shoulders, >1 above.
    const torsoScale = this.effectiveTorsoLength(pose);
    const avgWristY = (leftWrist.y + rightWrist.y) / 2;
    const wristHeight = torsoScale > 0 ? (pose.hipCenter.y - avgWristY) / torsoScale : 0;

    this.lastAnkleSpread = ankleSpread;
    this.lastWristHeight = wristHeight;

    // Single combined state machine: both signals must reach their OPEN
    // thresholds to open, and both must fall to their CLOSED thresholds
    // to close (and count). One count field, incremented exactly once.
    let repTriggered = false;
    if (this.phase === 'closed') {
      if (ankleSpread >= OPEN_ANKLE_SPREAD && wristHeight >= OPEN_WRIST_HEIGHT) {
        this.phase = 'open';
      }
    } else {
      // phase === 'open'
      if (ankleSpread <= CLOSED_ANKLE_SPREAD && wristHeight <= CLOSED_WRIST_HEIGHT) {
        this.phase = 'closed';
        if (now - this.lastRepTime >= REP_COOLDOWN_MS) {
          this.currentCount++;
          this.lastRepTime = now;
          repTriggered = true;
        }
      }
    }

    let type: 'good' | 'warn' | 'neutral';
    let text: string;
    if (repTriggered) {
      type = 'good';
      text = `Rep ${this.currentCount}!`;
    } else if (this.phase === 'open') {
      type = 'good';
      text = 'Great! Now close';
    } else if (ankleSpread >= OPEN_ANKLE_SPREAD && wristHeight < OPEN_WRIST_HEIGHT) {
      type = 'warn';
      text = 'Raise your arms';
    } else if (wristHeight >= OPEN_WRIST_HEIGHT && ankleSpread < OPEN_ANKLE_SPREAD) {
      type = 'warn';
      text = 'Spread your feet';
    } else {
      type = 'neutral';
      text = 'Ready';
    }

    const metrics = {
      ankleSpread,
      wristHeight,
      isOpen: this.phase === 'open' ? 1 : 0,
    };

    return this.createResult(pose, type, text, repTriggered, {
      additionalData: metrics,
      debug: { count: this.currentCount, ...metrics },
    });
  }

  reset(): void {
    this.currentCount = 0;
    this.phase = 'closed';
    this.lastRepTime = Number.NEGATIVE_INFINITY;
    this.lastAnkleSpread = 0;
    this.lastWristHeight = 0;
    this.lastFeedback = { type: 'neutral', text: '' };
    this.feedbackCooldown = 0;
  }

  getDebugInfo(): Record<string, number> {
    return {
      count: this.currentCount,
      ankleSpread: this.lastAnkleSpread,
      wristHeight: this.lastWristHeight,
      isOpen: this.phase === 'open' ? 1 : 0,
    };
  }
}
