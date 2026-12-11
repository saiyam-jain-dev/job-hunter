// Voice Coach using Web Speech API + Web Audio API for beeps

import { DEFAULT_SETTINGS, type AppSettings } from '../types';

function normalizeSettings(settings?: AppSettings | null): AppSettings {
  const result: AppSettings = { ...DEFAULT_SETTINGS };
  if (!settings || typeof settings !== 'object') return result;
  for (const key of Object.keys(DEFAULT_SETTINGS) as Array<keyof AppSettings>) {
    const value = settings[key];
    if (value !== undefined) {
      (result as unknown as Record<string, unknown>)[key] = value;
    }
  }
  return result;
}

class VoiceCoach {
  private synthesis: SpeechSynthesis | null = null;
  private audioContext: AudioContext | null = null;
  private settings: AppSettings;
  private utteranceQueue: SpeechSynthesisUtterance[] = [];
  private currentUtterance: SpeechSynthesisUtterance | null = null;
  private isSpeaking = false;
  private lastSpokenTime = 0;
  private flushTimer: ReturnType<typeof setTimeout> | null = null;
  private voicesCache: SpeechSynthesisVoice[] = [];
  private readonly MIN_SPEAK_INTERVAL = 1200; // ms between non-priority voice messages

  private readonly handleVoicesChanged = (): void => {
    this.refreshVoices();
  };

  private readonly handleFirstInteraction = (): void => {
    const ctx = this.ensureAudioContext();
    if (ctx && ctx.state === 'suspended') {
      try {
        void ctx.resume();
      } catch {
        // AudioContext may still be blocked; a later beep retries resume.
      }
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('click', this.handleFirstInteraction);
      document.removeEventListener('keydown', this.handleFirstInteraction);
    }
  };

  constructor(settings: AppSettings) {
    this.settings = normalizeSettings(settings);
    this.init();
  }

  private init(): void {
    if (typeof window === 'undefined') return;

    // speechSynthesis is not present in every environment (SSR, older
    // browsers, some WebViews) — guard instead of assuming it exists.
    const synthesis: SpeechSynthesis | undefined = window.speechSynthesis;
    this.synthesis = synthesis ?? null;

    if (this.synthesis) {
      this.refreshVoices();
      // Voice lists are commonly empty on first load and only populated
      // asynchronously; keep the cache fresh when the browser tells us.
      try {
        this.synthesis.addEventListener?.('voiceschanged', this.handleVoicesChanged);
      } catch {
        // Keep the initially cached voices.
      }
    }

    // Prime/resume the AudioContext on first user interaction. playBeep()
    // also creates it lazily, so beeps work even without this.
    if (typeof document !== 'undefined') {
      document.addEventListener('click', this.handleFirstInteraction);
      document.addEventListener('keydown', this.handleFirstInteraction);
    }
  }

  private refreshVoices(): void {
    if (!this.synthesis || typeof this.synthesis.getVoices !== 'function') return;
    try {
      const voices = this.synthesis.getVoices();
      // Ignore transient empty lists once we have real voices (some
      // browsers report [] before loading), but accept [] when empty.
      if (Array.isArray(voices) && (voices.length > 0 || this.voicesCache.length === 0)) {
        this.voicesCache = voices;
      }
    } catch {
      // Keep the cached list.
    }
  }

  private pickVoice(): SpeechSynthesisVoice | undefined {
    this.refreshVoices();
    const lang = this.settings.language?.toLowerCase();
    if (!lang) return this.voicesCache[0];
    const primary = lang.split('-')[0];
    return (
      this.voicesCache.find((voice) => voice.lang?.toLowerCase() === lang) ??
      this.voicesCache.find((voice) => voice.lang?.toLowerCase().startsWith(primary ?? lang)) ??
      this.voicesCache[0]
    );
  }

