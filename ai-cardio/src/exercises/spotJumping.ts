// Spot Jumping Detector
// Vertical hip displacement vs a standing baseline. A jump counts once
// when displacement crosses the jump threshold while armed; the detector
// must then return below the re-arm threshold before the next rep
// (armed/disarmed hysteresis, 250ms cooldown).

import type { DetectorResult, NormalizedPose } from '../types';
import { BaseDetector } from './baseDetector';
import { LANDMARKS } from '../vision';

const CAL_TIME_MS = 1000; // ~1s of self-calibration (or 30 frames)
const CAL_FRAMES = 30;
const CAL_ACCEPT_DISPLACEMENT = 0.08; // only sample while near-standing
const JUMP_THRESHOLD = 0.12; // torso lengths of hip rise
const REARM_THRESHOLD = 0.06;
const REP_COOLDOWN_MS = 250;

export class SpotJumpingDetector extends BaseDetector {
  private standingHipY = 0;
  private baselineReady = false;
  private calStartTime: number | null = null;
  private calFrames = 0;
  private calSum = 0;
  private calCount = 0;

  private armed = false;
  private lastDisplacement = 0;
  private currentJumpPeak = 0;
  private lastRepTime = Number.NEGATIVE_INFINITY;

  update(pose: NormalizedPose): DetectorResult {
    const now = pose.timestamp;

    const leftHip = this.getLandmark(pose, LANDMARKS.LEFT_HIP);
    const rightHip = this.getLandmark(pose, LANDMARKS.RIGHT_HIP);

    if (
      !leftHip ||
      !rightHip ||
      !this.areLandmarksVisible(pose, [LANDMARKS.LEFT_HIP, LANDMARKS.RIGHT_HIP])
    ) {
      return this.createResult(pose, 'neutral', 'Step into view', false, {
        debug: this.getDebugInfo(),
      });
    }

    const hipY = pose.hipCenter.y;
    const torsoScale = this.effectiveTorsoLength(pose);

    // Self-calibration (only when initialize() had no usable calibration):
    // average hip Y for ~1s / 30 frames, accepting samples only while the
    // displacement from the running baseline stays small.
    if (!this.baselineReady) {
      if (this.calStartTime === null) {
        this.calStartTime = now;
      }

      let accepted = this.calCount === 0;
      if (!accepted && torsoScale > 0) {
        const candidate = (this.standingHipY - hipY) / torsoScale;
        accepted = Math.abs(candidate) <= CAL_ACCEPT_DISPLACEMENT;
      }
      if (accepted) {
        this.calSum += hipY;
        this.calCount++;
        this.standingHipY = this.calSum / this.calCount;
      }
      this.calFrames++;

      const elapsed = now - this.calStartTime;
      if (elapsed >= CAL_TIME_MS || this.calFrames >= CAL_FRAMES) {
        this.baselineReady = true;
        // fall through and evaluate this frame as a live frame
      } else {
        this.lastDisplacement = torsoScale > 0 ? (this.standingHipY - hipY) / torsoScale : 0;
        return this.createResult(pose, 'neutral', 'Calibrating standing position...', false, {
          additionalData: {
            displacement: this.lastDisplacement,
            standingHipY: this.standingHipY,
          },
          debug: this.getDebugInfo(),
        });
      }
    }

    const displacement = torsoScale > 0 ? (this.standingHipY - hipY) / torsoScale : 0;
    this.lastDisplacement = displacement;

    let repTriggered = false;
    if (this.armed) {
      if (displacement > JUMP_THRESHOLD) {
        this.currentJumpPeak = displacement;
        this.armed = false;
        if (now - this.lastRepTime >= REP_COOLDOWN_MS) {
          this.currentCount++;
          this.lastRepTime = now;
          repTriggered = true;
        }
      }
    } else {
      if (displacement > JUMP_THRESHOLD) {
        this.currentJumpPeak = Math.max(this.currentJumpPeak, displacement);
      }
      if (displacement <= REARM_THRESHOLD) {
        this.armed = true;
      }
    }
    if (displacement > JUMP_THRESHOLD && !this.armed) {
      this.currentJumpPeak = Math.max(this.currentJumpPeak, displacement);
    }

    let type: 'good' | 'neutral';
    let text: string;
    if (repTriggered) {
      type = 'good';
      text = `Jump ${this.currentCount}!`;
    } else if (displacement > JUMP_THRESHOLD) {
      type = 'good';
      text = 'Explosive!';
    } else if (displacement > REARM_THRESHOLD) {
      type = 'neutral';
      text = 'Jump higher';
    } else {
      type = 'neutral';
      text = 'Load and explode';
    }

    const metrics = {
      displacement,
      verticalDisplacement: displacement,
      currentHeight: Math.max(0, displacement),
      maxHeight: this.currentJumpPeak,
      standingHipY: this.standingHipY,
    };

    return this.createResult(pose, type, text, repTriggered, {
      additionalData: metrics,
      debug: {
        count: this.currentCount,
        displacement,
        standingHipY: this.standingHipY,
        hipY,
        maxHeight: this.currentJumpPeak,
        armed: this.armed ? 1 : 0,
      },
    });
  }

  reset(): void {
    this.currentCount = 0;

    // Prefer the calibration standing hip Y when it looks usable;
    // otherwise self-calibrate over the first ~1s of live frames.
    const calHipY = this.calibration?.standingHipY;
    if (calHipY !== undefined && Number.isFinite(calHipY) && calHipY > 0) {
      this.standingHipY = calHipY;
      this.baselineReady = true;
      this.calSum = calHipY;
      this.calCount = 1;
    } else {
      this.standingHipY = 0;
      this.baselineReady = false;
      this.calSum = 0;
      this.calCount = 0;
    }
    this.calStartTime = null;
    this.calFrames = 0;

    this.armed = false;
    this.lastDisplacement = 0;
    this.currentJumpPeak = 0;
    this.lastRepTime = Number.NEGATIVE_INFINITY;
    this.lastFeedback = { type: 'neutral', text: '' };
    this.feedbackCooldown = 0;
  }

  getDebugInfo(): Record<string, number> {
    return {
      count: this.currentCount,
      displacement: this.lastDisplacement,
      standingHipY: this.standingHipY,
      armed: this.armed ? 1 : 0,
      baselineReady: this.baselineReady ? 1 : 0,
    };
  }
}
