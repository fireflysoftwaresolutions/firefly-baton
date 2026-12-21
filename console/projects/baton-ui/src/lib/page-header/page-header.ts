import {ChangeDetectionStrategy, Component, input} from '@angular/core';

/**
 * The page header (DESIGN.md): a short title, once per page; at most one line of context in muted body text, cut
 * rather than wrapped; and the page's controls on the right, first those that change the view, then at most one
 * primary button. Put the controls inside the element; `[context]` content replaces the context text.
 *
 * `<header bt-page-header heading="Board" context="4 people and 5 agent sessions in EU fee launch">…</header>`
 */
@Component({
  selector: 'header[bt-page-header]',
  template: `
    <div class="titles">
      <h1 [id]="headingId()" tabindex="-1">{{ heading() }}</h1>
      @if (context()) {
        <p class="context" [attr.role]="busy() ? 'status' : null">{{ context() }}</p>
      }
      <ng-content select="[context]" />
    </div>
    <div class="page-actions"><ng-content /></div>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {class: 'page-head'},
})
export class PageHeader {
  readonly heading = input.required<string>();
  readonly context = input<string | null>(null);
  /** While the page loads: the context line is a polite status ("Loading the board…"). */
  readonly busy = input(false);
  readonly headingId = input('page-title');
}