  private ensureAudioContext(): AudioContext | null {
    if (this.audioContext) return this.audioContext;
    if (typeof window === 'undefined') return null;

    const AudioContextCtor =
      typeof window.AudioContext !== 'undefined'
        ? window.AudioContext
        : (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (typeof AudioContextCtor !== 'function') return null;

    try {
      this.audioContext = new AudioContextCtor();
    } catch {
      return null;
    }
    return this.audioContext;
  }

  private clearFlushTimer(): void {
    if (this.flushTimer !== null) {
      clearTimeout(this.flushTimer);
      this.flushTimer = null;
    }
  }

  private scheduleQueueFlush(): void {
    if (this.flushTimer !== null) return;
    const elapsed = this.lastSpokenTime === 0 ? this.MIN_SPEAK_INTERVAL : Date.now() - this.lastSpokenTime;
    const delay = Math.max(0, this.MIN_SPEAK_INTERVAL - elapsed);
    this.flushTimer = setTimeout(() => {
      this.flushTimer = null;
      this.processQueue();
    }, delay);
  }

  private handleUtteranceEnd(utterance: SpeechSynthesisUtterance): void {
    // Ignore end/error events from utterances that were superseded (e.g. by
    // a priority message cancelling speech) so they cannot clear the state
    // of the utterance now playing.
    if (this.currentUtterance !== utterance) return;
    this.currentUtterance = null;
    this.isSpeaking = false;
    this.processQueue();
  }

  private startSpeaking(utterance: SpeechSynthesisUtterance): void {
    const synthesis = this.synthesis;
    if (!synthesis) return;
    this.currentUtterance = utterance;
    this.isSpeaking = true;
    this.lastSpokenTime = Date.now();
    try {
      synthesis.speak(utterance);
    } catch {
      this.currentUtterance = null;
      this.isSpeaking = false;
      this.processQueue();
    }
  }

  private processQueue(): void {
    if (this.utteranceQueue.length === 0 || this.isSpeaking || !this.synthesis) return;

    // Queued utterances are non-priority, so respect the rate limit and
    // come back when the interval has elapsed if needed.
    if (this.lastSpokenTime !== 0 && Date.now() - this.lastSpokenTime < this.MIN_SPEAK_INTERVAL) {
      this.scheduleQueueFlush();
      return;
    }

    const utterance = this.utteranceQueue.shift()!;
    this.startSpeaking(utterance);
  }

  private createUtterance(text: string): SpeechSynthesisUtterance | null {
    if (typeof SpeechSynthesisUtterance === 'undefined') return null;
    try {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = this.settings.language;
      utterance.volume = this.settings.voiceVolume;
      utterance.rate = this.settings.voiceRate;
      utterance.pitch = this.settings.voicePitch;
      const voice = this.pickVoice();
      if (voice) {
        utterance.voice = voice;
      }
      return utterance;
    } catch {
      return null;
    }
  }

  updateSettings(settings: AppSettings): void {
    this.settings = normalizeSettings(settings);
  }

  /**
   * Speak a message.
   *
   * Anti-overlap policy: there is never more than one utterance playing.
   * Priority speech cancels whatever is playing and speaks immediately.
   * Non-priority speech while something is playing (or within the minimum
   * interval since the last message) is kept as the single pending message —
   * a newer non-priority message replaces the pending one — and is spoken
   * once the current utterance ends and the interval has elapsed.
   */
  speak(text: string, priority: boolean = false): void {
    if (!this.settings.voiceEnabled || !this.synthesis || typeof this.synthesis.speak !== 'function') {
      return;
    }
    if (!text) return;

    const utterance = this.createUtterance(text);
    if (!utterance) return;
    utterance.onend = () => this.handleUtteranceEnd(utterance);
    utterance.onerror = () => this.handleUtteranceEnd(utterance);

    if (priority) {
      this.clearFlushTimer();
      this.utteranceQueue = [];
      this.currentUtterance = null;
      this.isSpeaking = false;
      if (typeof this.synthesis.cancel === 'function') {
        try {
          this.synthesis.cancel();
        } catch {
          // Proceed to speak the priority message regardless.
        }
      }
      this.startSpeaking(utterance);
      return;
    }

    const rateLimited =
      this.lastSpokenTime !== 0 && Date.now() - this.lastSpokenTime < this.MIN_SPEAK_INTERVAL;
    if (this.isSpeaking || rateLimited) {
      // Queue latest only, replacing any previously pending message.
      this.utteranceQueue = [utterance];
      this.scheduleQueueFlush();
      return;
    }

    this.utteranceQueue = [utterance];
    this.processQueue();
  }

  // Play a beep sound using Web Audio API
  playBeep(frequency: number = 800, duration: number = 100, type: 'sine' | 'square' | 'triangle' = 'sine'): void {
    if (!this.settings.soundEnabled) return;

    const ctx = this.ensureAudioContext();
    if (!ctx) return;

    if (ctx.state === 'suspended') {
      try {
        void ctx.resume();
      } catch {
        // Best effort; the oscillator below may still be scheduled.
      }
    }

    const oscillator = ctx.createOscillator();
    const gainNode = ctx.createGain();

    oscillator.type = type;
    oscillator.frequency.value = frequency;
    oscillator.connect(gainNode);
    gainNode.connect(ctx.destination);

    gainNode.gain.setValueAtTime(0, ctx.currentTime);
    gainNode.gain.linearRampToValueAtTime(this.settings.soundVolume * 0.3, ctx.currentTime + 0.01);
    gainNode.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + duration / 1000);

    oscillator.start(ctx.currentTime);
    oscillator.stop(ctx.currentTime + duration / 1000);
  }

