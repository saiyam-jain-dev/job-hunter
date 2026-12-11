// Exercise detector factory

import type { ExerciseConfig, ExerciseDetector, ExerciseType } from '../types';
import { EXERCISE_CONFIGS } from '../types';
import { JumpingJacksDetector } from './jumpingJacks';
import { PlankDetector } from './plank';
import { SpotRunningDetector } from './spotRunning';
import { SpotJumpingDetector } from './spotJumping';
import { JumpRopeDetector } from './jumpRope';

export function createDetector(type: ExerciseType): ExerciseDetector {
  switch (type) {
    case 'jumping-jacks':
      return new JumpingJacksDetector();
    case 'plank':
      return new PlankDetector();
    case 'spot-running':
      return new SpotRunningDetector();
    case 'spot-jumping':
      return new SpotJumpingDetector();
    case 'jump-rope':
      return new JumpRopeDetector();
    default:
      throw new Error(`Unknown exercise type: ${type}`);
  }
}

export function getExerciseConfig(type: ExerciseType): ExerciseConfig {
  return EXERCISE_CONFIGS[type];
}

export function getAllExerciseConfigs(): ExerciseConfig[] {
  return Object.values(EXERCISE_CONFIGS);
}

export type { ExerciseDetector } from '../types';
export * from './baseDetector';
export * from './jumpingJacks';
export * from './plank';
export * from './spotRunning';
export * from './spotJumping';
export * from './jumpRope';
