import {Component, Injector, afterNextRender, computed, effect, inject, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Banner, ClaimPill, Command, Icon, PageHeader, ReasonDialog, Rows, Sheet, Skeleton, Time, Toasts, problemSentence, type Claim, type IconName, type SourceBinding} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ProjectPageBase} from './project-tabs';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {SettingsTabs} from './settings-tabs';
import {claimInSource, claimedNowWords, sourceKindWords, sourcesContext} from './tabs-model';

const KIND_ICON: Record<string, IconName> = {documents: 'library-big', corpus: 'book-marked', dataset: 'database', folder: 'folder-sync', git: 'folder-git-2', uri: 'link'};

const KINDS = [
  {kind: 'documents', label: 'A document library', explain: 'SharePoint, Google Drive or Box: sections of its documents can be claimed', address: 'https://acme.sharepoint.com/sites/pricing', ask: 'the Pricing library'},
  {kind: 'folder', label: 'A folder on your devices', explain: 'baton watch records each save, on every device that watches it', address: 'urn:baton:folder:pricing-share', name: 'Pricing share', ask: 'the Pricing share folder'},
  {kind: 'dataset', label: 'A dataset', explain: 'Its tables and partitions can be claimed, and each version is kept', address: 'bigquery://acme-analytics/sales', ask: 'the sales dataset'},
  {kind: 'corpus', label: 'A research corpus', explain: 'Questions and topics can be claimed; findings cite its entries', address: 'urn:baton:corpus:eu-fee-benchmarks', name: 'EU fee benchmarks', ask: 'the EU fee benchmarks corpus'},
  {kind: 'git', label: 'A repository', explain: 'Paths and branches can be claimed by coding agents', address: 'https://github.com/acme/fee-engine', ask: 'the fee engine repository'},
] as const;

/**
 * Where a project's work lives (console.md, Project pages): each source with its kind and what in it is claimed
 * now. A source opens its sheet; Add a source says how to bind one, by kind, with the command to copy or the
 * sentence to ask an agent (R58.10).
 */
