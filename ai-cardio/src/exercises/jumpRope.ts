// Jump Rope Detector
// A rep requires BOTH an ankle bounce peak AND wrist oscillation within
// the same ~300ms window. 200ms refractory between reps.

import type { DetectorResult, NormalizedPose } from '../types';
import { BaseDetector } from './baseDetector';
import { LANDMARKS } from '../vision';

const CAL_TIME_MS = 1000; // ~1s of self-calibration (or 30 frames)
const CAL_FRAMES = 30;
const CAL_ACCEPT_DISPLACEMENT = 0.08; // only sample while near-standing
const BOUNCE_THRESHOLD = 0.05; // torso lengths of ankle rise
const REARM_THRESHOLD = 0.02;
const WRIST_THRESHOLD = 0.05; // torso lengths of wrist-center travel
const WRIST_WINDOW_MS = 600; // recent window for wrist amplitude
const MATCH_WINDOW_MS = 300; // bounce and wrist activity must coincide
const REP_COOLDOWN_MS = 200;

interface WristSample {
  x: number;
  y: number;
  timestamp: number;
}

export class JumpRopeDetector extends BaseDetector {
  private standingAnkleY = 0;
  private baselineReady = false;
  private calStartTime: number | null = null;
  private calFrames = 0;
  private calSum = 0;
  private calCount = 0;

  private armed = false;
  private bouncePeak = 0;
  private lastAnkleBounce = 0;
  private lastWristAmplitude = 0;
  private wristHistory: WristSample[] = [];
  private lastWristActiveAt = Number.NEGATIVE_INFINITY;
  private pendingBounceAt: number | null = null;
  private lastRepTime = Number.NEGATIVE_INFINITY;

  update(pose: NormalizedPose): DetectorResult {
    const now = pose.timestamp;

    const leftAnkle = this.getLandmark(pose, LANDMARKS.LEFT_ANKLE);
    const rightAnkle = this.getLandmark(pose, LANDMARKS.RIGHT_ANKLE);
    const leftWrist = this.getLandmark(pose, LANDMARKS.LEFT_WRIST);
    const rightWrist = this.getLandmark(pose, LANDMARKS.RIGHT_WRIST);

    if (
      !leftAnkle ||
      !rightAnkle ||
      !leftWrist ||
      !rightWrist ||
      !this.areLandmarksVisible(pose, [
        LANDMARKS.LEFT_ANKLE,
        LANDMARKS.RIGHT_ANKLE,
        LANDMARKS.LEFT_WRIST,
        LANDMARKS.RIGHT_WRIST,
      ])
    ) {
      return this.createResult(pose, 'neutral', 'Step into view', false, {
        debug: this.getDebugInfo(),
      });
    }

    const torsoScale = this.effectiveTorsoLength(pose);
    const ankleCenterY = (leftAnkle.y + rightAnkle.y) / 2;
    const wristCenter = {
      x: (leftWrist.x + rightWrist.x) / 2,
      y: (leftWrist.y + rightWrist.y) / 2,
    };

    // Wrist-center travel amplitude over the recent window.
    this.wristHistory.push({ x: wristCenter.x, y: wristCenter.y, timestamp: now });
    this.wristHistory = this.wristHistory.filter((s) => now - s.timestamp <= WRIST_WINDOW_MS);
    const wristAmplitude = this.computeWristAmplitude(torsoScale);
    this.lastWristAmplitude = wristAmplitude;
    const wristActive = wristAmplitude >= WRIST_THRESHOLD;

    // Self-calibration: CalibrationData carries no ankle baseline, so
    // average standing ankle Y over ~1s / 30 frames, accepting samples
    // only while near-standing. Wrist samples are recorded meanwhile.
    if (!this.baselineReady) {
      if (this.calStartTime === null) {
        this.calStartTime = now;
      }

      let accepted = this.calCount === 0;
      if (!accepted && torsoScale > 0) {
        const candidate = (this.standingAnkleY - ankleCenterY) / torsoScale;
        accepted = Math.abs(candidate) <= CAL_ACCEPT_DISPLACEMENT;
      }
      if (accepted) {
        this.calSum += ankleCenterY;
        this.calCount++;
        this.standingAnkleY = this.calSum / this.calCount;
      }
      this.calFrames++;

      const elapsed = now - this.calStartTime;
      if (elapsed >= CAL_TIME_MS || this.calFrames >= CAL_FRAMES) {
        this.baselineReady = true;
        // fall through and evaluate this frame as a live frame
      } else {
        const progress = Math.round((this.calFrames / CAL_FRAMES) * 100);
        this.lastAnkleBounce = torsoScale > 0 ? (this.standingAnkleY - ankleCenterY) / torsoScale : 0;
        return this.createResult(pose, 'neutral', `Calibrating... ${progress}%`, false, {
          additionalData: {
            ankleBounce: this.lastAnkleBounce,
            wristOscillation: wristAmplitude,
            standingAnkleY: this.standingAnkleY,
          },
          debug: this.getDebugInfo(),
        });
      }
    }

    if (wristActive) {
      this.lastWristActiveAt = now;
    }
    const wristActiveRecently =
      wristActive || now - this.lastWristActiveAt <= MATCH_WINDOW_MS;

    // Ankle bounce with armed/disarmed hysteresis.
    const ankleBounce = torsoScale > 0 ? (this.standingAnkleY - ankleCenterY) / torsoScale : 0;
    this.lastAnkleBounce = ankleBounce;

    let bounceCrossed = false;
    if (this.armed) {
      if (ankleBounce > BOUNCE_THRESHOLD) {
        this.armed = false;
        this.bouncePeak = ankleBounce;
        bounceCrossed = true;
      }
    } else {
      this.bouncePeak = Math.max(this.bouncePeak, ankleBounce);
      if (ankleBounce <= REARM_THRESHOLD) {
        this.armed = true;
      }
    }
    if (bounceCrossed) {
      this.bouncePeak = Math.max(this.bouncePeak, ankleBounce);
    }

    // Both signals within ~300ms: either the wrist was already active at
    // the bounce crossing, or it becomes active within the window after.
    let repTriggered = false;
    if (bounceCrossed) {
      if (wristActiveRecently) {
        this.pendingBounceAt = null;
        if (now - this.lastRepTime >= REP_COOLDOWN_MS) {
          this.currentCount++;
          this.lastRepTime = now;
          repTriggered = true;
        }
      } else {
        this.pendingBounceAt = now;
      }
    } else if (this.pendingBounceAt !== null) {
      if (now - this.pendingBounceAt > MATCH_WINDOW_MS) {
        this.pendingBounceAt = null;
      } else if (wristActive) {
        if (now - this.lastRepTime >= REP_COOLDOWN_MS) {
          this.currentCount++;
          this.lastRepTime = now;
          repTriggered = true;
          this.pendingBounceAt = null;
        }
        // If the refractory blocks it, keep the pending bounce so it can
        // still count within the match window once the refractory clears.
      }
    }

    let type: 'good' | 'neutral';
    let text: string;
    if (repTriggered) {
      type = 'good';
      text = `Jump ${this.currentCount}!`;
    } else if (ankleBounce > BOUNCE_THRESHOLD && wristActive) {
      type = 'good';
      text = 'Nice rhythm!';
    } else if (ankleBounce > 0.03) {
      type = 'neutral';
      text = 'Rotate your wrists';
    } else if (wristActive) {
      type = 'neutral';
      text = 'Add the bounce';
    } else {
      type = 'neutral';
      text = 'Find your rhythm';
    }

    const metrics = {
      ankleBounce,
      wristOscillation: wristAmplitude,
      wristAmplitude,
      bouncePeak: this.bouncePeak,
      standingAnkleY: this.standingAnkleY,
    };

    return this.createResult(pose, type, text, repTriggered, {
      additionalData: metrics,
      debug: { count: this.currentCount, ...metrics },
    });
  }

