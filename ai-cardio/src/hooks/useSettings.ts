import { useCallback, useEffect, useRef, useState } from 'react';
import { DEFAULT_SETTINGS } from '../types';
import type { AppSettings } from '../types';
import { initializeSettings, getSettings, updateSettings } from '../storage';
import { getVoiceCoach } from '../audio';

export interface UseSettingsReturn {
  settings: AppSettings;
  update: (partial: Partial<AppSettings>) => Promise<void>;
  loading: boolean;
}

function mirrorToVoiceCoach(settings: AppSettings): void {
  try {
    getVoiceCoach(settings).updateSettings(settings);
  } catch {
    // Speech/audio unavailable (e.g. non-browser env) — settings still apply.
  }
}

/**
 * Loads AppSettings from storage on mount, persists partial updates,
 * and mirrors every change into the voice coach singleton.
 */
export function useSettings(): UseSettingsReturn {
  const [settings, setSettings] = useState<AppSettings>(DEFAULT_SETTINGS);
  const [loading, setLoading] = useState(true);
  const loadStartedRef = useRef(false);

  useEffect(() => {
    // Guard against StrictMode double-invoking the load.
    if (loadStartedRef.current) return;
    loadStartedRef.current = true;
    let cancelled = false;

    (async () => {
      try {
        await initializeSettings().catch(() => undefined);
        const stored = await getSettings();
        if (cancelled) return;
        const merged: AppSettings = { ...DEFAULT_SETTINGS, ...stored };
        setSettings(merged);
        mirrorToVoiceCoach(merged);
      } catch (err) {
        console.error('Failed to load settings, using defaults:', err);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
      // StrictMode remounts re-run this effect; allow the reload.
      loadStartedRef.current = false;
    };
  }, []);

  const update = useCallback(async (partial: Partial<AppSettings>): Promise<void> => {
    setSettings((prev) => {
      const next: AppSettings = { ...prev, ...partial };
      mirrorToVoiceCoach(next);
      return next;
    });
    try {
      await updateSettings(partial);
    } catch (err) {
      console.error('Failed to persist settings:', err);
    }
  }, []);

  return { settings, update, loading };
}
