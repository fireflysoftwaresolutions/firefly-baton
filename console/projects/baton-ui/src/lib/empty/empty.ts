import {Component, input} from '@angular/core';

/**
 * The panel under an empty answer, titled by the next step ("How sessions get here"), with one sentence on when
 * the view fills and the next step as a command or a link. No illustration.
 */
@Component({
  selector: 'bt-empty',
  template: `
    <section class="empty" [attr.aria-labelledby]="headingId">
      <h2 [id]="headingId">{{ heading() }}</h2>
      <ng-content />
    </section>
  `,
  styles: `
    .empty {
      padding: var(--space-12) var(--space-6);
      display: grid;
      gap: var(--space-3);
      justify-items: start;
      max-width: 64ch;
    }
    h2 {
      font: var(--type-title-md);
    }
    :host ::ng-deep .empty > p {
      color: var(--muted);
    }
    @media (max-width: 759.98px) {
      .empty {
        padding: var(--space-8) var(--space-4);
      }
    }
  `,
})
export class Empty {
  private static next = 0;
  readonly heading = input.required<string>();
  protected readonly headingId = `bt-empty-${Empty.next++}`;
}