  /** Bounding-box diagonal of wrist-center travel in the recent window. */
  private computeWristAmplitude(torsoScale: number): number {
    if (torsoScale <= 0 || this.wristHistory.length < 2) return 0;
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    for (const s of this.wristHistory) {
      minX = Math.min(minX, s.x);
      maxX = Math.max(maxX, s.x);
      minY = Math.min(minY, s.y);
      maxY = Math.max(maxY, s.y);
    }
    const rangeX = maxX - minX;
    const rangeY = maxY - minY;
    if (!Number.isFinite(rangeX) || !Number.isFinite(rangeY)) return 0;
    return Math.sqrt(rangeX * rangeX + rangeY * rangeY) / torsoScale;
  }

  reset(): void {
    this.currentCount = 0;
    this.standingAnkleY = 0;
    this.baselineReady = false;
    this.calStartTime = null;
    this.calFrames = 0;
    this.calSum = 0;
    this.calCount = 0;
    this.armed = false;
    this.bouncePeak = 0;
    this.lastAnkleBounce = 0;
    this.lastWristAmplitude = 0;
    this.wristHistory = [];
    this.lastWristActiveAt = Number.NEGATIVE_INFINITY;
    this.pendingBounceAt = null;
    this.lastRepTime = Number.NEGATIVE_INFINITY;
    this.lastFeedback = { type: 'neutral', text: '' };
    this.feedbackCooldown = 0;
  }

  getDebugInfo(): Record<string, number> {
    return {
      count: this.currentCount,
      ankleBounce: this.lastAnkleBounce,
      wristOscillation: this.lastWristAmplitude,
      wristAmplitude: this.lastWristAmplitude,
      standingAnkleY: this.standingAnkleY,
      baselineReady: this.baselineReady ? 1 : 0,
    };
  }
}
