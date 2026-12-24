import {Component} from '@angular/core';
import {RouterLink} from '@angular/router';
import {PageHead} from '../../ui/page-head';

/** A console address that names no page. */
@Component({
  selector: 'bt-not-found-page',
  imports: [PageHead, RouterLink],
  template: `
    <bt-page-head heading="Page not found" answer="No console page has this address." [live]="false" />
    <section class="empty" aria-labelledby="nf-where">
      <h2 id="nf-where">Where to go from here</h2>
      <p>The link may be old, or the page moved. The board shows who works on what now.</p>
      <div class="page-actions"><a class="btn" routerLink="/inbox">Open your inbox</a></div>
    </section>
  `,
})
export class NotFoundPage {}
