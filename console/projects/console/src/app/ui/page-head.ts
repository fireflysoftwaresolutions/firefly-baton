import {ChangeDetectionStrategy, Component, computed, inject, input} from '@angular/core';
import {READER_TIME_ZONE, clockWithSeconds} from 'baton-ui';
import {LiveStream} from '../core/live-stream';

/**
 * The page header of a console screen on the design system (DESIGN.md, Page header): a short title, one line of
 * context in muted body text, cut rather than wrapped, and the page's controls on the right. While the stream
 * reconnects, the context says what baton knew and when. Pages built on baton-ui's PageHeader use that directly;
 * this one keeps the console's own crumbs slot and the reconnecting line.
 */
@Component({
  selector: 'bt-page-head',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="page-head">
      <div class="titles">
        <ng-content select="[crumbs]" />
        <h1 tabindex="-1">{{ heading() }}</h1>
        @if (live() && stale() && heard(); as heard) {
          <p class="context">Showing what baton knew at {{ heard }}. Reconnecting…</p>
        } @else {
          <p class="context answer" [attr.role]="busy() ? 'status' : null">{{ answer() }}</p>
        }
        <ng-content select="[sub]" />
      </div>
      <div class="page-actions"><ng-content /></div>
    </header>
  `,
  styles: `
    :host {
      display: block;
    }
    .page-actions:empty {
      display: none;
    }
  `,
})
export class PageHead {
  readonly heading = input.required<string>();
  /** The one line of context: counts with what they count ("12 items in EU fee launch, 3 with nobody on them"). */
  readonly answer = input.required<string>();
  /** While the context reads "Loading…". */
  readonly busy = input(false);
  /** Pages fed by the live stream say when it reconnects. */
  readonly live = input(true);
  private readonly stream = inject(LiveStream);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly stale = this.stream.stale;
  protected readonly heard = computed(() => {
    const heard = this.stream.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
}
