import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';

export type CardTone = 'asks' | 'warn' | 'conflict' | null;

let next = 0;

/**
 * A card with the fixed anatomy (DESIGN.md, Cards): a header with an optional 32 px mark, a title, one meta line
 * and at most one quiet control; a body of one short block; a footer with one row of actions, the first of them
 * the card's action. Never a card inside a card.
 *
 * Content: `[card-mark]` before the title (an avatar, a team mark), `[card-control]` after it (revealed on hover
 * and focus), the body as plain content, and a `<footer>` for the actions. A `list` card runs its row list from
 * edge to edge.
 */
@Component({
  selector: 'article[bt-card]',
  imports: [Icon],
  template: `
    <header>
      @if (kind(); as kind) {
        <span class="kind" [class.asks]="tone() === 'asks'" [class.warn-tile]="tone() === 'warn'" [class.conflict-tile]="tone() === 'conflict'" aria-hidden="true">
          <bt-icon [name]="kind" />
        </span>
      }
      <ng-content select="[card-mark]" />
      <div class="t">
        <h3 [id]="headingId" [attr.aria-level]="level() === 2 ? 2 : null">{{ heading() }}<ng-content select="[card-heading]" /></h3>
        @if (meta()) {
          <p class="meta">{{ meta() }}</p>
        }
        <ng-content select="[card-meta]" />
      </div>
      <ng-content select="[card-control]" />
    </header>
    <ng-content />
    <ng-content select="footer" />
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    class: 'card',
    '[class.list]': 'list()',
    '[attr.aria-labelledby]': 'labelledBy()',
  },
})
export class Card {
  readonly heading = input.required<string>();
  readonly meta = input<string | null>(null);
  /** The kind of ask or thing, as a 32 px tile with its icon. */
  readonly kind = input<IconName | null>(null);
  readonly tone = input<CardTone>(null);
  readonly level = input<2 | 3>(3);
  readonly list = input(false);
  protected readonly headingId = `bt-card-${next++}`;
  protected readonly labelledBy = computed(() => this.headingId);
}
