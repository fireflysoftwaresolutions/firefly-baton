import {Component, booleanAttribute, computed, input} from '@angular/core';
import {CopyDetails} from './copy-details';
import {asSaid, type Said} from './said';

/**
 * The sentence of a failed action, as an alert, and Copy details after it when the console has no sentence of its
 * own for the failure (console.md, Errors). The button stays outside the alert: an alert is read whole whenever it
 * changes, so "Copied" inside it would read the sentence again. The page's own box around it gives the tone.
 */
@Component({
  selector: 'bt-failure-line',
  imports: [CopyDetails],
  template: `
    @if (line(); as line) {
      <span class="text" role="alert">{{ line.text }}</span>
      <bt-copy-details [quiet]="quiet()" [failure]="line.failure" />
    }
  `,
  styles: `
    :host {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
    }
    .text {
      flex-basis: 100%;
      min-width: 0;
    }
  `,
})
export class FailureLine {
  /** The sentence: a plain one, or one with baton's failure behind it. */
  readonly said = input<string | Said | null>(null);
  /** The quiet look, for a failure inside one part of a page; a dialog's and a banner's are secondary buttons. */
  readonly quiet = input(false, {transform: booleanAttribute});

  protected readonly line = computed(() => asSaid(this.said()));
}
