import {ChangeDetectionStrategy, Component, ViewEncapsulation} from '@angular/core';
import {Skeleton} from '../skeleton/skeleton';

/**
 * The Run view while the run loads (docs/design/run-view.md, States): the status line, the fold row and three step
 * rows at their real height in the skeleton tone, busy and inert, so nothing moves when the run arrives. The page
 * says "Loading the run…" in its polite status.
 */
@Component({
  selector: 'bt-run-view-skeleton',
  imports: [Skeleton],
  changeDetection: ChangeDetectionStrategy.OnPush,
  encapsulation: ViewEncapsulation.None,
  styleUrl: './run-view.css',
  template: `
    <div class="run-view" btSkeleton>
      <h2 class="vh">Run</h2>
      <div class="run-status">
        <p class="status-line"><span class="chip">Running</span><span class="trunc">3 of 6 steps done · 2 skipped</span><span class="trunc">Now 6. Fact check</span></p>
        <p class="run-facts"><span class="trunc">Follows its playbook · started on Dec 18</span></p>
      </div>
      <section class="card list run-steps">
        <header><div class="t"><h3 class="title">Steps</h3></div></header>
        <ol class="steps">
          <li class="fold"><div class="step-row fold-row"><span></span><span class="trunc">Steps 1 to 5 · 3 done, 2 skipped</span><span></span></div></li>
          @for (row of rows; track row) {
            <li class="step">
              <div class="step-row">
                <span></span><span class="n">{{ row }}</span><span class="name"><span class="trunc">A step of the run</span></span><span class="state"><span class="chip">Pending</span></span><span class="who"><span class="trunc">Someone · an agent</span></span><span class="fact"><span class="trunc">Starts later</span></span>
              </div>
            </li>
          }
        </ol>
      </section>
    </div>
  `,
})
export class RunViewSkeleton {
  protected readonly rows = [6, 7, 8];
}
