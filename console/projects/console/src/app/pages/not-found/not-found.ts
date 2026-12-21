import {Component} from '@angular/core';
import {RouterLink} from '@angular/router';
import {Empty} from 'baton-ui';
import {PageHead} from '../../ui/page-head';

/** A console address that names no page. */
@Component({
  selector: 'bt-not-found-page',
  imports: [Empty, PageHead, RouterLink],
  template: `
    <bt-page-head heading="Page not found" answer="No console page has this address." [live]="false" />
    <div class="panel">
      <bt-empty heading="Where to go from here">
        <p>The link may be old, or the page moved. The board shows who works on what now.</p>
        <a class="btn" routerLink="/board">Open the board</a>
      </bt-empty>
    </div>
  `,
})
export class NotFoundPage {}
