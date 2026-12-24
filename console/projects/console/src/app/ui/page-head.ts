import {ChangeDetectionStrategy, Component, computed, inject, input} from '@angular/core';
import {PageHeader, READER_TIME_ZONE, clockWithSeconds, type Trail} from 'baton-ui';
import {LiveStream} from '../core/live-stream';

/**
 * The page header of a live console screen (console.md, Screen anatomy), on baton-ui's PageHeader: the trail, the
 * title, the one line of context (or the identity line of an object, in `[identity]`), and the page's controls.
 * While the stream reconnects, the context says what baton knew and when.
 */
@Component({
  selector: 'bt-page-head',
  imports: [PageHeader],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header bt-page-header [heading]="heading()" [trail]="trail()">
      <ng-content select="[identity]" ngProjectAs="[identity]" />
      @if (live() && stale() && heard(); as heard) {
        <p context class="context">Showing what baton knew at {{ heard }}. Reconnecting…</p>
      } @else if (answer()) {
        <p context class="context answer" [attr.role]="busy() ? 'status' : null" [style.--phone-lines]="phoneLines()">{{ answer() }}</p>
      }
      <ng-content select="[sub]" ngProjectAs="[context]" />
      <ng-content />
    </header>
  `,
  styles: `
    :host {
      display: block;
    }
    .page-actions:empty {
      display: none;
    }
    @media (max-width: 759px) {
      .answer {
        min-block-size: calc(var(--phone-lines, 1) * 1lh);
      }
    }
  `,
})
export class PageHead {
  readonly heading = input.required<string>();
  /** The place, and the module on an object page (console.md, Screen anatomy). */
  readonly trail = input<Trail>([]);
  /** The one line of context: counts with what they count ("12 items in EU fee launch, 3 with nobody on them"). */
  readonly answer = input.required<string>();
  /** While the context reads "Loading…". */
  readonly busy = input(false);
  /** Pages fed by the live stream say when it reconnects. */
  readonly live = input(true);
  /**
   * The lines the context takes on a phone from the first paint, when the loaded answer is longer than one line
   * there: "Loading…" then keeps its final height, so nothing under it moves when the answer arrives.
   */
  readonly phoneLines = input<number | null>(null);
  private readonly stream = inject(LiveStream);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly stale = this.stream.stale;
  protected readonly heard = computed(() => {
    const heard = this.stream.lastHeard();
    return heard ? clockWithSeconds(heard, this.zone) : null;
  });
}
