import {Component, computed, effect, inject} from '@angular/core';
import {LiveAnnouncer, type IconName} from 'baton-ui/core';
import {LiveStream, type LiveState} from '../core/live-stream';
import {TimeControl} from '../core/time-control';

const SHOWN: Record<LiveState, {readonly text: string; readonly icon: IconName}> = {
  connecting: {text: 'Connecting…', icon: 'refresh-cw'},
  live: {text: 'Up to date', icon: 'circle'},
  reconnecting: {text: 'Reconnecting…', icon: 'refresh-cw'},
  reloading: {text: 'Catching up…', icon: 'refresh-cw'},
  offline: {text: 'Offline', icon: 'wifi-off'},
};
const SPOKEN: Partial<Record<LiveState, string>> = {
  reconnecting: 'Live updates paused. Reconnecting.',
  reloading: 'Catching up with the latest changes.',
  offline: 'You are offline.',
};

/**
 * The console's one connection status (console.md, the shell): Up to date, Reconnecting…, Catching up…, Offline,
 * or Paused at a past moment, with a steady dot; never Live, which is only the module's name (D264). In the header
 * from 760 px up; below it, the page header shows it as one caption line after the context line.
 */
@Component({
  selector: 'bt-live-status',
  template: `
    @if (time.moment(); as moment) {
      <span class="live" data-live="paused" [attr.data-tip]="'Showing ' + moment + ', not live'"><span class="pulse" aria-hidden="true"></span><span>Paused</span></span>
    } @else {
      <span class="live" [attr.data-live]="look()"><span class="pulse" aria-hidden="true"></span><span>{{ shown().text }}</span></span>
    }
  `,
})
export class LiveStatus {
  private readonly live = inject(LiveStream);
  protected readonly time = inject(TimeControl);
  protected readonly state = this.live.state;
  protected readonly shown = computed(() => SHOWN[this.state()]);
  /** The mark's look: a filled dot when live, a dashed ring while it reconnects, a ring when offline. */
  protected readonly look = computed(() => {
    const state = this.state();
    return state === 'live' ? 'live' : state === 'offline' ? 'offline' : 'reconnecting';
  });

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
