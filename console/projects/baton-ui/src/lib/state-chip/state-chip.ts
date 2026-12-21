import {Component, computed, input} from '@angular/core';
import {STATES, StateGroup, StateToken} from '../../brand/states';
import {Icon} from '../icon/icon';

/**
 * A state as a word, an icon and a border (brand rule: color helps, it never carries the meaning alone).
 * `group` and `state` name a state of brand/tokens.json; `label` is only for states that borrow a group's hue,
 * such as an activity that succeeded drawn with the item's Done tokens.
 */
@Component({
  selector: 'bt-state-chip',
  imports: [Icon],
  template: `
    <span
      class="chip"
      [attr.data-border]="token().border"
      [class.struck]="struck()"
      [style.--chip-ink]="'var(--' + token().token + '-ink)'"
      [style.--chip-bg]="'var(--' + token().token + '-bg)'"
      [style.--chip-edge]="'var(--' + token().token + '-edge)'"
    >
      <bt-icon [name]="token().icon" [size]="14" />
      <span class="label">{{ label() ?? token().label }}</span>
    </span>
  `,
  styles: `
    :host {
      display: inline-flex;
      vertical-align: middle;
    }
    .chip {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      font: var(--type-caption);
      padding: 2px 8px 2px 6px;
      border-radius: var(--radius-xs);
      white-space: nowrap;
      color: var(--chip-ink);
      background: var(--chip-bg);
      border: 1px solid var(--chip-edge);
    }
    .chip[data-border='dashed'] {
      border-style: dashed;
    }
    .chip[data-border='dotted'] {
      border-style: dotted;
    }
    .chip[data-border='double'] {
      border-style: double;
      border-width: 3px;
      padding: 0 6px 0 4px;
    }
    .struck .label {
      text-decoration: line-through;
    }
  `,
})
export class StateChip {
  readonly group = input.required<StateGroup>();
  readonly state = input.required<string>();
  readonly label = input<string | undefined>(undefined);

  protected readonly token = computed<StateToken>(() => {
    const group: Record<string, StateToken> = STATES[this.group()];
    const found = group[this.state()];
    if (!found) throw new Error(`No state ${this.state()} in ${this.group()}`);
    return found;
  });
  protected readonly struck = computed(() => this.group() === 'claims' && this.state() === 'expired');
}
