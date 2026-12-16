import type { Languages, Segment, Source } from './api';

export const SOURCE_LABELS: Record<Source, string> = {
  file: 'File',
  microphone: 'Microphone',
  system: 'System audio',
  combined: 'Microphone + system',
};

export function formatDuration(ms: number | null): string {
  if (ms === null) return '–';
  const total = Math.floor(ms / 1000);
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = String(total % 60).padStart(2, '0');
  return hours ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`;
}

export function formatTotal(ms: number): string {
  const minutes = Math.floor(ms / 60_000);
  if (ms > 0 && minutes === 0) return '< 1 min';
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

export function formatBytes(bytes: number): string {
  const units = ['bytes', 'KB', 'MB', 'GB', 'TB'];
  const unit = bytes < 1 ? 0 : Math.min(Math.floor(Math.log2(bytes) / 10), units.length - 1);
  return `${(bytes / 1024 ** unit).toFixed(unit > 1 ? 1 : 0)} ${units[unit]}`;
}

export function formatDate(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { day: 'numeric', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit' });
}

export function formatStatus(status: string): string {
  const text = status.replace(/_/g, ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const COMMON_LANGUAGES = ['en', 'hi', 'mr', 'bn', 'gu', 'kn', 'ta', 'te', 'fr', 'de', 'es'];
/** A provider that publishes no fixed list gets the languages Trivim offers everywhere. */
export const languageChoices = (languages: Languages) => (languages === 'provider-defined' ? COMMON_LANGUAGES : languages);
export const speakerOf = (segment: Pick<Segment, 'speaker' | 'source'>) => segment.speaker ?? (segment.source ? SOURCE_LABELS[segment.source] : null);

const languageNames = new Intl.DisplayNames(undefined, { type: 'language' });
export function languageName(code: string): string {
  try {
    return languageNames.of(code) ?? code;
  } catch {
    return code;
  }
}

export const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;
export const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));
