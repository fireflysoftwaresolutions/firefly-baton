import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';

export type RaciRole = 'R' | 'A' | 'C' | 'I';

/** The roles in plain words, as every screen says them (console.md, Names): the letters stay the RACI shorthand. */
const WORDS: Record<RaciRole, string> = {R: 'Does it', A: 'Answers for it', C: 'Asked', I: 'Told'};

/**
 * A RACI chip (DESIGN.md, Planning): the ledger's border grammar, no new colors. R solid (does it), A double
 * (answers for it, one person), C dashed (asked before), I dotted (told after). Its input is `kind`, never `role`:
 * a static `role="R"` on the element would be an ARIA role no assistive technology knows (WCAG 4.1.2).
 */
@Component({
  selector: 'bt-raci',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="raci" [attr.data-role]="kind()"><b aria-hidden="true">{{ kind() }}</b><span>{{ word() }}</span></span>`,
})
export class Raci {
  readonly kind = input.required<RaciRole>();
  protected readonly word = computed(() => WORDS[this.kind()]);
}
