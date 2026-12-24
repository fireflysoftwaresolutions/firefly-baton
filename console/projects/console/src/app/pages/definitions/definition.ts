import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Clock, Command, Icon, PageHeader, READER_TIME_ZONE, Skeleton, StateChip, Tip, Toasts, type ItemType, type Playbook, type SchemaVersion, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {templateWords, type TemplateWords} from '../../ui/add-item/add-item-model';
import {DefinitionTabs} from './definition-tabs';
import {playbookSteps, refParts, typeFacts, versionRows, type StepRow} from './definitions-model';

type Shown =
  | {readonly kind: 'type'; readonly type: ItemType; readonly words: TemplateWords | null; readonly procedure: string; readonly versions: readonly SchemaVersion[] | null}
  | {readonly kind: 'playbook'; readonly playbook: Playbook; readonly steps: readonly StepRow[]; readonly serves: string | null; readonly versions: readonly SchemaVersion[] | null};

/**
 * One work item type or one playbook (console.md, a type's page): what it asks for, in the template's order, or its
 * steps with who does each and where each outcome leads; and its versions, newest first, a withdrawn one with its
 * fix. An admin publishes a new version of a type or of the organization's playbooks; a maintainer, of her project's
 * playbooks (AC-271).
 */
@Component({
  selector: 'bt-definition-page',
  imports: [Banner, Command, DefinitionTabs, Icon, PageHeader, RouterLink, Skeleton, StateChip, Tip],
  styleUrl: '../../../../../baton-ui/src/styles/screens/definitions.css',
  template: `
    <header bt-page-header [heading]="heading()" [trail]="orgTrail()" [context]="context()" [busy]="!shown() && !failure()"></header>
    <bt-definition-tabs [current]="kind() === 'type' ? 'types' : 'playbooks'" />
    @if (publishLink(); as link) {
      <div class="toolbar def-actions"><a class="btn" [routerLink]="link"><bt-icon name="file-pen-line" />Publish a new version…</a></div>
    }
    @if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="failure.status === 404 ? 'No such ' + (kind() === 'type' ? 'type' : 'playbook') : 'baton could not load it'">
        {{ failure.status === 404 ? 'It may have another name, or the address is wrong.' : 'Types and playbooks in use keep working. Try again in a moment.' }}
        <a actions class="btn" [routerLink]="kind() === 'type' ? '/org/work-types' : '/org/work-types/playbooks'">{{ kind() === 'type' ? 'All work item types' : 'All playbooks' }}</a>
      </bt-banner>
    } @else if (!shown()) {
      <div class="grid item-grid" btSkeleton>
        <section class="card span-8"><header><div class="t"><h2 class="title">What it asks for</h2><p class="meta">baton:item-type/a-kind@1</p></div></header><p>Done needs what its template asks for</p></section>
        <section class="card span-4"><header><div class="t"><h2 class="title">Versions</h2></div></header><p>Version 1</p></section>
      </div>
    } @else {
      <div class="grid item-grid">
        @switch (shown()!.kind) {
          @case ('type') {
            @if (asType(); as shown) {
              <section class="card span-8" aria-labelledby="def-t">
                <header>
                  <div class="t"><h2 class="title" id="def-t">What it asks for</h2><p class="meta key">{{ shown.type.template }}</p></div>
                  <button type="button" class="btn quiet icon reveal" [attr.aria-label]="'Copy the reference ' + shown.type.template" btTip="Copy the reference" (click)="copyRef(shown.type.template)"><bt-icon name="copy" /></button>
                </header>
                <dl class="facts">
                  @for (fact of facts(); track fact.label) {
                    <dt>{{ fact.label }}</dt>
                    <dd>{{ fact.value }}</dd>
                  }
                </dl>
                <footer><span class="meta">The prefix <span class="key">{{ shown.type.prefix }}</span> is fixed: item ids keep it forever.</span></footer>
              </section>
            }
          }
          @case ('playbook') {
            @if (asPlaybook(); as shown) {
              <section class="card list span-8" aria-labelledby="def-t">
                <header>
                  <div class="t"><h2 class="title" id="def-t">Steps</h2><p class="meta key">{{ shown.playbook.summary.ref }}</p></div>
                  <button type="button" class="btn quiet icon reveal" [attr.aria-label]="'Copy the reference ' + shown.playbook.summary.ref" btTip="Copy the reference" (click)="copyRef(shown.playbook.summary.ref)"><bt-icon name="copy" /></button>
                </header>
                @if (description()) {
                  <p class="lead">{{ description() }}</p>
                }
                <ol class="row-list lined steps-list">
                  @for (step of shown.steps; track step.number) {
                    <li class="row-item">
                      <span class="cell"><span class="n" aria-hidden="true">{{ step.number }}</span><span class="strong">{{ step.name }}</span></span>
                      <span class="cell quiet" data-label="Who"><span class="trunc">{{ step.who }}</span></span>
                      <span class="cell quiet" data-label="Closes with"><span class="trunc">{{ step.closes }}</span></span>
                      @if (step.next) {
                        <span class="cell under-line quiet">{{ step.next }}</span>
                      }
                    </li>
                  }
                </ol>
                <footer><bt-command [command]="startCommand()" /></footer>
              </section>
            }
          }
        }
        <section class="card list span-4" aria-labelledby="ver-t">
          <header><div class="t"><h2 class="title" id="ver-t">Versions</h2></div></header>
          @if (versions(); as versions) {
            <ul class="row-list lined versions">
              @for (version of versions; track version.version) {
                <li class="row-item">
                  <span class="cell"><span class="trunc strong">{{ version.label }}</span></span>
                  <span class="cell">
                    @if (version.state === 'current') {
                      <bt-state-chip group="items" state="inProgress" label="Current" />
                    } @else if (version.state === 'withdrawn') {
                      <bt-state-chip group="results" state="superseded" label="Withdrawn" />
                    }
                  </span>
                  <span class="cell under-line quiet">{{ version.line }}</span>
                </li>
              }
            </ul>
          } @else {
            <p class="meta pad">Its versions could not load. The current one is version {{ currentVersion() }}.</p>
          }
        </section>
      </div>
    }
  `,
})
export class DefinitionPage {
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, link: '/org/people'}, {label: 'Work types', link: '/org/work-types'}]);
  /** Route data: a type or a playbook. */
  readonly kind = input<'type' | 'playbook'>('type');
  /** Route parameters: a type's key, or a playbook's namespace and name. */
  readonly key = input<string | undefined>(undefined);
  readonly namespace = input<string | undefined>(undefined);
  readonly name = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly projects = inject(Projects);
  protected readonly shown = signal<Shown | null>(null);
  protected readonly failure = signal<ApiError | null>(null);

  private readonly organization = computed(() => this.session.me()?.organization.name ?? 'Your organization');
  protected readonly asType = computed(() => {
    const shown = this.shown();
    return shown?.kind === 'type' ? shown : null;
  });
  protected readonly asPlaybook = computed(() => {
    const shown = this.shown();
    return shown?.kind === 'playbook' ? shown : null;
  });
  /** The command that starts the playbook, which needs a project: the playbook's own, else where the reader works. */
  protected readonly startCommand = computed(() => {
    const summary = this.asPlaybook()?.playbook.summary;
    if (!summary) return '';
    const own = summary.project ? this.projects.all().find((project) => project.id === summary.project)?.key : null;
    return `baton playbook start ${summary.name} --project ${own ?? this.projects.lastProjectKey() ?? '<project>'}`;
  });
  /** Where Publish a new version opens the editor, for a reader who may publish this definition; null otherwise. */
  protected readonly publishLink = computed(() => {
    const shown = this.shown();
    if (!shown) return null;
    if (shown.kind === 'type') return this.session.isAdmin() ? ['/org/work-types', shown.type.key, 'publish'] : null;
    const summary = shown.playbook.summary;
    if (summary.namespace !== 'org') return null;
    const project = summary.project ? this.projects.all().find((one) => one.id === summary.project) : null;
    const may = this.session.isAdmin() || project?.your_role === 'maintainer';
    return may ? ['/org/work-types/playbooks', summary.namespace, summary.name, 'publish'] : null;
  });
  protected readonly heading = computed(() => {
    const shown = this.shown();
    if (!shown) return this.kind() === 'type' ? 'Work item type' : 'Playbook';
    return shown.kind === 'type' ? shown.type.name : shown.playbook.summary.title;
  });
  protected readonly currentVersion = computed(() => {
    const shown = this.shown();
    return shown?.kind === 'type' ? shown.type.version : (shown?.playbook.summary.version ?? 1);
  });
  protected readonly versions = computed(() => {
    const shown = this.shown();
    return shown?.versions ? versionRows(shown.versions, this.currentVersion(), this.clock.now(), this.zone) : null;
  });
  protected readonly context = computed(() => {
    const shown = this.shown();
    if (this.failure()) return this.failure()!.status === 404 ? 'Not found' : 'It could not load';
    if (!shown) return 'Loading…';
    const withdrawn = (shown.versions ?? []).filter((one) => one.withdrawn_at).map((one) => one.version);
    const note = withdrawn.length ? `; version ${withdrawn.join(' and ')} ${withdrawn.length === 1 ? 'is' : 'are'} withdrawn` : '';
    if (shown.kind === 'type') {
      const type = shown.type;
      return `${type.built_in ? 'A built-in type' : `${this.organization()}’s type`}, prefix ${type.prefix}, version ${type.version}${type.hidden ? '; hidden: not offered for new items' : ''}${note}`;
    }
    const steps = shown.steps.length;
    const optional = shown.steps.filter((step) => step.optional).length;
    return `${steps} ${steps === 1 ? 'step' : 'steps'}${optional ? `, ${optional} of them optional` : ''}${shown.serves ? `, for ${shown.serves.toLowerCase()} items` : ''}${note}`;
  });
  protected readonly facts = computed(() => {
    const shown = this.asType();
    return shown ? typeFacts(shown.type, shown.words, shown.procedure) : [];
  });
  protected readonly description = computed(() => {
    const document = this.asPlaybook()?.playbook.document;
    const text = typeof document?.['description'] === 'string' ? document['description'] : '';
    return text.replace(/\s*\((?:R\d+(?:\.\d+)*(?:,\s*)?)+\)/g, '').trim();
  });

  constructor() {
    effect(() => {
      const kind = this.kind();
      const key = this.key();
      const namespace = this.namespace();
      const name = this.name();
      untracked(() => void this.load(kind, key, namespace, name));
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

  private async load(kind: 'type' | 'playbook', key?: string, namespace?: string, name?: string): Promise<void> {
    this.shown.set(null);
    this.failure.set(null);
    try {
      this.shown.set(kind === 'type' ? await this.readType(key ?? '') : await this.readPlaybook(namespace === 'org' ? 'org' : 'baton', name ?? ''));
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  private versionsOf(kind: 'item-type' | 'playbook', ref: string): Promise<readonly SchemaVersion[] | null> {
    const parts = refParts(ref);
    if (!parts) return Promise.resolve(null);
    return firstValueFrom(this.api.get('/v1/schemas/{kind}/{name}/versions', {path: {kind, name: parts.name}, query: {namespace: parts.namespace, limit: 50}}))
      .then((page) => page.items)
      .catch(() => null);
  }

  private async readType(key: string): Promise<Shown> {
    const type = await firstValueFrom(this.api.get('/v1/item-types/{typeKey}', {path: {typeKey: key}}));
    const template = refParts(type.template);
    const procedure = refParts(type.procedure);
    const [words, versions, playbook] = await Promise.all([
      template
        ? firstValueFrom(this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: 'item-type', name: template.name, version: template.version}, query: {namespace: template.namespace}}))
            .then((version) => templateWords(version.document))
            .catch(() => null)
        : Promise.resolve(null),
      this.versionsOf('item-type', type.template),
      procedure ? firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace: procedure.namespace, name: procedure.name}})).catch(() => null) : Promise.resolve(null),
    ]);
    return {kind: 'type', type, words, procedure: playbook?.summary.title ?? (procedure?.name === 'single-step' ? 'One step' : (procedure?.name ?? 'One step')), versions};
  }

  private async readPlaybook(namespace: 'baton' | 'org', name: string): Promise<Shown> {
    const playbook = await firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace, name}}));
    const [versions, serves] = await Promise.all([
      this.versionsOf('playbook', playbook.summary.ref),
      playbook.summary.item_type
        ? firstValueFrom(this.api.get('/v1/item-types/{typeKey}', {path: {typeKey: playbook.summary.item_type}}))
            .then((type) => type.name)
            .catch(() => playbook.summary.item_type)
        : Promise.resolve(null),
    ]);
    return {kind: 'playbook', playbook, steps: playbookSteps(playbook.document), serves, versions};
  }
}
