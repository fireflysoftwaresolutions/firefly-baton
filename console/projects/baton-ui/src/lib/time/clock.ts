import {DestroyRef, Injectable, InjectionToken, Provider, inject, signal} from '@angular/core';

/** The reader's time zone: the browser's, unless the app provides the member's. */
export const READER_TIME_ZONE = new InjectionToken<string>('READER_TIME_ZONE', {
  factory: () => Intl.DateTimeFormat().resolvedOptions().timeZone,
});

/**
 * Now, as the server knows it. Relative times and lease ends are computed against this clock, corrected by the
 * offset between the server and the browser, so a laptop with a wrong clock still shows "in 10 min" correctly.
 * It ticks every 15 seconds; times that need seconds tick on their own.
 */
@Injectable({providedIn: 'root'})
export class Clock {
  private offset = 0;
  private readonly current = signal(new Date());
  readonly now = this.current.asReadonly();

  constructor() {
    const timer = setInterval(() => this.tick(), 15_000);
    inject(DestroyRef).onDestroy(() => clearInterval(timer));
  }

  /** Records the server's time from an answer that carries it (GET /v1/meta). */
  syncWithServer(serverTime: Date, receivedAt: Date = new Date()): void {
    this.offset = serverTime.getTime() - receivedAt.getTime();
    this.tick();
  }

  tick(): void {
    this.current.set(new Date(Date.now() + this.offset));
  }
}

/** A clock that stands still at one moment, for tests and captures. */
export class FixedClock {
  private readonly current = signal(new Date());
  readonly now = this.current.asReadonly();

  constructor(at: Date) {
    this.current.set(at);
  }

  set(at: Date): void {
    this.current.set(at);
  }

  syncWithServer(): void {
    // A fixed clock ignores the server: its time is the one the test chose.
  }

  tick(): void {
    // Nothing moves.
  }
}

export function provideFixedClock(at: Date, zone = 'Europe/Madrid'): Provider[] {
  return [
    {provide: Clock, useValue: new FixedClock(at)},
    {provide: READER_TIME_ZONE, useValue: zone},
  ];
}
