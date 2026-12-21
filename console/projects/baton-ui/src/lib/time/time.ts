import {Component, booleanAttribute, computed, inject, input} from '@angular/core';
import {Clock, READER_TIME_ZONE} from './clock';
import {absoluteTime, fullTime, relativeTime, timePhrase} from './format';

/**
 * A time as the console writes it: "10:52 (in 10 min)", with `<time datetime>` and a title naming the full date,
 * time and zone. `relative="only"` writes just "40 min ago"; `phrase` writes "yesterday at 16:40" for a sentence.
 */
@Component({
  selector: 'bt-time',
  template: `<time [attr.datetime]="iso()" [title]="title()">{{ text() }}</time>`,
  styles: `
    time {
      white-space: nowrap;
      font-variant-numeric: tabular-nums;
    }
  `,
})
export class Time {
  readonly at = input.required<string | Date>();
  readonly relative = input<boolean | 'only'>(false);
  /** For a sentence: "wrote yesterday at 16:40" instead of "Dec 20, 16:40". */
  readonly phrase = input(false, {transform: booleanAttribute});

  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly date = computed(() => {
    const at = this.at();
    return at instanceof Date ? at : new Date(at);
  });

  protected readonly iso = computed(() => this.date().toISOString());
  protected readonly title = computed(() => fullTime(this.date(), this.zone));
  protected readonly text = computed(() => {
    const now = this.clock.now();
    if (this.phrase()) return timePhrase(this.date(), now, this.zone);
    const relative = this.relative();
    const rel = relativeTime(this.date(), now);
    if (relative === 'only') return rel;
    const abs = absoluteTime(this.date(), now, this.zone);
    return relative ? `${abs} (${rel})` : abs;
  });
}
