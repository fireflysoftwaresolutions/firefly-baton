import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Icon, PageHeader, Rows, Skeleton, type ItemType, type PlaybookSummary} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {DefinitionTabs} from './definition-tabs';
import {doneNeeds, fromWords, playbooksContext, typeIcon, typesContext} from './definitions-model';

/**
 * Types and playbooks (console.md, R16.14): which kinds of work and which procedures the organization has, and what
 * each needs before done. Read only: publishing a new version waits for the editor (D187).
 */
@Component({
  selector: 'bt-definitions-page',
  imports: [Banner, DefinitionTabs, Icon, PageHeader, RouterLink, Rows, Skeleton],
  templateUrl: './definitions.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/definitions.css',
})
export class DefinitionsPage {
  /** Route data: the tab. */
  readonly tab = input<'types' | 'playbooks'>('types');

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  protected readonly types = signal<readonly ItemType[] | null>(null);
  protected readonly playbooks = signal<readonly PlaybookSummary[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'Your organization');
  protected readonly loaded = computed(() => (this.tab() === 'types' ? this.types() : this.playbooks()) !== null);
  protected readonly context = computed(() => {
    if (this.failure() && !this.loaded()) return 'Types and playbooks could not load';
    if (this.tab() === 'types') {
      const types = this.types();
      return types ? typesContext(types, this.organization()) : 'Loading types and playbooks…';
    }
    const playbooks = this.playbooks();
    return playbooks ? playbooksContext(playbooks, this.organization()) : 'Loading types and playbooks…';
  });
  protected readonly typeName = computed(() => new Map((this.types() ?? []).map((type) => [type.key, type.name])));
  protected readonly doneNeeds = doneNeeds;
  protected readonly typeIcon = typeIcon;
  protected readonly from = (type: ItemType) => fromWords(type, this.organization());
  protected readonly playbookFrom = (playbook: PlaybookSummary) => (playbook.namespace === 'org' ? `${this.organization()}, version ${playbook.version}` : 'Built in');
  protected readonly serves = (playbook: PlaybookSummary) => (playbook.item_type ? (this.typeName().get(playbook.item_type) ?? playbook.item_type) : 'Any work');

  constructor() {
    effect(() => {
      this.tab();
      untracked(() => void this.load());
    });
  }

  /** Both lists load, so each tab names its count. */
  protected async load(): Promise<void> {
    this.failure.set(null);
    try {
      const [types, playbooks] = await Promise.all([firstValueFrom(this.api.get('/v1/item-types', {})), firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}))]);
      this.types.set(types);
      this.playbooks.set(playbooks.items);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }
}
