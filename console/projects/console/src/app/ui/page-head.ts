import {Component, computed, inject, input} from '@angular/core';
import {READER_TIME_ZONE, clockWithSeconds} from 'baton-ui';
import {LiveStream} from '../core/live-stream';
import {LiveStatus} from '../shell/live-status';

/**
 * The top of every screen: its title, the one sentence that answers its question, and its actions. While the
 * stream reconnects the answer adds "Showing what baton knew at 10:41:52." On phones the live status sits here.
 */
@Component({
  selector: 'bt-page-head',
  imports: [LiveStatus],
  template: `
    <div class="page-head">
      <div class="titles">
        <ng-content select="[crumbs]" />
        <h1 tabindex="-1">{{ heading() }}</h1>
        <p class="answer" [attr.aria-busy]="busy() || null">{{ answer() }}</p>
        @if (live() && stale() && heard(); as heard) {
          <p class="sub stale">Showing what baton knew at {{ heard }}.</p>
        }
        <ng-content select="[sub]" />
        @if (live()) {
          <bt-live-status class="phone-live" />
        }
      </div>
      <div class="page-actions"><ng-content /></div>
    </div>
  `,
  styles: `
    .stale {
      color: var(--warning-ink);
    }
    .page-actions:empty {
      display: none;
    }
    .phone-live {
      display: none;
    }
    h1:focus {
      outline: none;
    }
    @media (max-width: 759.98px) {
      .phone-live {
        display: block;
      }
    }
  `,
})
export class PageHead {
  readonly heading = input.required<string>();
  readonly answer = input.required<string>();
  /** While the answer reads "Loading…". */
  readonly busy = input(false);
  /** Pages fed by the live stream show its state. */
  readonly live = input(true);
  private readonly stream = inject(LiveStream);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly stale = this.stream.stale;
  protected readonly heard = computed(() => {
    const heard = this.stream.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
}
