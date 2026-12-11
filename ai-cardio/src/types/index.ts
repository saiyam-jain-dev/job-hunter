// Core types for AI Cardio

export type ExerciseType = 'jumping-jacks' | 'plank' | 'spot-running' | 'spot-jumping' | 'jump-rope';

export interface ExerciseConfig {
  id: ExerciseType;
  name: string;
  description: string;
  icon: string;
  unit: 'reps' | 'seconds';
  defaultGoal: number;
  color: string;
  gradient: string;
}

export const EXERCISE_CONFIGS: Record<ExerciseType, ExerciseConfig> = {
  'jumping-jacks': {
    id: 'jumping-jacks',
    name: 'Jumping Jacks',
    description: 'Full-body cardio with arm and leg coordination',
    icon: 'heart-pulse',
    unit: 'reps',
    defaultGoal: 50,
    color: '#dc7032',
    gradient: 'from-orange-500 to-red-500',
  },
  'plank': {
    id: 'plank',
    name: 'Plank Hold',
    description: 'Core stability - maintain perfect alignment',
    icon: 'timer',
    unit: 'seconds',
    defaultGoal: 60,
    color: '#0891b2',
    gradient: 'from-cyan-500 to-blue-500',
  },
  'spot-running': {
    id: 'spot-running',
    name: 'Spot Running',
    description: 'High knees running in place',
    icon: 'footprints',
    unit: 'reps',
    defaultGoal: 100,
    color: '#65a30d',
    gradient: 'from-lime-500 to-green-500',
  },
  'spot-jumping': {
    id: 'spot-jumping',
    name: 'Spot Jumping',
    description: 'Vertical jumps for explosive power',
    icon: 'arrow-up',
    unit: 'reps',
    defaultGoal: 30,
    color: '#d97706',
    gradient: 'from-amber-500 to-orange-500',
  },
  'jump-rope': {
    id: 'jump-rope',
    name: 'Jump Rope',
    description: 'Rhythmic jumping with wrist rotation',
    icon: 'repeat',
    unit: 'reps',
    defaultGoal: 100,
    color: '#c026d3',
    gradient: 'from-fuchsia-500 to-purple-500',
  },
};

export interface Landmark {
  x: number;
  y: number;
  z: number;
  visibility: number;
}

export interface PoseResult {
  landmarks: Landmark[];
  worldLandmarks?: Landmark[];
  timestamp: number;
}

export interface NormalizedPose {
  landmarks: Landmark[];
  shoulderWidth: number;
  torsoLength: number;
  hipCenter: { x: number; y: number };
  shoulderCenter: { x: number; y: number };
  timestamp: number;
}

export interface ExerciseState {
  count: number;
  isActive: boolean;
  feedback: FeedbackMessage;
  progress: number; // 0-1
  additionalData?: Record<string, number>;
}

export type FeedbackType = 'good' | 'warn' | 'bad' | 'neutral';

export interface FeedbackMessage {
  type: FeedbackType;
  text: string;
  speak?: boolean;
}

export interface WorkoutSession {
  id: string;
  exerciseId: ExerciseType;
  startTime: number;
  endTime: number;
  duration: number; // seconds
  count: number; // reps or valid seconds
  goal?: number;
  goalReached: boolean;
  calibrationData?: CalibrationData;
}

export interface CalibrationData {
  shoulderWidth: number;
  torsoLength: number;
  standingHipY: number;
  timestamp: number;
}

export interface LifetimeStats {
  exerciseId: ExerciseType;
  totalCount: number;
  totalTime: number; // seconds
  sessions: number;
  bestSession: number;
  lastSessionDate: string; // ISO date
  dailyStreak: number;
  longestStreak: number;
}

export interface DailyStat {
  date: string; // YYYY-MM-DD
  exerciseId: ExerciseType;
  count: number;
  duration: number;
}

export interface AppSettings {
  voiceEnabled: boolean;
  soundEnabled: boolean;
  voiceVolume: number; // 0-1
  soundVolume: number; // 0-1
  voiceRate: number; // 0.5-2
  voicePitch: number; // 0.5-2
  language: string;
  theme: 'dark' | 'light' | 'system';
  cameraFacing: 'user' | 'environment';
  showSkeleton: boolean;
  showJointAngles: boolean;
  mirrorVideo: boolean;
}

export const DEFAULT_SETTINGS: AppSettings = {
  voiceEnabled: true,
  soundEnabled: true,
  voiceVolume: 0.8,
  soundVolume: 0.5,
  voiceRate: 1.0,
  voicePitch: 1.0,
  language: 'en-US',
  theme: 'dark',
  cameraFacing: 'user',
  showSkeleton: true,
  showJointAngles: false,
  mirrorVideo: true,
};

export interface DetectorResult {
  count: number;
  state: ExerciseState;
  debug?: Record<string, number>;
}

export interface ExerciseDetector {
  initialize(config: ExerciseConfig, calibration: CalibrationData): void;
  update(pose: NormalizedPose): DetectorResult;
  reset(): void;
  getDebugInfo(): Record<string, number>;
}