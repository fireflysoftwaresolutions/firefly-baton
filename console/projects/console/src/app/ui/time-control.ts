import {Component, computed, inject, signal} from '@angular/core';
import {Clock, Icon, READER_TIME_ZONE, absoluteTime} from 'baton-ui/core';
import {ConsoleSession} from '../core/session';
import {TimeControl} from '../core/time-control';

export const TIME_CONTROL_ID = 'bt-time-control';

/** The parts of a date in a time zone, for the native date and time fields. */
function partsIn(date: Date, zone: string): {date: string; time: string} {
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat('en-CA', {timeZone: zone, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23'})
      .formatToParts(date)
      .map((part) => [part.type, part.value]),
  );
  return {date: `${parts['year']}-${parts['month']}-${parts['day']}`, time: `${parts['hour']}:${parts['minute']}`};
}

/** A wall-clock date and time in a time zone as an instant. */
export function instantIn(date: string, time: string, zone: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const clock = /^(\d{2}):(\d{2})$/.exec(time);
  if (!match || !clock) return null;
  const guess = Date.UTC(+match[1], +match[2] - 1, +match[3], +clock[1], +clock[2]);
  // The zone's offset at that moment: format the guess in the zone and compare.
  const shown = partsIn(new Date(guess), zone);
  const [y, m, d] = shown.date.split('-').map(Number);
  const [h, min] = shown.time.split(':').map(Number);
  const offset = Date.UTC(y, m - 1, d, h, min) - guess;
  return new Date(guess - offset);
}

/**
 * The time control's button (console.md, Time control): first in the page actions of the board, the claims map, a
 * work item, a run and the trace. It reads "Now", or the moment shown, and opens the panel.
 */
@Component({
  selector: 'bt-time-control-button',
  imports: [Icon],
  template: `
    <button type="button" class="btn tc" [attr.popovertarget]="panelId" [attr.aria-expanded]="time.pickerOpen()" [attr.aria-label]="spoken()">
      <bt-icon name="history" />
      <span class="tc-label">{{ time.moment() ?? 'Now' }}</span>
      <bt-icon name="chevron-down" />
    </button>
  `,
  // Its host lays out as its button alone; a stylesheet rule, never a style attribute a strict style policy refuses.
  styles: ':host { display: contents; }',
})
export class TimeControlButton {
  protected readonly time = inject(TimeControl);
  protected readonly panelId = TIME_CONTROL_ID;
  protected readonly spoken = computed(() => `Show a past moment, now showing ${this.time.moment() ?? 'the present'}`);
}

/**
 * The panel the time control opens, once in the shell: a date and a time in the reader's time zone, or a journal
 * position; quick picks; how far back baton keeps history; "Show this moment" and, in the past, "Back to now".
 */
@Component({
  selector: 'bt-time-control-panel',
  imports: [Icon],
  template: `
    <div class="pop tc-pop" popover role="dialog" [id]="panelId" aria-labelledby="tc-title" (toggle)="onToggle($event)">
      <header><div class="t"><h3 id="tc-title">Show a past moment</h3></div></header>
      <form class="form-sm" (submit)="$event.preventDefault(); show()">
        <div class="row2">
          <label class="field">Date<input type="date" [value]="date()" [max]="today()" [min]="oldestDate()" (input)="date.set(field($event)); position.set('')" /></label>
          <label class="field">Time<input type="time" [value]="clock()" (input)="clock.set(field($event)); position.set('')" /></label>
        </div>
        <p class="muted">Times are in your time zone, {{ zoneName() }}.</p>
        <label class="field">Or a journal position<input type="text" inputmode="numeric" autocomplete="off" [value]="position()" (input)="position.set(field($event))" /></label>
        <div class="quick" role="group" aria-label="Quick picks">
          <span class="muted">Quick picks:</span>
          <button type="button" class="btn quiet" (click)="pick(hourAgo())">1 hour ago</button>
          <button type="button" class="btn quiet" (click)="pick(todayStart())">Today at 00:00</button>
          <button type="button" class="btn quiet" (click)="pick(yesterdayEvening())">Yesterday at 17:00</button>
        </div>
        @if (problem(); as problem) {
          <p class="err" role="alert"><bt-icon name="circle-x" /><span>{{ problem }}</span></p>
        } @else if (retention(); as retention) {
          <p class="muted">{{ retention }}</p>
        }
        <footer>
          @if (time.active()) {
            <button type="button" class="btn" (click)="backToNow()">Back to now</button>
          }
          <button type="submit" class="btn primary">Show this moment</button>
        </footer>
      </form>
    </div>
  `,
})
export class TimeControlPanel {
  protected readonly time = inject(TimeControl);
  private readonly clockNow = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly session = inject(ConsoleSession);
  protected readonly panelId = TIME_CONTROL_ID;

  protected readonly date = signal('');
  protected readonly clock = signal('17:00');
  protected readonly position = signal('');
  protected readonly problem = signal<string | null>(null);

  protected readonly today = computed(() => partsIn(this.clockNow.now(), this.zone).date);
  private readonly oldest = computed(() => {
    const oldest = this.session.meta()?.journal?.oldest_as_of;
    return oldest ? new Date(oldest) : null;
  });
  protected readonly oldestDate = computed(() => {
    const oldest = this.oldest();
    return oldest ? partsIn(oldest, this.zone).date : null;
  });
  protected readonly zoneName = computed(() => {
    const city = this.zone.split('/').pop()?.replace(/_/g, ' ') ?? this.zone;
    const short = new Intl.DateTimeFormat('en-US', {timeZone: this.zone, timeZoneName: 'short'}).formatToParts(this.clockNow.now()).find((part) => part.type === 'timeZoneName')?.value;
    return short ? `${city} (${short})` : city;
  });
  protected readonly retention = computed(() => {
    const journal = this.session.meta()?.journal;
    const oldest = this.oldest();
    if (!journal || !oldest) return null;
    const name = this.session.me()?.organization.name ?? 'This organization';
    const since = absoluteTime(oldest, this.clockNow.now(), this.zone);
    return journal.legal_hold ? `${name} is under a legal hold, so baton keeps everything since ${since}.` : `baton keeps ${journal.retention_months} months: from ${since}.`;
  });

  protected field(event: Event): string {
    return (event.target as HTMLInputElement).value;
  }

  protected onToggle(event: Event): void {
    const open = (event as ToggleEvent).newState === 'open';
    this.time.pickerOpen.set(open);
    if (!open) return;
    this.problem.set(null);
    const asOf = this.time.asOf();
    const start = asOf?.kind === 'time' ? asOf.at : this.yesterdayEvening();
    const parts = partsIn(start, this.zone);
    this.date.set(parts.date);
    this.clock.set(parts.time);
    this.position.set(asOf?.kind === 'position' ? String(asOf.position) : '');
  }

  protected hourAgo(): Date {
    return new Date(this.clockNow.now().getTime() - 3600_000);
  }

  protected todayStart(): Date {
    return instantIn(this.today(), '00:00', this.zone)!;
  }

  protected yesterdayEvening(): Date {
    return new Date(instantIn(this.today(), '17:00', this.zone)!.getTime() - 24 * 3600_000);
  }

  protected pick(at: Date): void {
    const parts = partsIn(at, this.zone);
    this.date.set(parts.date);
    this.clock.set(parts.time);
    this.position.set('');
    this.show();
  }

  protected show(): void {
    const position = this.position().trim();
    if (position) {
      if (!/^\d+$/.test(position)) {
        this.problem.set('A journal position is a whole number, such as 1204330.');
        return;
      }
      this.go(position);
      return;
    }
    const at = instantIn(this.date(), this.clock(), this.zone);
    if (!at) {
      this.problem.set('Pick a date and a time.');
      return;
    }
    if (at.getTime() > this.clockNow.now().getTime()) {
      this.problem.set('Pick a moment before now. baton cannot show what has not happened yet.');
      return;
    }
    const oldest = this.oldest();
    if (oldest && at.getTime() < oldest.getTime()) {
      const months = this.session.meta()?.journal?.retention_months;
      this.problem.set(`baton keeps ${months ?? 'a limited number of'} months, so the oldest moment it can show is ${absoluteTime(oldest, this.clockNow.now(), this.zone)}. Pick a later moment.`);
      return;
    }
    this.go(at.toISOString());
  }

  protected backToNow(): void {
    this.close();
    this.time.backToNow();
  }

  private go(value: string): void {
    this.problem.set(null);
    this.close();
    this.time.show(value);
  }

  private close(): void {
    const panel = document.getElementById(this.panelId);
    if (panel?.matches(':popover-open')) panel.hidePopover();
  }
}
