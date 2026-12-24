import {Component, ElementRef, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Clock, Icon, PageHeader, READER_TIME_ZONE, Rows, Skeleton, Tip, Toasts, type ItemType, type PlaybookSummary, type SchemaVersion, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {DefinitionTabs} from './definition-tabs';
import {
  doneNeeds,
  fromWords,
  isPayloadSchema,
  kindWords,
  noRegistryMatch,
  playbooksContext,
  playbooksInOrder,
  registryContext,
  registryFrom,
  registryInOrder,
  registryKinds,
  registryVersionWords,
  typeIcon,
  typesContext,
  typesInOrder,
  type RegistryKind,
} from './definitions-model';

/**
 * Types and playbooks (console.md, R16.14): which kinds of work and which procedures the organization has, and what
 * each needs before done, and the Registry: every document of every kind, for the people who read schemas (R48.3).
 * Read only: publishing a new version waits for the editor (D187).
 */
@Component({
  selector: 'bt-definitions-page',
  imports: [Banner, DefinitionTabs, Icon, PageHeader, RouterLink, Rows, Skeleton, Tip],
  templateUrl: './definitions.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/definitions.css',
})
export class DefinitionsPage {
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, icon: 'building-2'}]);
  /** Route data: the tab. */
  readonly tab = input<'types' | 'playbooks' | 'registry'>('types');

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  private readonly toasts = inject(Toasts);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  protected readonly types = signal<readonly ItemType[] | null>(null);
  protected readonly playbooks = signal<readonly PlaybookSummary[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  /** The registry's documents as listSchemas answers them: the newest version of each, or every version. */
  protected readonly registry = signal<readonly SchemaVersion[] | null>(null);
  protected readonly latestOnly = signal(true);
  /** True while the other list loads: the one shown stays, so the filters and the reader's focus stay put. */
  protected readonly registryBusy = signal(false);
  /** The registry's own first read failed: its tab says so and its Retry reads it again. */
  protected readonly registryFailure = signal<ApiError | null>(null);
  /** A change of Only the latest version could not load: the list shown stays, and this says so. */
  protected readonly registryNotice = signal<string | null>(null);
  private readonly latestBox = viewChild<ElementRef<HTMLInputElement>>('latestBox');
  /** Each read of the registry's number: only the last one's answer or failure counts. */
  private registryRequest = 0;
  /** The choice the list shown answers: a refused read sets the box back to it, so the box and the list agree. */
  private shownLatest = true;
  protected readonly kindFilter = signal<RegistryKind | null>(null);
  protected readonly fromFilter = signal<'baton' | 'org' | null>(null);

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'Your organization');
  protected readonly loaded = computed(() => (this.tab() === 'types' ? this.types() : this.tab() === 'playbooks' ? this.playbooks() : this.registry()) !== null);
  protected readonly context = computed(() => {
    // The Registry answers for its own read, whatever the types and playbooks did.
    if (this.tab() === 'registry') {
      const registry = this.registry();
      if (registry) return registryContext(registry, this.organization());
      return this.registryFailure() ? 'The registry could not load' : 'Loading the registry…';
    }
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
  /** The kinds the registry has, for the Kind filter, in its reading order. */
  protected readonly registryKinds = computed(() => registryKinds(this.registry() ?? []));
  /** The rows the filters keep, in the registry's reading order. */
  protected readonly registryRows = computed(() => {
    const kind = this.kindFilter();
    const from = this.fromFilter();
    return registryInOrder(this.registry() ?? []).filter((one) => (!kind || one.kind === kind) && (!from || one.namespace === from));
  });
  protected readonly registryEmpty = computed(() => noRegistryMatch(this.kindFilter(), this.fromFilter(), this.organization()));
  /** baton's payload schemas are in view: they change only with a release. */
  protected readonly payloadsShown = computed(() => this.registryRows().some((one) => isPayloadSchema(one.kind)));
  protected readonly kindWords = kindWords;
  protected readonly registryFrom = (version: SchemaVersion) => registryFrom(version, this.organization(), (id) => this.projects.byId(id)?.name ?? null);
  protected readonly versionWords = (version: SchemaVersion) => registryVersionWords(version, this.clock.now(), this.zone);

  constructor() {
    effect(() => {
      this.tab();
      untracked(() => void this.load());
    });
    effect(() => {
      // The Registry loads on its tab; Only the latest version reads it again (toggleLatest).
      if (this.tab() === 'registry') untracked(() => void this.loadRegistry(this.latestOnly()));
    });
  }

  /** Copies a registry reference: agents and the CLI name versions that way. */
  protected async copyRef(ref: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(ref);
      this.toasts.show(`Copied ${ref}.`);
    } catch {
      this.toasts.show(`Copying did not work here. The reference is ${ref}.`);
    }
  }

  /** Retry reads what failed: the registry on its tab, the types and playbooks on theirs. */
  protected retry(): void {
    if (this.tab() === 'registry') void this.loadRegistry(this.latestOnly());
    else void this.load();
  }

  /** Only the latest version, or every version: the list shown stays until the other one loads. */
  protected toggleLatest(latest: boolean): void {
    this.latestOnly.set(latest);
    void this.loadRegistry(latest);
  }

  /** Every page of listSchemas: the registry holds a bounded set of documents, so the page counts them all. */
  private async loadRegistry(latest: boolean): Promise<void> {
    const request = ++this.registryRequest;
    this.registryBusy.set(true);
    this.registryNotice.set(null);
    try {
      const all: SchemaVersion[] = [];
      let cursor: string | null = null;
      do {
        const page: {items: SchemaVersion[]; next_cursor: string | null} = await firstValueFrom(
          this.api.get('/v1/schemas', {query: cursor ? {latest, limit: 500, cursor} : {latest, limit: 500}}),
        );
        all.push(...page.items);
        cursor = page.next_cursor;
      } while (cursor);
      // An answer to an earlier request never replaces the list of the last one, even when it asked the same thing.
      if (request === this.registryRequest) {
        this.registry.set(all);
        this.shownLatest = latest;
        this.registryFailure.set(null);
      }
    } catch (error) {
      if (request !== this.registryRequest) return;
      if (this.registry()) {
        // The list shown stays, and the box goes back to the choice it answers, which an earlier dropped read did not
        // change; the list is no longer busy.
        this.latestOnly.set(this.shownLatest);
        this.registryBusy.set(false);
        // The box may not have rendered the reader's click yet, so its binding sees no change: set it back too.
        const box = this.latestBox()?.nativeElement;
        if (box) box.checked = this.shownLatest;
        this.registryNotice.set(latest ? 'baton could not load the latest versions' : 'baton could not load every version');
      } else {
        this.registryFailure.set(toApiError(error));
      }
    } finally {
      if (request === this.registryRequest) this.registryBusy.set(false);
    }
  }

  /** Both lists load, so each tab names its count. */
  protected async load(): Promise<void> {
    this.failure.set(null);
    try {
      const [types, playbooks] = await Promise.all([firstValueFrom(this.api.get('/v1/item-types', {})), firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}))]);
      this.types.set(typesInOrder(types));
      this.playbooks.set(playbooksInOrder(playbooks.items));
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }
}
