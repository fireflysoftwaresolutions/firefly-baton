import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';

/**
 * A meter (DESIGN.md, Numbers): a thin bar with its words ("6 of 11 done"), toward a milestone. The bar is an image
 * named with the full sentence ("6 of 11 items done"); nothing else in the console is a bar.
 */
@Component({
  selector: 'bt-meter',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <span class="bar" role="img" [attr.aria-label]="spoken()"><span [style.width.%]="percent()"></span></span>
    <span class="says">{{ words() }}</span>
  `,
  host: {class: 'meter'},
})
export class Meter {
  readonly done = input.required<number>();
  readonly total = input.required<number>();
  /** What it counts, in the spoken name: "items". */
  readonly noun = input('items');

  protected readonly percent = computed(() => (this.total() > 0 ? Math.round((this.done() / this.total()) * 100) : 0));
  protected readonly words = computed(() => (this.total() > 0 ? `${this.done()} of ${this.total()} done` : `No ${this.noun()} yet`));
  protected readonly spoken = computed(() => (this.total() > 0 ? `${this.done()} of ${this.total()} ${this.noun()} done` : `No ${this.noun()} yet`));
}
