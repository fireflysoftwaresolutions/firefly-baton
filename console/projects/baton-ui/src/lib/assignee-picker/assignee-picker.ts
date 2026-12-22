import {ChangeDetectionStrategy, Component, ElementRef, computed, input, output, signal, viewChild} from '@angular/core';
import type {AssigneeWrite} from '../api';
import {Icon} from '../icon/icon';
import {AgentMark, Avatar, TeamMark} from '../identity/identity';

/** One choice of the picker: a person, a team, or an agent named with its person ("Ana Ruiz · Claude"). */
export interface PickOption {
  /** Stable key: `person:<mbr_>`, `team:<team_>`, `agent:<agt_>`. */
  readonly key: string;
  readonly group: 'person' | 'team' | 'agent';
  readonly name: string;
  /** What they can do and their load ("Research, writing; 4 of 5 open"), or a team's rule; null shows nothing. */
  readonly sub: string | null;
  /** "Away until Jan 6", shown in warning ink in place of the load. */
  readonly away?: string | null;
  /** For an agent: its person's name and the agent's label, for its mark. */
  readonly person?: string;
  readonly agent?: string;
  readonly write: AssigneeWrite;
}

const GROUPS: readonly {readonly group: PickOption['group']; readonly heading: string}[] = [
  {group: 'person', heading: 'People'},
  {group: 'team', heading: 'Teams'},
  {group: 'agent', heading: 'Agents'},
];

let next = 0;

/**
 * The assignee picker (DESIGN.md, Planning): a button that opens a popover with a search field and three groups,
 * People (what they can do and their load, or their away date in warning ink), Teams and Agents named with their
 * person. The chosen option has a check and aria-pressed. The popover is a dialog with a name and a Close button;
 * Escape and a click outside close it, and focus returns to the button.
 */
