// Dexie database setup for IndexedDB

import Dexie, { type EntityTable, type Table } from 'dexie';
import {
  DEFAULT_SETTINGS,
  type AppSettings,
  type DailyStat,
  type ExerciseType,
  type LifetimeStats,
  type WorkoutSession,
} from '../types';

/**
 * AppSettings has no id field in the public contract, but IndexedDB/Dexie
 * needs a primary key for the singleton settings row. Keep that key in an
 * internal stored shape and strip it on every read.
 */
type StoredSettings = AppSettings & { id: string };

const SETTINGS_ID = 'main';

/**
 * Format a date in local time as YYYY-MM-DD.
 *
 * Deliberately NOT `date.toISOString().split('T')[0]`: that is UTC, so the
 * first/last hours of a local day can be attributed to the wrong day.
 */
function toDateKey(input: Date | number): string {
  const date = input instanceof Date ? input : new Date(input);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function parseDateKey(key: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(key);
  if (!match) return null;

  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const date = new Date(year, month - 1, day);

  // Reject overflow dates such as 2026-02-31 (which Date rolls over).
  if (date.getFullYear() !== year || date.getMonth() !== month - 1 || date.getDate() !== day) {
    return null;
  }
  return date;
}

function shiftDateKey(key: string, deltaDays: number): string | null {
  const date = parseDateKey(key);
  if (!date) return null;
  date.setDate(date.getDate() + deltaDays);
  return toDateKey(date);
}

function dateKeyDaysAgo(days: number): string {
  if (!Number.isFinite(days)) return '';
  const date = new Date();
  date.setDate(date.getDate() - Math.max(0, Math.trunc(days)));
  return toDateKey(date);
}

function sanitizeSettings(input?: Partial<AppSettings> | null): AppSettings {
  const result: AppSettings = { ...DEFAULT_SETTINGS };
  if (!input || typeof input !== 'object') return result;

  // Copy only known AppSettings keys (this also strips any stray `id`),
  // and ignore undefined values so they cannot erase a good default.
  for (const key of Object.keys(DEFAULT_SETTINGS) as Array<keyof AppSettings>) {
    const value = input[key];
    if (value !== undefined) {
      (result as unknown as Record<string, unknown>)[key] = value;
    }
  }
  return result;
}

function toStoredSettings(settings?: Partial<AppSettings> | null): StoredSettings {
  return { ...sanitizeSettings(settings), id: SETTINGS_ID };
}

function toAppSettings(stored: StoredSettings): AppSettings {
  return sanitizeSettings(stored);
}

function sortDailyStats(stats: DailyStat[]): DailyStat[] {
  return stats.sort((a, b) => {
    if (a.date !== b.date) return a.date < b.date ? -1 : 1;
    if (a.exerciseId !== b.exerciseId) return a.exerciseId < b.exerciseId ? -1 : 1;
    return 0;
  });
}

export class AICardioDB extends Dexie {
  sessions!: EntityTable<WorkoutSession, 'id'>;
  lifetimeStats!: EntityTable<LifetimeStats, 'exerciseId'>;
  // Dexie's EntityTable<DailyStat, [string, ExerciseType]> does not compile:
  // its key parameter is constrained to `keyof DailyStat`. The underlying
  // Dexie `Table` type takes the compound key type directly, so get/put with
  // a [date, exerciseId] tuple key type-check and keep the original schema.
  dailyStats!: Table<DailyStat, [string, ExerciseType]>;
  settings!: EntityTable<StoredSettings, 'id'>;

  constructor() {
    super('AICardioDB');

    this.version(1).stores({
      sessions: 'id, exerciseId, startTime, endTime',
      lifetimeStats: 'exerciseId',
      dailyStats: '[date+exerciseId], date, exerciseId',
      settings: 'id',
    });

    this.version(2).stores({
      sessions: 'id, exerciseId, startTime, endTime',
      lifetimeStats: 'exerciseId',
      dailyStats: '[date+exerciseId], date, exerciseId',
      settings: 'id',
    });
  }
}

export const db = new AICardioDB();

// Initialize default settings
export async function initializeSettings(): Promise<void> {
  const existing = await db.settings.get(SETTINGS_ID);
  if (!existing) {
    await db.settings.put(toStoredSettings(DEFAULT_SETTINGS));
  }
}

// Session operations
export async function saveSession(session: WorkoutSession): Promise<void> {
  await db.sessions.put(session);
}

export async function getRecentSessions(limit: number = 50): Promise<WorkoutSession[]> {
  return db.sessions.orderBy('startTime').reverse().limit(Math.max(0, limit)).toArray();
}

export async function getSessionsByExercise(exerciseId: ExerciseType, limit: number = 100): Promise<WorkoutSession[]> {
  // Sort by startTime in JS: the exerciseId index alone orders by primary
  // key within an exercise, not chronologically.
  const sessions = await db.sessions.where('exerciseId').equals(exerciseId).toArray();
  sessions.sort((a, b) => b.startTime - a.startTime);
  return sessions.slice(0, Math.max(0, limit));
}

export async function getAllSessions(): Promise<WorkoutSession[]> {
  return db.sessions.orderBy('startTime').reverse().toArray();
}

export async function deleteSession(id: string): Promise<void> {
  await db.sessions.delete(id);
}

export async function clearAllSessions(): Promise<void> {
  await db.sessions.clear();
}

// Lifetime stats operations
export async function updateLifetimeStats(session: WorkoutSession): Promise<void> {
  const key = session.exerciseId;
  const existing = await db.lifetimeStats.get(key);

  // Streaks are anchored to today (local), compared against the last
  // counted day: yesterday extends the streak, today leaves it unchanged,
  // and anything older restarts it at 1. (Daily stats, by contrast, are
  // attributed to the session's start date.)
  const today = toDateKey(new Date());

  let dailyStreak: number;
  let lastSessionDate: string;

  if (!existing || !existing.lastSessionDate || !parseDateKey(existing.lastSessionDate)) {
    // First ever session for this exercise.
    dailyStreak = 1;
    lastSessionDate = today;
  } else if (today === existing.lastSessionDate) {
    // Another session on a day already counted: streak unchanged.
    dailyStreak = existing.dailyStreak;
    lastSessionDate = existing.lastSessionDate;
  } else if (shiftDateKey(existing.lastSessionDate, 1) === today) {
    // Yesterday -> today: streak extends by one.
    dailyStreak = existing.dailyStreak + 1;
    lastSessionDate = today;
  } else if (today > existing.lastSessionDate) {
    // Gap of more than one day: streak restarts.
    dailyStreak = 1;
    lastSessionDate = today;
  } else {
    // Last counted day is in the future (clock change / seeded data): do
    // not move lastSessionDate backwards or disturb the current streak.
    dailyStreak = existing.dailyStreak;
    lastSessionDate = existing.lastSessionDate;
  }

  const stats: LifetimeStats = {
    exerciseId: key,
    totalCount: (existing?.totalCount ?? 0) + session.count,
    totalTime: (existing?.totalTime ?? 0) + session.duration,
    sessions: (existing?.sessions ?? 0) + 1,
    bestSession: Math.max(existing?.bestSession ?? 0, session.count),
    lastSessionDate,
    dailyStreak,
    longestStreak: Math.max(existing?.longestStreak ?? 0, dailyStreak),
  };

  await db.lifetimeStats.put(stats);
}

export async function getLifetimeStats(exerciseId: ExerciseType): Promise<LifetimeStats | undefined> {
  return db.lifetimeStats.get(exerciseId);
}

export async function getAllLifetimeStats(): Promise<LifetimeStats[]> {
  return db.lifetimeStats.toArray();
}

// Daily stats operations
export async function updateDailyStats(session: WorkoutSession): Promise<void> {
  const date = toDateKey(session.startTime);
  const key: [string, ExerciseType] = [date, session.exerciseId];

  const existing = await db.dailyStats.get(key);

  const stat: DailyStat = {
    date,
    exerciseId: session.exerciseId,
    count: (existing?.count ?? 0) + session.count,
    duration: (existing?.duration ?? 0) + session.duration,
  };

  await db.dailyStats.put(stat);
}

export async function getDailyStats(exerciseId: ExerciseType, days: number = 30): Promise<DailyStat[]> {
  const cutoffStr = dateKeyDaysAgo(days);

  // Fetch via the plain exerciseId index and filter/sort in JS. A compound
  // [date+exerciseId] between() range is fragile; this is straightforward
  // and always correct for the small rows involved.
  const rows = await db.dailyStats.where('exerciseId').equals(exerciseId).toArray();
  return sortDailyStats(rows.filter((row) => row.date >= cutoffStr));
}

export async function getAllDailyStats(days: number = 30): Promise<DailyStat[]> {
  const cutoffStr = dateKeyDaysAgo(days);
  const rows = await db.dailyStats.where('date').aboveOrEqual(cutoffStr).toArray();
  return sortDailyStats(rows);
}

// Settings operations
export async function getSettings(): Promise<AppSettings> {
  const settings = await db.settings.get(SETTINGS_ID);
  // StoredSettings -> AppSettings: the internal `id` is stripped here, and
  // any missing fields fall back to defaults.
  return settings ? toAppSettings(settings) : { ...DEFAULT_SETTINGS };
}

export async function updateSettings(partial: Partial<AppSettings>): Promise<void> {
  const current = await getSettings();
  await db.settings.put(toStoredSettings({ ...current, ...partial }));
}

export async function resetSettings(): Promise<void> {
  await db.settings.put(toStoredSettings(DEFAULT_SETTINGS));
}

// Data export/import
export interface ExportData {
  version: number;
  exportDate: string;
  sessions: WorkoutSession[];
  lifetimeStats: LifetimeStats[];
  dailyStats: DailyStat[];
  settings: AppSettings;
}

export async function exportData(): Promise<ExportData> {
  return {
    version: 2,
    exportDate: new Date().toISOString(),
    sessions: await getAllSessions(),
    lifetimeStats: await getAllLifetimeStats(),
    // Export every daily row (Infinity days -> no cutoff), not just a window.
    dailyStats: await getAllDailyStats(Number.POSITIVE_INFINITY),
    settings: await getSettings(),
  };
}

export async function importData(data: ExportData): Promise<void> {
  if (!data || typeof data !== 'object') {
    throw new TypeError('Invalid export data: expected an object');
  }
  if (typeof data.version !== 'number' || !Number.isFinite(data.version)) {
    throw new TypeError('Invalid export data: missing or invalid version field');
  }

  const sessions = Array.isArray(data.sessions) ? data.sessions : [];
  const lifetimeStats = Array.isArray(data.lifetimeStats) ? data.lifetimeStats : [];
  const dailyStats: DailyStat[] = (Array.isArray(data.dailyStats) ? data.dailyStats : [])
    .filter(
      (row): row is DailyStat =>
        !!row && typeof row.date === 'string' && typeof row.exerciseId === 'string',
    )
    .map((row) => ({
      date: row.date,
      exerciseId: row.exerciseId,
      count: typeof row.count === 'number' && Number.isFinite(row.count) ? row.count : 0,
      duration: typeof row.duration === 'number' && Number.isFinite(row.duration) ? row.duration : 0,
    }));
  // Strip any incoming settings id / fill defaults, re-wrap with the
  // internal primary key when storing.
  const importedSettings =
    data.settings && typeof data.settings === 'object' ? sanitizeSettings(data.settings) : undefined;

  await db.transaction('rw', db.sessions, db.lifetimeStats, db.dailyStats, db.settings, async () => {
    await db.sessions.clear();
    await db.lifetimeStats.clear();
    await db.dailyStats.clear();

    if (sessions.length) await db.sessions.bulkPut(sessions);
    if (lifetimeStats.length) await db.lifetimeStats.bulkPut(lifetimeStats);
    if (dailyStats.length) await db.dailyStats.bulkPut(dailyStats);
    if (importedSettings) await db.settings.put(toStoredSettings(importedSettings));
  });
}

export async function resetAllData(): Promise<void> {
  await db.transaction('rw', db.sessions, db.lifetimeStats, db.dailyStats, db.settings, async () => {
    await db.sessions.clear();
    await db.lifetimeStats.clear();
    await db.dailyStats.clear();
    await db.settings.put(toStoredSettings(DEFAULT_SETTINGS));
  });
}
