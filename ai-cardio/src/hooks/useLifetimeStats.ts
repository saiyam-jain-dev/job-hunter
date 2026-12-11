import { useCallback, useEffect, useRef, useState } from 'react';
import type { DailyStat, LifetimeStats, WorkoutSession } from '../types';
import { getAllDailyStats, getAllLifetimeStats, getRecentSessions } from '../storage';

export interface UseLifetimeStatsReturn {
  stats: LifetimeStats[];
  recent: WorkoutSession[];
  daily: DailyStat[];
  refresh: () => Promise<void>;
  loading: boolean;
}

/**
 * Loads lifetime stats, the 10 most recent sessions and the last
 * 30 days of daily stats. Call `refresh()` after saving a workout,
 * importing data, or resetting data.
 */
export function useLifetimeStats(): UseLifetimeStatsReturn {
  const [stats, setStats] = useState<LifetimeStats[]>([]);
  const [recent, setRecent] = useState<WorkoutSession[]>([]);
  const [daily, setDaily] = useState<DailyStat[]>([]);
  const [loading, setLoading] = useState(true);
  const mountedRef = useRef(true);
  const refreshPromiseRef = useRef<Promise<void> | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refresh = useCallback(async (): Promise<void> => {
    if (refreshPromiseRef.current) return refreshPromiseRef.current;

    const run = async (): Promise<void> => {
      if (mountedRef.current) setLoading(true);
      try {
        const [nextStats, nextRecent, nextDaily] = await Promise.all([
          getAllLifetimeStats(),
          getRecentSessions(10),
          getAllDailyStats(30),
        ]);
        if (!mountedRef.current) return;
        setStats(nextStats);
        setRecent(nextRecent);
        setDaily(nextDaily);
      } catch (err) {
        console.error('Failed to load stats:', err);
      } finally {
        if (mountedRef.current) setLoading(false);
      }
    };

    const promise = run();
    refreshPromiseRef.current = promise;
    try {
      await promise;
    } finally {
      if (refreshPromiseRef.current === promise) refreshPromiseRef.current = null;
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  return { stats, recent, daily, refresh, loading };
}