  // Predefined beep patterns
  playRepBeep(): void {
    this.playBeep(800, 80, 'sine');
  }

  playMilestoneBeep(): void {
    // Double beep for milestones
    this.playBeep(1000, 100, 'sine');
    setTimeout(() => this.playBeep(1200, 100, 'sine'), 120);
  }

  playGoalBeep(): void {
    // Triumphant chord
    this.playBeep(523, 150, 'sine'); // C5
    setTimeout(() => this.playBeep(659, 150, 'sine'), 100); // E5
    setTimeout(() => this.playBeep(784, 200, 'sine'), 200); // G5
  }

  playWarningBeep(): void {
    this.playBeep(400, 200, 'square');
  }

  playStartBeep(): void {
    this.playBeep(600, 150, 'triangle');
    setTimeout(() => this.playBeep(800, 150, 'triangle'), 200);
  }

  playPauseBeep(): void {
    this.playBeep(400, 150, 'triangle');
  }

  playCountdownBeep(n: number): void {
    if (n > 0) {
      this.playBeep(800, 100, 'sine');
    } else {
      this.playBeep(1200, 300, 'sine'); // Go!
    }
  }

  // Stop all speech and drop any pending message
  stop(): void {
    this.clearFlushTimer();
    this.utteranceQueue = [];
    this.currentUtterance = null;
    this.isSpeaking = false;
    if (this.synthesis && typeof this.synthesis.cancel === 'function') {
      try {
        this.synthesis.cancel();
      } catch {
        // Nothing else to stop.
      }
    }
  }

  // Release listeners tied to this instance (used when disposing the singleton)
  dispose(): void {
    this.stop();
    if (this.synthesis && typeof this.synthesis.removeEventListener === 'function') {
      try {
        this.synthesis.removeEventListener('voiceschanged', this.handleVoicesChanged);
      } catch {
        // Listener cleanup is best effort.
      }
    }
    if (typeof document !== 'undefined') {
      document.removeEventListener('click', this.handleFirstInteraction);
      document.removeEventListener('keydown', this.handleFirstInteraction);
    }
    this.voicesCache = [];
  }

  // Check if voices are available (kept fresh via `voiceschanged`)
  getVoices(): SpeechSynthesisVoice[] {
    this.refreshVoices();
    return this.voicesCache;
  }

  // Test voice
  testVoice(): void {
    this.speak('AI Cardio voice coach ready!', true);
  }
}

// Singleton instance
let voiceCoachInstance: VoiceCoach | null = null;

export function getVoiceCoach(settings: AppSettings): VoiceCoach {
  if (!voiceCoachInstance) {
    voiceCoachInstance = new VoiceCoach(settings);
  } else {
    voiceCoachInstance.updateSettings(settings);
  }
  return voiceCoachInstance;
}

export function disposeVoiceCoach(): void {
  if (voiceCoachInstance) {
    voiceCoachInstance.dispose();
    voiceCoachInstance = null;
  }
}
