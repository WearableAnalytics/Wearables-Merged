import { Activity, AudioWaveform, CalendarDays, HeartPulse, Moon, SunMoon, Watch, type LucideIcon } from 'lucide-react';

// Names a plugin can use for `icon` in the plugin list (gitops/ADDING-A-PLUGIN.md).
const ICONS: Record<string, LucideIcon> = {
  activity: Activity,
  calendar: CalendarDays,
  'day-night': SunMoon,
  heart: HeartPulse,
  sleep: Moon,
  watch: Watch,
  wave: AudioWaveform,
};

export function AnalysisIcon({ name, className }: { name?: string; className?: string }) {
  const Icon = ICONS[name ?? ''] ?? Activity;
  return <Icon aria-hidden className={className} />;
}
