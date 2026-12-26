// Times as the console writes them: absolute in the reader's time zone, then relative, with a full title.
// "10:52" today, "Dec 19, 16:40" before today, "Dec 19, 2025" beyond a year; "in 10 min", "40 min ago".

const LOCALE = 'en-US';
const cache = new Map<string, Intl.DateTimeFormat>();

function formatter(zone: string, options: Intl.DateTimeFormatOptions): Intl.DateTimeFormat {
  const key = `${zone}|${JSON.stringify(options)}`;
  let found = cache.get(key);
  if (!found) {
    found = new Intl.DateTimeFormat(LOCALE, {...options, timeZone: zone});
    cache.set(key, found);
  }
  return found;
}

function parts(date: Date, zone: string, options: Intl.DateTimeFormatOptions): Record<string, string> {
  const result: Record<string, string> = {};
  for (const part of formatter(zone, options).formatToParts(date)) result[part.type] = part.value;
  return result;
}

const CLOCK: Intl.DateTimeFormatOptions = {hour: '2-digit', minute: '2-digit', hourCycle: 'h23'};
const DAY: Intl.DateTimeFormatOptions = {year: 'numeric', month: 'short', day: 'numeric'};

function dayKey(date: Date, zone: string): string {
  const p = parts(date, zone, {year: 'numeric', month: '2-digit', day: '2-digit'});
  return `${p['year']}-${p['month']}-${p['day']}`;
}

/** The time as the reader sees it at a glance, relative to `now` only to choose how much of the date to show. */
export function absoluteTime(date: Date, now: Date, zone: string): string {
  const clock = parts(date, zone, CLOCK);
  const time = `${clock['hour']}:${clock['minute']}`;
  if (dayKey(date, zone) === dayKey(now, zone)) return time;
  const day = parts(date, zone, DAY);
  if (Math.abs(now.getTime() - date.getTime()) > 365 * 24 * 3600 * 1000) {
    return `${day['month']} ${day['day']}, ${day['year']}`;
  }
  return `${day['month']} ${day['day']}, ${time}`;
}

/** A time inside a sentence: "today at 09:05", "yesterday at 16:40", "on Dec 16 at 09:12", "on Nov 19, 2025". */
export function timePhrase(date: Date, now: Date, zone: string): string {
  const clock = parts(date, zone, CLOCK);
  const time = `${clock['hour']}:${clock['minute']}`;
  const day = dayKey(date, zone);
  if (day === dayKey(now, zone)) return `today at ${time}`;
  if (day === dayKey(new Date(now.getTime() - 24 * 3600 * 1000), zone)) return `yesterday at ${time}`;
  const written = parts(date, zone, DAY);
  if (Math.abs(now.getTime() - date.getTime()) > 365 * 24 * 3600 * 1000) return `on ${written['month']} ${written['day']}, ${written['year']}`;
  return `on ${written['month']} ${written['day']} at ${time}`;
}

/** The day of a fact on a row: "today at 09:40", "yesterday", "Dec 19", "Dec 19, 2025" beyond a year ("Closed Dec 19"). */
export function dayWords(date: Date, now: Date, zone: string): string {
  const day = dayKey(date, zone);
  if (day === dayKey(now, zone)) {
    const clock = parts(date, zone, CLOCK);
    return `today at ${clock['hour']}:${clock['minute']}`;
  }
  if (day === dayKey(new Date(now.getTime() - 24 * 3600 * 1000), zone)) return 'yesterday';
  const written = parts(date, zone, DAY);
  if (Math.abs(now.getTime() - date.getTime()) > 365 * 24 * 3600 * 1000) return `${written['month']} ${written['day']}, ${written['year']}`;
  return `${written['month']} ${written['day']}`;
}

/** "Dec 21", with the year when it is not this year: a date with no time of day. */
export function calendarDay(date: Date, now: Date, zone: string): string {
  const written = parts(date, zone, DAY);
  return written['year'] === parts(now, zone, DAY)['year'] ? `${written['month']} ${written['day']}` : `${written['month']} ${written['day']}, ${written['year']}`;
}

/** The time with seconds, for "Showing what baton knew at 10:41:52". */
export function clockWithSeconds(date: Date, zone: string): string {
  const p = parts(date, zone, {...CLOCK, second: '2-digit'});
  return `${p['hour']}:${p['minute']}:${p['second']}`;
}

/** How far away the time is: "in 10 min", "40 min ago", "in 15 h", "in 2 days", "now". */
export function relativeTime(date: Date, now: Date): string {
  const seconds = Math.round((date.getTime() - now.getTime()) / 1000);
  if (seconds === 0) return 'now';
  const span = shortSpan(Math.abs(seconds));
  return seconds > 0 ? `in ${span}` : `${span} ago`;
}

/** A span in the short form the relative times use: "4 s", "10 min", "15 h", "2 days". */
export function shortSpan(totalSeconds: number): string {
  if (totalSeconds < 60) return `${totalSeconds} s`;
  const minutes = Math.floor(totalSeconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h`;
  const days = Math.floor(hours / 24);
  return `${days} ${days === 1 ? 'day' : 'days'}`;
}

/** The full title of a time: "Monday, December 21, 2026, 10:52 GMT+1". */
export function fullTime(date: Date, zone: string): string {
  const p = parts(date, zone, {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    timeZoneName: 'short',
    ...CLOCK,
  });
  return `${p['weekday']}, ${p['month']} ${p['day']}, ${p['year']}, ${p['hour']}:${p['minute']} ${p['timeZoneName']}`;
}

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;

/** A duration in words, for sentences and accessible names: "10 minutes", "4 hours 20 minutes". */
export function durationWords(totalSeconds: number): string {
  const seconds = Math.max(0, Math.round(totalSeconds));
  if (seconds < 60) return plural(seconds, 'second');
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return plural(minutes, 'minute');
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  if (hours < 48) return rest ? `${plural(hours, 'hour')} ${plural(rest, 'minute')}` : plural(hours, 'hour');
  return plural(Math.floor(hours / 24), 'day');
}
