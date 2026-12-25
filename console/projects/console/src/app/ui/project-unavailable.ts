import {Component, inject, input} from '@angular/core';
import {CopyDetails, Banner} from 'baton-ui';
import {Projects} from '../core/projects';

/**
 * In place of a module's content when its project address cannot be used: the key names no project the reader can
 * see (a typo, a rename, a team-only project), or the project list itself did not load. The module sends no read.
 */
@Component({
  selector: 'bt-project-unavailable',
  imports: [CopyDetails, Banner],
  template: `
    <div class="unavailable">
      @if (state() === 'failed') {
        <bt-banner tone="danger" live="alert" heading="baton could not load your projects">
          So this page cannot tell whether {{ name() }} is one you can see. Your agents keep working.
          <button actions type="button" class="btn" (click)="retry()">Try again</button>
          <bt-copy-details actions [failure]="projects.error()" />
        </bt-banner>
      } @else {
        <section class="empty" aria-labelledby="unavailable-title">
          <h2 id="unavailable-title">This project is not one you can see</h2>
          <p>The link may name another organization’s project, one that was renamed, or one only its team sees. Projects you can see are in the place menu at the top of the sidebar.</p>
        </section>
      }
    </div>
  `,
})
export class ProjectUnavailable {
  readonly state = input.required<'missing' | 'failed'>();
  readonly name = input.required<string>();
  protected readonly projects = inject(Projects);

  protected retry(): void {
    void this.projects.load(true);
  }
}
