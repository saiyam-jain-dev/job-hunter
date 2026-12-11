// Spot Running / High Knees Detector
// Per-leg knee-lift peak detection relative to the LIVE hip center
// (pose.hipCenter.y), normalized by torso length. Each knee lift counts
// as one rep. No blocking calibration: live hip Y + torso normalization
// needs no baseline frames.

import type { DetectorResult, NormalizedPose } from '../types';
import { BaseDetector } from './baseDetector';
import { LANDMARKS } from '../vision';

// Knee lift = (hipY - kneeY) / torsoLength. Standing: about -0.8.
// Knee at hip height: 0. Knee above hip: positive.
const UP_THRESHOLD = 0; // knee reaches hip height = a lift peak
const REARM_THRESHOLD = -0.2; // knee clearly back down before the next lift
const REARM_DROP = 0.18; // ...or knee has fallen this far from its peak
const PER_LEG_REFRACTORY_MS = 200;
const GLOBAL_REFRACTORY_MS = 120;

type LegPhase = 'down' | 'up';

interface LegState {
  phase: LegPhase;
  /** Highest lift seen since this leg last left the down position. */
  peak: number;
  count: number;
  lastRepTime: number;
}

function freshLeg(): LegState {
  return { phase: 'down', peak: 0, count: 0, lastRepTime: Number.NEGATIVE_INFINITY };
}

export class SpotRunningDetector extends BaseDetector {
  private leftLeg: LegState = freshLeg();
  private rightLeg: LegState = freshLeg();
  private lastGlobalRepTime = Number.NEGATIVE_INFINITY;
  private lastLegCode = 0; // 0 = none, 1 = left, 2 = right
  private lastLeftKneeHeight = 0;
  private lastRightKneeHeight = 0;

  update(pose: NormalizedPose): DetectorResult {
    const now = pose.timestamp;

    const leftKnee = this.getLandmark(pose, LANDMARKS.LEFT_KNEE);
    const rightKnee = this.getLandmark(pose, LANDMARKS.RIGHT_KNEE);
    const leftHip = this.getLandmark(pose, LANDMARKS.LEFT_HIP);
    const rightHip = this.getLandmark(pose, LANDMARKS.RIGHT_HIP);

    if (
      !leftKnee ||
      !rightKnee ||
      !leftHip ||
      !rightHip ||
      !this.areLandmarksVisible(pose, [
        LANDMARKS.LEFT_KNEE,
        LANDMARKS.RIGHT_KNEE,
        LANDMARKS.LEFT_HIP,
        LANDMARKS.RIGHT_HIP,
      ])
    ) {
      return this.createResult(pose, 'neutral', 'Step into view', false, {
        debug: this.getDebugInfo(),
      });
    }

    // Live hip center every frame (not a stale calibration baseline).
    const hipY = pose.hipCenter.y;
    const torsoScale = this.effectiveTorsoLength(pose);
    const leftKneeHeight = torsoScale > 0 ? (hipY - leftKnee.y) / torsoScale : 0;
    const rightKneeHeight = torsoScale > 0 ? (hipY - rightKnee.y) / torsoScale : 0;
    this.lastLeftKneeHeight = leftKneeHeight;
    this.lastRightKneeHeight = rightKneeHeight;

    const leftRep = this.processLeg(this.leftLeg, leftKneeHeight, now, 1);
    const rightRep = this.processLeg(this.rightLeg, rightKneeHeight, now, 2);
    const repTriggered = leftRep || rightRep;

    let type: 'good' | 'warn' | 'neutral';
    let text: string;
    if (repTriggered) {
      type = 'good';
      text = `Step ${this.currentCount}!`;
    } else if (Math.max(leftKneeHeight, rightKneeHeight) >= UP_THRESHOLD) {
      type = 'good';
      text = 'Drive those knees!';
    } else if (Math.max(leftKneeHeight, rightKneeHeight) > REARM_THRESHOLD) {
      type = 'warn';
      text = 'Lift your knees higher';
    } else {
      type = 'neutral';
      text = 'Run in place';
    }

    const metrics = {
      leftKneeHeight,
      rightKneeHeight,
      leftCount: this.leftLeg.count,
      rightCount: this.rightLeg.count,
      lastLeg: this.lastLegCode,
    };

    return this.createResult(pose, type, text, repTriggered, {
      additionalData: metrics,
      debug: { count: this.currentCount, ...metrics },
    });
  }

  /**
   * Advance one leg's peak state machine. A rep is counted when the leg
   * crosses UP_THRESHOLD from the down phase; the leg must then come back
   * down (below REARM_THRESHOLD, or well below its peak) before it can
   * count again. Refractory: 200ms per leg, 120ms globally. Alternation
   * is not forced - each leg counts independently whenever it lifts.
   */
  private processLeg(leg: LegState, lift: number, now: number, legCode: number): boolean {
    if (leg.phase === 'down') {
      leg.peak = Math.max(leg.peak, lift);
      if (lift >= UP_THRESHOLD) {
        leg.phase = 'up';
        leg.peak = lift;
        const perLegOk = now - leg.lastRepTime >= PER_LEG_REFRACTORY_MS;
        const globalOk = now - this.lastGlobalRepTime >= GLOBAL_REFRACTORY_MS;
        if (perLegOk && globalOk) {
          leg.count++;
          this.currentCount++;
          leg.lastRepTime = now;
          this.lastGlobalRepTime = now;
          this.lastLegCode = legCode;
          return true;
        }
      }
      return false;
    }

    // phase === 'up': track the peak, re-arm only once the knee is back down.
    leg.peak = Math.max(leg.peak, lift);
    if (lift <= REARM_THRESHOLD || (lift < UP_THRESHOLD && lift <= leg.peak - REARM_DROP)) {
      leg.phase = 'down';
      leg.peak = lift;
    }
    return false;
  }

  reset(): void {
    this.currentCount = 0;
    this.leftLeg = freshLeg();
    this.rightLeg = freshLeg();
    this.lastGlobalRepTime = Number.NEGATIVE_INFINITY;
    this.lastLegCode = 0;
    this.lastLeftKneeHeight = 0;
    this.lastRightKneeHeight = 0;
    this.lastFeedback = { type: 'neutral', text: '' };
    this.feedbackCooldown = 0;
  }

  getDebugInfo(): Record<string, number> {
    return {
      count: this.currentCount,
      leftKneeHeight: this.lastLeftKneeHeight,
      rightKneeHeight: this.lastRightKneeHeight,
      leftCount: this.leftLeg.count,
      rightCount: this.rightLeg.count,
      lastLeg: this.lastLegCode,
    };
  }
}
