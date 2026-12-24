import {absoluteTime, calendarDay, dayWords, durationWords, fullTime, relativeTime, timePhrase} from './format';

const zone = 'Europe/Madrid';
const now = new Date('2026-12-21T10:42:00+01:00');

describe('absoluteTime', () => {
  it('shows only the clock time for today, in the reader zone', () => {
    expect(absoluteTime(new Date('2026-12-21T09:52:00Z'), now, zone)).toBe('10:52');
  });

  it('adds the month and day before today, and the year beyond a year', () => {
    expect(absoluteTime(new Date('2026-12-19T16:40:00+01:00'), now, zone)).toBe('Dec 19, 16:40');
    expect(absoluteTime(new Date('2025-12-19T16:40:00+01:00'), now, zone)).toBe('Dec 19, 2025');
  });

  it('treats tomorrow early hours as another day', () => {
    expect(absoluteTime(new Date('2026-12-22T02:00:00+01:00'), now, zone)).toBe('Dec 22, 02:00');
  });
});

describe('calendarDay', () => {
  it('writes the day it names, with the year when it is not this year, in the reader’s zone', () => {
    const now = new Date('2026-12-21T10:42:00+01:00');
    expect(calendarDay(new Date('2026-12-21T09:12:00Z'), now, 'Europe/Madrid')).toBe('Dec 21');
    expect(calendarDay(new Date('2026-01-03T09:12:00Z'), now, 'Europe/Madrid')).toBe('Jan 3');
    expect(calendarDay(new Date('2025-12-30T09:12:00Z'), now, 'Europe/Madrid')).toBe('Dec 30, 2025');
    // Midnight in the reader's zone decides the day: 23:30 UTC on Dec 31 is Jan 1 in Madrid.
    expect(calendarDay(new Date('2025-12-31T23:30:00Z'), now, 'Europe/Madrid')).toBe('Jan 1');
  });
});

describe('dayWords', () => {
  it('says the day of a fact: the clock time today, yesterday, the month and day before, and the year beyond a year', () => {
    expect(dayWords(new Date('2026-12-21T09:40:00+01:00'), now, zone)).toBe('today at 09:40');
    expect(dayWords(new Date('2026-12-20T16:40:00+01:00'), now, zone)).toBe('yesterday');
    expect(dayWords(new Date('2026-12-19T16:40:00+01:00'), now, zone)).toBe('Dec 19');
    expect(dayWords(new Date('2025-12-19T16:40:00+01:00'), now, zone)).toBe('Dec 19, 2025');
  });

  it('reads the day in the reader zone, not the server’s', () => {
    expect(dayWords(new Date('2026-12-20T23:30:00Z'), now, zone)).toBe('today at 00:30');
  });
});

describe('relativeTime', () => {
  it('says how far ahead or behind in seconds, minutes, hours and days', () => {
    expect(relativeTime(new Date('2026-12-21T10:41:56+01:00'), now)).toBe('4 s ago');
    expect(relativeTime(new Date('2026-12-21T10:52:00+01:00'), now)).toBe('in 10 min');
    expect(relativeTime(new Date('2026-12-21T10:02:00+01:00'), now)).toBe('40 min ago');
    expect(relativeTime(new Date('2026-12-22T02:00:00+01:00'), now)).toBe('in 15 h');
    expect(relativeTime(new Date('2026-12-23T12:00:00+01:00'), now)).toBe('in 2 days');
    expect(relativeTime(new Date('2026-12-20T10:00:00+01:00'), now)).toBe('1 day ago');
  });

  it('reads now for the same second', () => {
    expect(relativeTime(now, now)).toBe('now');
  });
});

describe('fullTime', () => {
  it('names the weekday, date, time and zone for the title', () => {
    expect(fullTime(new Date('2026-12-21T09:52:00Z'), zone)).toBe('Monday, December 21, 2026, 10:52 GMT+1');
  });
});

describe('durationWords', () => {
  it('writes minutes and hours in words for screen readers and sentences', () => {
    expect(durationWords(600)).toBe('10 minutes');
    expect(durationWords(60)).toBe('1 minute');
    expect(durationWords(30)).toBe('30 seconds');
    expect(durationWords(4 * 3600 + 20 * 60)).toBe('4 hours 20 minutes');
  });
});

describe('timePhrase', () => {
  it('writes a time for a sentence: today, yesterday, a day, or a day in another year', () => {
    expect(timePhrase(new Date('2026-12-21T09:05:00+01:00'), now, zone)).toBe('today at 09:05');
    expect(timePhrase(new Date('2026-12-20T16:40:00+01:00'), now, zone)).toBe('yesterday at 16:40');
    expect(timePhrase(new Date('2026-12-16T09:12:00+01:00'), now, zone)).toBe('on Dec 16 at 09:12');
    expect(timePhrase(new Date('2025-11-19T09:12:00+01:00'), now, zone)).toBe('on Nov 19, 2025');
  });
});
