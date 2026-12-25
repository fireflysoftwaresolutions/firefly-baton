import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import type {InboxItem as InboxItemRecord} from '../api';
import {Icon} from '../icon/icon';
import type {IconName} from '../../brand/icons';
import {StateChip} from '../state-chip/state-chip';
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

/** Lessons a project's agents wait to have confirmed (D69): a notice by kind, an ask by its ref ("lessons:<project>"). */
const LESSONS = {label: 'Lessons to confirm', icon: 'lightbulb'} as const;

/** An import placeholder that waits for an admin to merge it into a member (ref "placeholder:<member>"). */
const PLACEHOLDER = {label: 'Placeholder to merge', icon: 'users'} as const;

/** The kind of an inbox item in words and its icon; lessons to confirm and a placeholder to merge by their ref. */
export function inboxKind(kind: InboxItemRecord['kind'], ref = ''): {readonly label: string; readonly icon: IconName} {
  if (ref.startsWith('lessons')) return LESSONS;
  if (ref.startsWith('placeholder:')) return PLACEHOLDER;
  return KINDS[kind];
}

/**
 * What follows an initiative's name wherever it shows in place of a project: " initiative", so nobody reads it as a
 * project ("Refunds v2 initiative"); nothing when its name already ends with the word ("Refunds initiative").
 */
export function initiativeWord(name: string): string {
  return /\binitiative$/i.test(name.trim()) ? '' : ' initiative';
}

/** A mark of the contract as its chip in the marks group. */
const MARK_CHIP = {source_changed: 'sourceChanged', source_missing: 'sourceMissing', input_changed: 'inputChanged'} as const;

/** Kinds that wait for the reader's answer: their row draws the violet tile of an ask. */
const ASKS = new Set(['handoff', 'request', 'decision', 'approval', 'delegated_item', 'team_assignment', 'assignment', 'consulted']);

/**
 * One row of the inbox on the system's row list (DESIGN.md, Rows): the kind's tile, the ask as the row's one link,
 * who sent it and the project, with when it ends (or since when someone waits), and when it came, on every row. The link opens the item's sheet and updates the URL.
 * Its list declares the columns (`.inbox-list`).
 */
@Component({
  selector: 'bt-inbox-item',
  imports: [Icon, NgTemplateOutlet, StateChip, Time],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="cell">
      <span class="kind-tile" [class.asks]="asks()" [class.warn-tile]="warn()" aria-hidden="true"><bt-icon [name]="kind().icon" /></span>
      <ng-template #ask><a class="row-link" [href]="href()" [attr.aria-current]="current() ? 'true' : null" dir="auto">@if (sayKind()) {<span class="vh">{{ kindLabel() }}: </span>}{{ item().summary }}</a></ng-template>
      <!-- A step approval carries the step's marks (R44.4): the first one follows the ask, so a changed source shows
           before the reader opens it, and goes under the ask when both do not fit; the detail lists every one. -->
      @if (firstMark(); as mark) {
        <span class="ask"><ng-container *ngTemplateOutlet="ask" /><bt-state-chip class="row-mark" group="marks" [state]="mark" /></span>
      } @else {
        <ng-container *ngTemplateOutlet="ask" />
      }
    </span>
    <span class="cell quiet" [attr.data-label]="item().reason?.text ? 'Reason' : 'From'">
      @if (item().reason?.text; as reason) {
        <span class="trunc">@if (item().reason?.author?.display_name; as author) {<span class="vh">{{ author }} wrote: </span>}<bdi dir="auto">“{{ reason }}”</bdi></span>
      } @else if (line(); as line) {
        <span class="trunc">{{ line }}</span>
      } @else {
        <!-- Only who sent it is cut, and only when the whole line does not fit: the kind, the project and the
             deadline stay whole (the kind first after the deadline). -->
        @if (who(); as who) {
          <span class="sender trunc"><bdi>{{ who }}</bdi>,</span>
        }
        <span class="kindword">{{ ' ' }}{{ kindLabel() }}</span>
      }
      <!-- The project follows who sent it, so a reader of two projects knows where to act; cut after who, never itself.
           An item about a record of an initiative (a decision asked in one) has no project: the initiative takes its
           place, named as people named it and said to be an initiative, so nobody reads it as a project. -->
      @if (project(); as project) {
        <span class="project">{{ ' ' }}· <bdi>{{ project }}</bdi></span>
      } @else if (item().initiative; as initiative) {
        <span class="project">{{ ' ' }}· <bdi>{{ initiative.name }}</bdi>{{ initiativeWord() }}</span>
      }
      <!-- What ends, or since when someone waits, follows who sent it; never cut, a deadline in warning ink. Each part
           starts with a space, so its text reads as words where the layout's gap does not show. -->
      @if (due(); as due) {
        <span class="deadline warn-text">{{ ' ' }}· {{ dueWord() }} <bt-time [at]="due" /></span>
      } @else if (item().waiting_since; as since) {
        <span class="since">{{ ' ' }}· waits since <bt-time [at]="since" /></span>
      } @else if (item().ends_at; as ends) {
        <span class="deadline warn-text">{{ ' ' }}· ends <bt-time [at]="ends" /></span>
      }
    </span>
    <!-- When it came, on every row: the list is newest first by arrival. -->
    <span class="cell end" data-label="Came"><span class="trunc"><bt-time [at]="item().created_at" /></span></span>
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
  /** The project it belongs to, by name: "EU fee launch". With none, the item's initiative shows in its place. */
  readonly project = input<string | null | undefined>(undefined);
  /** What the screen says in place of who sent it and the kind: "Written by Ana’s, Ben’s and your agents". */
  readonly line = input<string | null | undefined>(undefined);
  protected readonly kind = computed(() => inboxKind(this.item().kind, this.item().ref));
  protected readonly initiativeWord = computed(() => initiativeWord(this.item().initiative?.name ?? ''));
  protected readonly kindLabel = computed(() => this.label() || this.kind().label);
  /** The link says its kind once: not when the summary already starts with it ("Review request"). */
  protected readonly sayKind = computed(() => !this.item().summary.toLowerCase().startsWith(this.kindLabel().toLowerCase()));
  /** An ask draws the violet tile; lessons a project's agents wait to have confirmed ask too (D69). */
  protected readonly asks = computed(() => ASKS.has(this.item().kind) || this.item().ref.startsWith('lessons'));
  protected readonly warn = computed(() => this.item().kind === 'contention' || this.item().kind === 'lock_expiring');
  protected readonly firstMark = computed(() => {
    const mark = this.item().marks?.[0]?.mark;
    return mark ? MARK_CHIP[mark] : null;
  });
}
