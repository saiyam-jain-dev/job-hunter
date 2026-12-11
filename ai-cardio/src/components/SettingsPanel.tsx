import { Camera, Eye, Volume2 } from 'lucide-react';
import type { AppSettings } from '../types';
import { getVoiceCoach } from '../audio';

export interface SettingsPanelProps {
  settings: AppSettings;
  onUpdate: (partial: Partial<AppSettings>) => void | Promise<void>;
}

const LANGUAGES: { value: string; label: string }[] = [
  { value: 'en-US', label: 'English (US)' },
  { value: 'en-GB', label: 'English (UK)' },
  { value: 'es-ES', label: 'Español' },
  { value: 'fr-FR', label: 'Français' },
  { value: 'de-DE', label: 'Deutsch' },
  { value: 'pt-BR', label: 'Português (BR)' },
  { value: 'hi-IN', label: 'हिन्दी' },
];

function Toggle({
  label,
  description,
  checked,
  onChange,
}: {
  label: string;
  description: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4">
      <div>
        <div className="text-sm font-medium text-white">{label}</div>
        <div className="text-xs text-white/45">{description}</div>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        className={`toggle-switch shrink-0 ${checked ? 'on' : 'off'}`}
        onClick={() => onChange(!checked)}
      >
        <span className="toggle-thumb" />
      </button>
    </div>
  );
}

function SliderRow({
  label,
  display,
  min,
  max,
  step,
  value,
  onChange,
}: {
  label: string;
  display: string;
  min: number;
  max: number;
  step: number;
  value: number;
  onChange: (next: number) => void;
}) {
  return (
    <label className="block">
      <span className="flex items-center justify-between text-sm">
        <span className="font-medium text-white/85">{label}</span>
        <span className="tabular-nums text-xs text-white/50">{display}</span>
      </span>
      <input
        type="range"
        className="mt-1.5 w-full accent-fitness-500"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-label={label}
        onChange={(event) => onChange(Number(event.target.value))}
      />
    </label>
  );
}

export function SettingsPanel({ settings, onUpdate }: SettingsPanelProps) {
  const update = (partial: Partial<AppSettings>) => {
    void Promise.resolve(onUpdate(partial)).catch((err: unknown) => {
      console.error('Failed to update settings:', err);
    });
  };

  const testVoice = () => {
    try {
      const voice = getVoiceCoach(settings);
      voice.speak('AI Cardio voice coach ready. Let’s get moving!', true);
      voice.playRepBeep();
    } catch {
      // Speech synthesis may be unavailable in this browser.
    }
  };

  return (
    <section aria-label="Settings" className="glass-card space-y-6 p-6">
      <h2 className="text-xl font-bold text-white">Settings</h2>

      <div className="space-y-4">
        <h3 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-widest text-white/50">
          <Volume2 size={15} aria-hidden="true" /> Voice &amp; sound
        </h3>
        <Toggle
          label="Voice coach"
          description="Spoken rep counts, milestones and form cues"
          checked={settings.voiceEnabled}
          onChange={(next) => update({ voiceEnabled: next })}
        />
        <Toggle
          label="Sound effects"
          description="Beeps for reps, countdown and goals"
          checked={settings.soundEnabled}
          onChange={(next) => update({ soundEnabled: next })}
        />
        <SliderRow
          label="Voice volume"
          display={`${Math.round(settings.voiceVolume * 100)}%`}
          min={0}
          max={1}
          step={0.05}
          value={settings.voiceVolume}
          onChange={(next) => update({ voiceVolume: next })}
        />
        <SliderRow
          label="Sound volume"
          display={`${Math.round(settings.soundVolume * 100)}%`}
          min={0}
          max={1}
          step={0.05}
          value={settings.soundVolume}
          onChange={(next) => update({ soundVolume: next })}
        />
        <SliderRow
          label="Voice speed"
          display={`${settings.voiceRate.toFixed(1)}×`}
          min={0.5}
          max={2}
          step={0.1}
          value={settings.voiceRate}
          onChange={(next) => update({ voiceRate: next })}
        />
        <SliderRow
          label="Voice pitch"
          display={`${settings.voicePitch.toFixed(1)}×`}
          min={0.5}
          max={2}
          step={0.1}
          value={settings.voicePitch}
          onChange={(next) => update({ voicePitch: next })}
        />

        <div>
          <label htmlFor="settings-language" className="text-sm font-medium text-white/85">
            Voice language
          </label>
          <select
            id="settings-language"
            className="input-field mt-1.5"
            value={settings.language}
            onChange={(event) => update({ language: event.target.value })}
          >
            {LANGUAGES.map((language) => (
              <option key={language.value} value={language.value}>
                {language.label}
              </option>
            ))}
          </select>
        </div>

        <button type="button" className="btn-secondary inline-flex items-center gap-2" onClick={testVoice}>
          <Volume2 size={16} aria-hidden="true" /> Test voice
        </button>
      </div>

      <div className="space-y-4 border-t border-dark-border pt-5">
        <h3 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-widest text-white/50">
          <Camera size={15} aria-hidden="true" /> Camera
        </h3>
        <Toggle
          label="Mirror video"
          description="Flip the preview like a mirror while you exercise"
          checked={settings.mirrorVideo}
          onChange={(next) => update({ mirrorVideo: next })}
        />
        <div>
          <label htmlFor="settings-camera" className="text-sm font-medium text-white/85">
            Preferred camera
          </label>
          <select
            id="settings-camera"
            className="input-field mt-1.5"
            value={settings.cameraFacing}
            onChange={(event) =>
              update({ cameraFacing: event.target.value === 'environment' ? 'environment' : 'user' })
            }
          >
            <option value="user">Front camera (selfie)</option>
            <option value="environment">Rear camera</option>
          </select>
          <p className="mt-1 text-xs text-white/45">Applies the next time the camera starts.</p>
        </div>
      </div>

      <div className="space-y-4 border-t border-dark-border pt-5">
        <h3 className="flex items-center gap-2 text-sm font-semibold uppercase tracking-widest text-white/50">
          <Eye size={15} aria-hidden="true" /> Overlay
        </h3>
        <Toggle
          label="Show skeleton"
          description="Draw pose landmarks over the camera preview"
          checked={settings.showSkeleton}
          onChange={(next) => update({ showSkeleton: next })}
        />
        <Toggle
          label="Show joint angles"
          description="Reserved for detailed form readouts"
          checked={settings.showJointAngles}
          onChange={(next) => update({ showJointAngles: next })}
        />
      </div>
    </section>
  );
}