@Component({
  selector: 'bt-assignee-picker',
  imports: [AgentMark, Avatar, Icon, TeamMark],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button type="button" class="btn quiet pick-btn" [attr.popovertarget]="id" [disabled]="disabled()"><span class="trunc">{{ label() }}@if (spoken(); as spoken) {<span class="vh">, {{ spoken }}</span>}</span></button>
    <div #pop class="pop picker" popover role="dialog" [id]="id" [attr.aria-label]="heading()" (toggle)="onToggle($event)">
      <div class="pick-field">
        <input #field type="search" [placeholder]="'Find a person, a team or an agent'" aria-label="Find a person, a team or an agent" [value]="query()" (input)="query.set(field.value)" (keydown)="onFieldKey($event)" />
        <button type="button" class="btn quiet icon" aria-label="Close" [attr.popovertarget]="id" popovertargetaction="hide"><bt-icon name="x" /></button>
      </div>
      <div #list class="pick-body">
        @for (group of groups(); track group.group) {
          <p class="pick-group">{{ group.heading }}</p>
          <div class="pick-list">
            @for (option of group.options; track option.key) {
              <button class="opt-row" type="button" [attr.aria-pressed]="option.key === chosen()" (click)="pick(option)" (keydown)="onListKey($event)">
                @switch (option.group) {
                  @case ('team') {
                    <bt-team-mark [name]="option.name" />
                  }
                  @case ('agent') {
                    <bt-agent-mark [person]="option.person ?? option.name" [agent]="option.agent ?? ''" />
                  }
                  @default {
                    <bt-avatar size="sm" [name]="option.name" />
                  }
                }
                <span class="t">
                  <span class="name">{{ option.name }}</span>
                  @if (option.away) {
                    <span class="away"><bt-icon name="plane" class="inherit" />{{ option.away }}</span>
                  } @else if (option.sub) {
                    <span class="sub">{{ option.sub }}</span>
                  }
                </span>
                @if (option.key === chosen()) {
                  <bt-icon name="check" />
                } @else {
                  <span></span>
                }
              </button>
            }
          </div>
        } @empty {
          <p class="pick-none">Nobody matches “{{ query() }}”.</p>
        }
      </div>
    </div>
  `,
  styles: `
    :host {
      display: contents;
    }
    .picker {
      width: min(24rem, calc(100vw - 32px));
      padding: 0;
    }
    .picker:is(:popover-open, .\\:popover-open) {
      gap: 0;
    }
    .pick-field {
      display: flex;
      gap: var(--space-2);
      align-items: center;
      padding: var(--space-3);
      border-bottom: 1px solid var(--line);
    }
    .pick-group {
      font: var(--type-label);
      color: var(--muted);
      padding: var(--space-3) var(--space-3) var(--space-1);
    }
    .pick-list {
      display: grid;
      padding: 0 var(--space-1) var(--space-2);
    }
    .opt-row {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      align-items: center;
      gap: var(--space-3);
      min-height: var(--layout-row-default);
      padding: var(--space-1) var(--space-2);
      border: 0;
      border-radius: var(--radius-sm);
      background: transparent;
      color: var(--text);
      text-align: left;
      cursor: pointer;
    }
    .opt-row:hover {
      background: var(--hover);
    }
    .opt-row[aria-pressed='true'] {
      background: var(--selected);
      font-weight: 600;
    }
    .opt-row .t {
      display: grid;
      min-width: 0;
    }
    .opt-row .t > * {
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .sub {
      font: var(--type-caption);
      color: var(--muted);
    }
    .away {
      display: inline-flex;
      gap: var(--space-1);
      align-items: center;
      font: var(--type-caption);
      color: var(--warning-ink);
    }
    @media (pointer: coarse) {
      .opt-row {
        min-height: var(--layout-target-touch);
      }
    }
    .pick-field input {
      flex: 1;
      min-width: 0;
    }
    .pick-body {
      max-height: 22rem;
      overflow: auto;
    }
    .pick-none {
      padding: var(--space-3);
      color: var(--muted);
    }
  `,
})
export class AssigneePicker {
  readonly options = input.required<readonly PickOption[]>();
  /** The key of the current holder, checked and pressed. */
  readonly chosen = input<string | null>(null);
  /** The button's text: "Assign…", or the proposed holder's name in a distribution. */
  readonly label = input('Assign…');
  /** What the button is about, said after its text to screen readers: "Assign…, Draft the summary" (WCAG 2.5.3). */
  readonly spoken = input<string | null>(null);
  readonly heading = input('Who does it');
  readonly disabled = input(false);
  readonly picked = output<PickOption>();

  protected readonly id = `bt-pick-${next++}`;
  protected readonly query = signal('');
  private readonly pop = viewChild.required<ElementRef<HTMLElement>>('pop');
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');
  private readonly list = viewChild.required<ElementRef<HTMLElement>>('list');

  protected readonly groups = computed(() => {
    const words = this.query().trim().toLowerCase();
    const shown = this.options().filter((option) => !words || `${option.name} ${option.sub ?? ''} ${option.away ?? ''}`.toLowerCase().includes(words));
    return GROUPS.map((group) => ({...group, options: shown.filter((option) => option.group === group.group)})).filter((group) => group.options.length);
  });

  protected pick(option: PickOption): void {
    this.picked.emit(option);
    const pop = this.pop().nativeElement;
    if (pop.matches(':popover-open')) pop.hidePopover();
  }

  protected onToggle(event: Event): void {
    if ((event as ToggleEvent).newState === 'open') {
      this.query.set('');
      this.field().nativeElement.focus();
    }
  }

  /** Arrow down from the field moves to the first option. */
  protected onFieldKey(event: KeyboardEvent): void {
    if (event.key !== 'ArrowDown') return;
    event.preventDefault();
    this.list().nativeElement.querySelector<HTMLButtonElement>('.opt-row')?.focus();
  }

  /** Arrows move between the options; up from the first goes back to the field. */
  protected onListKey(event: KeyboardEvent): void {
    if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return;
    const rows = [...this.list().nativeElement.querySelectorAll<HTMLButtonElement>('.opt-row')];
    const at = rows.indexOf(document.activeElement as HTMLButtonElement);
    if (at < 0) return;
    event.preventDefault();
    const to = at + (event.key === 'ArrowDown' ? 1 : -1);
    if (to < 0) this.field().nativeElement.focus();
    else rows[Math.min(to, rows.length - 1)].focus();
  }
}
