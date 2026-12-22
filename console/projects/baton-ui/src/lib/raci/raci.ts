import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';

export type RaciRole = 'R' | 'A' | 'C' | 'I';

const WORDS: Record<RaciRole, string> = {R: 'Responsible', A: 'Accountable', C: 'Consulted', I: 'Informed'};

/**
 * A RACI chip (DESIGN.md, Planning): the ledger's border grammar, no new colors. R solid (does it), A double
 * (answers for it, one person), C dashed (asked before), I dotted (told after).
 */
@Component({
  selector: 'bt-raci',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="raci" [attr.data-role]="role()"><b aria-hidden="true">{{ role() }}</b><span>{{ word() }}</span></span>`,
})
export class Raci {
  readonly role = input.required<RaciRole>();
  protected readonly word = computed(() => WORDS[this.role()]);
}
