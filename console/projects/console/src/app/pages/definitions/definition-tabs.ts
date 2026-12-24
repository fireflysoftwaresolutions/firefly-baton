import {Component, input} from '@angular/core';
import {RouterLink} from '@angular/router';

/** The page tabs of Types and playbooks: links, the current one with aria-current, the lists with their counts once read. */
@Component({
  selector: 'bt-definition-tabs',
  imports: [RouterLink],
  template: `
    <nav class="tabs" aria-label="Types and playbooks">
      <a routerLink="/org/work-types" [attr.aria-current]="current() === 'types' ? 'page' : null">Work item types@if (types() !== null) {<span class="count">{{ types() }}</span>}</a>
      <a routerLink="/org/work-types/playbooks" [attr.aria-current]="current() === 'playbooks' ? 'page' : null">Playbooks@if (playbooks() !== null) {<span class="count">{{ playbooks() }}</span>}</a>
      <a routerLink="/org/work-types/registry" [attr.aria-current]="current() === 'registry' ? 'page' : null">Registry</a>
    </nav>
  `,
  styles: `
    :host {
      display: block;
    }
  `,
})
export class DefinitionTabs {
  readonly current = input.required<'types' | 'playbooks' | 'registry'>();
  readonly types = input<number | null>(null);
  readonly playbooks = input<number | null>(null);
}
