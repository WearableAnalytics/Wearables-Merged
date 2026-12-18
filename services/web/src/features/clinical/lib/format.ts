// Dates, times and numbers in the language of the pages (English, day before month, as lib/date.ts). Nights are
// calendar days (ISO dates) and are formatted at noon UTC so the local time zone never moves them to another day.

const locale = () => 'en-GB';
const noon = (iso: string) => new Date(`${iso}T12:00:00Z`);

export function fmtDay(iso: string): string {
  return new Intl.DateTimeFormat(locale(), { weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC' })
    .format(noon(iso));
}

export function fmtShortDay(iso: string): string {
  return new Intl.DateTimeFormat(locale(), { day: 'numeric', month: 'short', timeZone: 'UTC' }).format(noon(iso));
}

export function fmtDateTime(iso: string | null, timeZone?: string): string {
  if (!iso) return '–';
  return new Intl.DateTimeFormat(locale(), {
    day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone,
  }).format(new Date(iso));
}

export function fmtClock(iso: string, timeZone?: string): string {
  return new Intl.DateTimeFormat(locale(), { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone })
    .format(new Date(iso));
}

export function fmtNumber(value: number | null | undefined): string {
  if (value === null || value === undefined) return '–';
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return Number(value.toFixed(digits)).toLocaleString(locale());
}

export function fmtSd(z: number): string {
  return `${z >= 0 ? '+' : '−'}${Math.abs(z).toFixed(1)} SD`;
}

export function addDays(iso: string, days: number): string {
  const d = noon(iso);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

export function daysBetween(start: string, end: string): number {
  return Math.round((noon(end).getTime() - noon(start).getTime()) / 86_400_000);
}

export function dayRange(start: string, end: string): string[] {
  const days: string[] = [];
  for (let d = start; d <= end; d = addDays(d, 1)) days.push(d);
  return days;
}