@Component({
  selector: 'bt-project-sources',
  imports: [CopyDetails, Banner, ClaimPill, Command, Icon, PageHeader, ProjectUnavailable, SettingsTabs, ReasonDialog, RouterLink, Rows, Sheet, Skeleton, Time],
  styleUrl: '../../../../../baton-ui/src/styles/screens/projects.css',
  template: `
    <header bt-page-header heading="Project settings" [trail]="trail()" [context]="context()" [busy]="!unavailable() && !bindings() && !failure()">
      @if (maintainer() && !archived() && bindings()) {
        <button class="btn primary" type="button" (click)="adding.set(true)">Add a source</button>
      }
    </header>
    @if (!unavailable()) {
      <bt-settings-tabs [project]="key()" current="sources" />
    }

    @if (unavailable(); as gone) {
      <bt-project-unavailable [state]="gone" [name]="name()" />
    } @else if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="'baton could not load the sources of ' + name()">
        Nothing changed. Try again in a moment.
        <button actions type="button" class="btn" (click)="reload()">Try again</button>
        <bt-copy-details actions [failure]="failure" />
      </bt-banner>
    } @else if (bindings(); as bindings) {
      @if (bindings.length) {
        <section class="card list sources-list" aria-label="Sources">
          <div class="row-head" aria-hidden="true"><span>Source</span><span>Kind</span><span>Claimed now</span><span class="end">Added</span></div>
          <div class="row-list lined" btRows>
            @for (binding of bindings; track binding.id) {
              <div class="row-item" [class.is-selected]="open()?.id === binding.id">
                <span class="cell"><bt-icon [name]="icon(binding)" /><button class="row-link" type="button" (click)="open.set(binding)"><span [class.key]="binding.source.kind === 'git' || binding.source.kind === 'dataset'">{{ binding.source.display_url }}</span></button></span>
                <span class="cell quiet" data-label="Kind"><span class="trunc">{{ kind(binding) }}</span></span>
                <span class="cell" data-label="Claimed now" [class.quiet]="claimed(binding) === 'Nothing'"><span class="trunc">{{ claimed(binding) }}</span></span>
                <span class="cell end" data-label="Added">
                  @if (binding.created_at) {
                    <bt-time [at]="binding.created_at" />
                  } @else {
                    <span class="trunc">Before the import</span>
                  }
                </span>
              </div>
            }
          </div>
        </section>
      } @else {
        <section class="empty" aria-labelledby="src-none">
          <h2 id="src-none">Add where the work lives</h2>
          <p>A source is a place people and agents work in: a document library, a folder on your devices, a dataset, a research corpus or a repository. Once it is here, its parts can be claimed, so two people or agents never collide in one section or table.</p>
          @if (maintainer() && !archived()) {
            <div class="page-actions"><button class="btn" type="button" (click)="adding.set(true)">Add a source</button></div>
          }
        </section>
      }
    } @else {
      <section class="card list sources-list" btSkeleton aria-label="Loading the sources">
        <div class="row-list lined">
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="trunc">A source</span></span><span class="cell"><span class="trunc">A kind</span></span><span class="cell"><span class="trunc">Nothing</span></span><span class="cell"><span class="trunc">10:41</span></span></div>
          }
        </div>
      </section>
    }

    <bt-sheet [open]="!!open()" (closed)="open.set(null)">
      @if (open(); as binding) {
        <span sheet-mark class="kind-tile" aria-hidden="true"><bt-icon [name]="icon(binding)" /></span>
      }
      <span sheet-title>{{ open()?.source?.display_url ?? 'Source' }}</span>
      @if (open(); as binding) {
        <p sheet-context class="context">{{ kind(binding) }}</p>
      }
      @if (open(); as binding) {
        <section aria-labelledby="src-where">
          <h3 id="src-where">Where</h3>
          <dl class="facts">
            <dt>Address</dt>
            <dd><span class="key">{{ binding.source.normalized_url }}{{ binding.path_prefix ? '/' + binding.path_prefix : '' }}</span></dd>
            @if (binding.source.kind === 'documents') {
              <dt>Claims</dt>
              <dd>Advisory: an edit made in Word is not stopped</dd>
            }
          </dl>
        </section>
        <section aria-labelledby="src-claimed">
          <h3 id="src-claimed">Claimed now</h3>
          @if (claimsOf(binding); as held) {
            @if (held.length) {
              <div class="chips">
                @for (claim of held; track claim.id) {
                  <bt-claim-pill [claim]="claim" />
                }
              </div>
            } @else {
              <p class="muted">Nothing in it is claimed now.</p>
            }
          }
        </section>
      }
      <a sheet-actions class="btn quiet" [routerLink]="link('live', 'in-use')">Open in In use</a>
      @if (maintainer() && !archived() && open()) {
        <button sheet-actions class="btn" type="button" (click)="askRemove(open()!)">Remove…</button>
      }
    </bt-sheet>

    <bt-sheet [open]="adding()" (closed)="adding.set(false)">
      <span sheet-title>Add a source</span>
      <fieldset class="choice">
        <legend>What kind of place is it?</legend>
        @for (one of kinds; track one.kind) {
          <label class="opt"><input type="radio" name="source-kind" [checked]="one.kind === chosen()" (change)="chosen.set(one.kind)" /><span>{{ one.label }}</span><span class="explain">{{ one.explain }}</span></label>
        }
      </fieldset>
      <section aria-labelledby="src-run">
        <h3 id="src-run">Then run this where you can reach it</h3>
        <bt-command [command]="bindCommand()" />
        <p class="meta">It appears here once baton can read it. Or ask your agent: “Add {{ chosenKind().ask }} to {{ name() }}.”</p>
      </section>
    </bt-sheet>

    @if (removing(); as binding) {
      <bt-reason-dialog
        #remove
        [heading]="'Remove ' + binding.source.display_url + ' from ' + name() + '?'"
        [reasonMin]="0"
        safeLabel="Keep the source"
        actionLabel="Remove the source"
        tone="danger"
        [busy]="busy()"
        [error]="removeError()"
        (confirmed)="removeSource(binding)"
        (closed)="removing.set(null)"
      >
        <ul class="consequences">
          <li>Its claims in {{ name() }} end, and their holders are told.</li>
          <li>Its history stays in the journal.</li>
        </ul>
      </bt-reason-dialog>
    }
  `,
})
export class ProjectSourcesPage extends ProjectPageBase {
  private readonly api = inject(BatonApi);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  protected readonly bindings = signal<readonly SourceBinding[] | null>(null);
  private readonly claims = signal<readonly Claim[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly open = signal<SourceBinding | null>(null);
  protected readonly adding = signal(false);
  protected readonly chosen = signal<(typeof KINDS)[number]['kind']>('documents');
  protected readonly removing = signal<SourceBinding | null>(null);
  protected readonly busy = signal(false);
  protected readonly removeError = signal<string | null>(null);
  private readonly removeDialog = viewChild<ReasonDialog>('remove');
  protected readonly kinds = KINDS;

  protected readonly chosenKind = computed(() => KINDS.find((one) => one.kind === this.chosen()) ?? KINDS[0]);
  /** baton source bind as the CLI takes it: the address, its --kind, a folder's or corpus's --name, then the project. */
  protected readonly bindCommand = computed(() => {
    const kind: {readonly address: string; readonly name?: string} = this.chosenKind();
    const name = kind.name ? ['--name', `"${kind.name}"`] : [];
    return ['baton source bind', kind.address, '--kind', this.chosen(), ...name, '--project', this.key()].join(' ');
  });
  /** Claimed parts in all the sources: one per claimed resource. */
  private readonly claimedParts = computed(() => (this.bindings() ?? []).reduce((sum, binding) => sum + new Set(this.claimsOf(binding).map((claim) => JSON.stringify(claim.resource))).size, 0));
  protected readonly context = computed(() => {
    const gone = this.unavailableContext();
    if (gone) return gone;
    if (this.failure()) return 'The sources could not load';
    const bindings = this.bindings();
    return bindings ? sourcesContext(bindings.length, this.claimedParts()) : 'Loading the sources…';
  });

  constructor() {
    super();
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project.id));
    });
  }

  protected reload(): void {
    const project = this.record();
    if (project) void this.load(project.id);
  }

  private async load(projectId: string): Promise<void> {
    this.failure.set(null);
    try {
      const [bindings, claims] = await Promise.all([
        firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId}})),
        firstValueFrom(this.api.get('/v1/claims', {query: {project: projectId, state: 'granted', limit: 200}}))
          .then((page) => page.items)
          .catch(() => [] as Claim[]),
      ]);
      this.bindings.set(bindings);
      this.claims.set(claims);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected icon(binding: SourceBinding): IconName {
    return KIND_ICON[binding.source.kind] ?? 'link';
  }

  protected kind(binding: SourceBinding): string {
    return sourceKindWords(binding.source);
  }

  protected claimsOf(binding: SourceBinding): Claim[] {
    return this.claims().filter((claim) => claim.state === 'granted' && claimInSource(claim, binding.source));
  }

  protected claimed(binding: SourceBinding): string {
    return claimedNowWords(this.claims(), binding.source);
  }

  protected askRemove(binding: SourceBinding): void {
    this.removeError.set(null);
    this.removing.set(binding);
    afterNextRender(() => this.removeDialog()?.open(), {injector: this.injector});
  }

  protected async removeSource(binding: SourceBinding): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.busy.set(true);
    try {
      await firstValueFrom(this.api.delete('/v1/projects/{projectId}/sources/{bindingId}', {path: {projectId: project.id, bindingId: binding.id}, idempotencyKey: newIdempotencyKey()}));
      this.removeDialog()?.close();
      this.open.set(null);
      this.toasts.show(`Removed ${binding.source.display_url}. Its history stays.`);
      this.reload();
    } catch (error) {
      const failure = toApiError(error);
      this.removeError.set(failure.problem ? problemSentence(failure.problem, {project: this.name()}) : 'baton did not answer, so nothing changed. Try again in a moment.');
    } finally {
      this.busy.set(false);
    }
  }
}
