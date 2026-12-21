import {Component, computed, input} from '@angular/core';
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
};

/** The kind of an inbox item in words and its icon. */
export function inboxKind(kind: InboxItemRecord['kind']): {readonly label: string; readonly icon: IconName} {
  return KINDS[kind];
}

/**
 * One row of the inbox: the kind with its icon, who or what it concerns, its summary, and when it is due or came.
 * A link: it opens the item's detail and updates the URL.
 */
@Component({
  selector: 'bt-inbox-item',
  imports: [Icon, Time],
  template: `
    <a class="row" [href]="href()" [attr.aria-current]="current() ? 'true' : null">
      <bt-icon class="kind-icon" [name]="kind().icon" />
      <span class="kind">{{ kindLabel() }}@if (who(); as who) {<span class="who"> · <bdi>{{ who }}</bdi></span>}</span>
      <span class="when">
        @if (due(); as due) {
          {{ dueWord() }} <bt-time [at]="due" />
        } @else {
          <bt-time [at]="item().created_at" />
        }
      </span>
      <span class="vh">, </span>
      <span class="sum" dir="auto">{{ item().summary }}</span>
    </a>
  `,
  styles: `
    .row {
      display: grid;
      grid-template-columns: 20px minmax(0, 1fr) auto;
      gap: 2px var(--space-2);
      padding: var(--space-3) var(--space-4);
      color: var(--text);
      text-decoration: none;
      align-items: center;
    }
    .row:hover {
      background: var(--hover);
    }
    .row[aria-current='true'] {
      background: var(--selected);
    }
    .row:focus-visible {
      outline-offset: -3px;
    }
    .kind {
      font: var(--type-label);
      min-width: 0;
    }
    .who {
      font-weight: 400;
    }
    .when {
      font: var(--type-caption);
      color: var(--muted);
      white-space: nowrap;
    }
    .sum {
      grid-column: 2 / -1;
      color: var(--muted);
      font: var(--type-small);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    @media (max-width: 759.98px) {
      .row {
        min-height: var(--layout-target-touch);
      }
      .sum {
        white-space: normal;
      }
    }
  `,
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
}
