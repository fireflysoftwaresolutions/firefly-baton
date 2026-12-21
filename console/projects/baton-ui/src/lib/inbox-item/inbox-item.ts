import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import type {InboxItem as InboxItemRecord} from '../api';
import {Icon} from '../icon/icon';
import type {IconName} from '../../brand/icons';
import {Time} from '../time/time';

const KINDS: Record<InboxItemRecord['kind'], {readonly label: string; readonly icon: IconName}> = {
  handoff: {label: 'Handoff', icon: 'send'},
  request: {label: 'Request', icon: 'message-square-text'},
  decision: {label: 'Decision', icon: 'circle-question-mark'},
  approval: {label: 'Approval', icon: 'badge-check'},
  mention: {label: 'Mention', icon: 'at-sign'},
  delegated_item: {label: 'Delegated item', icon: 'corner-down-right'},
  team_assignment: {label: 'Team assignment', icon: 'users'},
  contention: {label: 'Contention', icon: 'triangle-alert'},
  break: {label: 'Claim broken', icon: 'unplug'},
  session_ended: {label: 'Session ended', icon: 'timer-off'},
  change_not_applied: {label: 'Change not applied', icon: 'circle-alert'},
  notice: {label: 'Notice', icon: 'info'},
  assignment: {label: 'Assigned to you', icon: 'user'},
  consulted: {label: 'Asked before', icon: 'message-square-text'},
  informed: {label: 'For your information', icon: 'info'},
  lock_expiring: {label: 'Lock ends soon', icon: 'timer-off'},
};

/** The kind of an inbox item in words and its icon. */
export function inboxKind(kind: InboxItemRecord['kind']): {readonly label: string; readonly icon: IconName} {
  return KINDS[kind];
}

/** Kinds that wait for the reader's answer: their row draws the violet tile of an ask. */
const ASKS = new Set(['handoff', 'request', 'decision', 'approval', 'delegated_item', 'team_assignment', 'assignment', 'consulted']);

/**
 * One row of the inbox on the system's row list (DESIGN.md, Rows): the kind's tile, the ask as the row's one link,
 * who sent it and from where, and when it ends or came. The link opens the item's sheet and updates the URL.
 * Its list declares the columns (`.inbox-list`).
 */
@Component({
  selector: 'bt-inbox-item',
  imports: [Icon, Time],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="cell">
      <span class="kind-tile" [class.asks]="asks()" [class.warn-tile]="warn()" aria-hidden="true"><bt-icon [name]="kind().icon" /></span>
      <a class="row-link" [href]="href()" [attr.aria-current]="current() ? 'true' : null" dir="auto"><span class="vh">{{ kindLabel() }}: </span>{{ item().summary }}</a>
    </span>
    <span class="cell quiet" data-label="From"><span class="trunc">@if (who(); as who) {<bdi>{{ who }}</bdi>, }{{ kindLabel() }}</span></span>
    <span class="cell end" data-label="Ends">
      <span class="trunc">
        @if (due(); as due) {
          {{ dueWord() }} <bt-time [at]="due" />
        } @else {
          <bt-time [at]="item().created_at" />
        }
      </span>
    </span>
  `,
  host: {class: 'row-item', '[class.is-selected]': 'current()'},
})
export class InboxItemRow {
  readonly item = input.required<InboxItemRecord>();
  readonly href = input.required<string>();
  readonly current = input(false);
  /** The person behind it, when the screen has read the record: "Ana Ruiz". */
  readonly who = input<string | null | undefined>(undefined);
  /** When it expires or is due, when the record says so. */
  readonly due = input<string | null | undefined>(undefined);
  readonly dueWord = input('due');
  /** The kind as the screen names it after reading the record ("Handoff request", "Plan approval"); else the kind. */
  readonly label = input<string | null | undefined>(undefined);
  protected readonly kind = computed(() => KINDS[this.item().kind]);
  protected readonly kindLabel = computed(() => this.label() || this.kind().label);
  protected readonly asks = computed(() => ASKS.has(this.item().kind));
  protected readonly warn = computed(() => this.item().kind === 'contention' || this.item().kind === 'lock_expiring');
}
