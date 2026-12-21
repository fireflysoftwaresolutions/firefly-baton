import {Component, computed, effect, inject} from '@angular/core';
import {Icon, LiveAnnouncer, type IconName} from 'baton-ui/core';
import {LiveStream, type LiveState} from '../core/live-stream';
import {TimeControl} from '../core/time-control';

const SHOWN: Record<LiveState, {readonly text: string; readonly icon: IconName}> = {
  connecting: {text: 'Connecting…', icon: 'refresh-cw'},
  live: {text: 'Live', icon: 'radio'},
  reconnecting: {text: 'Reconnecting…', icon: 'refresh-cw'},
  reloading: {text: 'Catching up…', icon: 'refresh-cw'},
  offline: {text: 'Offline', icon: 'wifi-off'},
};
const SPOKEN: Partial<Record<LiveState, string>> = {
  reconnecting: 'Live updates paused. Reconnecting.',
  reloading: 'Catching up with the latest changes.',
  offline: 'You are offline.',
};

/** The one live status of the console (console.md, the shell): Live, Reconnecting…, Catching up…, Offline. */
@Component({
  selector: 'bt-live-status',
  imports: [Icon],
  template: `
    @if (time.moment(); as moment) {
      <span class="live" data-live="paused" [title]="'Showing ' + moment"><bt-icon name="pause" /><span>Paused</span></span>
    } @else {
      <span class="live" [attr.data-live]="state()"><bt-icon [name]="shown().icon" /><span>{{ shown().text }}</span></span>
    }
  `,
  styles: `
    .live {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font: var(--type-caption);
      color: var(--muted);
      white-space: nowrap;
    }
    [data-live='live'] bt-icon {
      color: var(--session-active-ink);
    }
    [data-live='reconnecting'],
    [data-live='reloading'] {
      color: var(--warning-ink);
    }
    [data-live='offline'] {
      color: var(--danger-ink);
    }
  `,
})
export class LiveStatus {
  private readonly live = inject(LiveStream);
  protected readonly time = inject(TimeControl);
  protected readonly state = this.live.state;
  protected readonly shown = computed(() => SHOWN[this.state()]);

  constructor() {
    const announcer = inject(LiveAnnouncer);
    let previous: LiveState | null = null;
    effect(() => {
      const state = this.state();
      const spoken = SPOKEN[state];
      if (previous !== null && state !== previous && spoken) announcer.announce(spoken);
      previous = state;
    });
  }
}
