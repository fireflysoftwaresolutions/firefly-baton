import {Component, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Clock, Command, Icon, PageHeader, READER_TIME_ZONE, ReasonDialog, Skeleton, StateChip, Tip, Toasts, absoluteTime, possessive, problemSentence, problemSlug, type ItemType, type Playbook, type SchemaVersion, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {templateWords, type TemplateWords} from '../../ui/add-item/add-item-model';
import {DefinitionTabs} from './definition-tabs';
import {playbookSteps, refParts, typeFacts, versionRows, type StepRow} from './definitions-model';
import {withdrawItems, withdrawRuns} from './editor-model';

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
  imports: [Banner, Command, DefinitionTabs, Icon, PageHeader, ReasonDialog, RouterLink, Skeleton, StateChip, Tip],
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
                  @if (mayWithdraw() && version.state !== 'withdrawn' && isOrg(version.version)) {
                    @if (fixesFor(version.version).length) {
                      <span class="cell under-line"><button type="button" class="btn quiet small" [attr.aria-label]="'Withdraw version ' + version.version + '…'" (click)="openWithdraw(version.version)">Withdraw…</button></span>
                    } @else {
                      <span class="cell under-line quiet">To withdraw version {{ version.version }}, publish a fixed version first.</span>
                    }
                  }
                </li>
              }
            </ul>
          } @else {
            <p class="meta pad">Its versions could not load. The current one is version {{ currentVersion() }}.</p>
          }
        </section>
      </div>
    }
    <bt-reason-dialog
      [heading]="'Withdraw version ' + (withdrawing() ?? '') + ' of ' + heading() + '?'"
      reasonLabel="Reason (kept with the version)"
      [reasonMin]="10"
      [reasonMax]="500"
      shortMessage="Write at least 10 characters; the reason is kept with the version."
      [safeLabel]="'Keep version ' + (withdrawing() ?? '')"
      [actionLabel]="'Withdraw version ' + (withdrawing() ?? '')"
      tone="danger"
      busyLabel="Withdrawing…"
      [busy]="withdrawBusy()"
      [error]="withdrawError()"
      [notice]="withdrawNotice()"
      [needsStepUp]="withdrawNeedsStepUp()"
      [lastSignIn]="lastSignIn()"
      [provider]="session.meta()?.auth?.identity_provider_name ?? null"
      [stepUpWhy]="withdrawWhy()"
      (stepUp)="signInAgain()"
      (confirmed)="withdraw($event.reason)"
    >
      <div class="field">
        <label for="fixed-by">Fixed by</label>
        <span class="hint" id="fixed-by-hint">Only newer versions can replace it.</span>
        <select id="fixed-by" aria-describedby="fixed-by-hint" (change)="fixedBy.set(+$any($event.target).value)">
          @for (fix of fixesFor(withdrawing() ?? 0); track fix) {
            <option [value]="fix" [selected]="fix === fixedBy()">Version {{ fix }}</option>
          }
        </select>
      </div>
      <ul class="consequences">
        @for (line of withdrawLines(); track line) {
          <li>{{ line }}</li>
        }
      </ul>
    </bt-reason-dialog>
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
  protected readonly session = inject(ConsoleSession);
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
  /** Who may withdraw is who may publish (D82, D128): only the organization's own documents, never baton's. */
  protected readonly mayWithdraw = computed(() => !!this.publishLink());
  /** Only the organization's own versions can be withdrawn; a built-in version is baton's. */
  protected readonly isOrg = (version: number) => (this.shown()?.versions ?? []).some((one) => one.version === version && one.namespace === 'org');
  /** The version the Withdraw dialog is open for, the fix picked, and what stays on the version: items or runs. */
  protected readonly withdrawing = signal<number | null>(null);
  protected readonly fixedBy = signal<number | null>(null);
  private readonly staying = signal<{readonly ids: readonly string[]; readonly total: number | null} | null>(null);
  protected readonly withdrawBusy = signal(false);
  protected readonly withdrawError = signal<string | null>(null);
  private readonly withdrawDialog = viewChild(ReasonDialog);
  private withdrawKey = '';
  private readonly stepUp = inject(StepUp);
  protected readonly withdrawNotice = signal<string | null>(null);
  /** Withdrawing needs a sign-in under 15 minutes old (D116, D128): the admin's for the organization's documents, a maintainer's for her project's playbook. */
  private readonly projectKey = computed(() => {
    const id = this.asPlaybook()?.playbook.summary.project;
    const key = id ? this.projects.all().find((one) => one.id === id)?.key : null;
    return key ? (key.split('/').pop() ?? key) : null;
  });
  protected readonly withdrawNeedsStepUp = computed(() => (this.projectKey() ? !this.session.freshSignIn() : !this.session.freshForAdmin()));
  protected readonly withdrawWhy = computed(() => {
    const project = this.projectKey();
    return project ? `changes to ${possessive(project)} playbooks, which every new run in it follows` : `changes to ${possessive(this.organization())} definitions, which every new item and run follows`;
  });
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly withdrawLines = computed(() => {
    const version = this.withdrawing();
    const fixed = this.fixedBy();
    const staying = this.staying();
    if (!version || !fixed) return [];
    const kept = 'Nothing is deleted, and a withdrawal cannot be undone.';
    if (this.asPlaybook()) return [withdrawRuns(staying?.total ?? null, version, fixed), `Starts that name version ${version} are refused and told to use version ${fixed}.`, kept];
    return [`New items and writes that name version ${version} are refused and told to use version ${fixed}.`, withdrawItems(staying?.ids ?? [], staying?.total ?? null, version), kept];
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

  /** The newer versions that may fix `version`, newest first: published, and not withdrawn themselves. */
  protected fixesFor(version: number): number[] {
    return (this.shown()?.versions ?? [])
      .filter((one) => one.namespace === 'org' && one.version > version && !one.withdrawn_at)
      .map((one) => one.version)
      .sort((a, b) => b - a);
  }

  private versionRef(version: number): string | null {
    return (this.shown()?.versions ?? []).find((one) => one.version === version && one.namespace === 'org')?.ref ?? null;
  }

  /** Opens Withdraw for `version`, its newest fix picked, and counts what stays on it (ADR 0042). */
  protected async openWithdraw(version: number): Promise<void> {
    const ref = this.versionRef(version);
    if (!ref) return;
    this.withdrawing.set(version);
    this.fixedBy.set(this.fixesFor(version)[0] ?? null);
    this.staying.set(null);
    this.withdrawError.set(null);
    this.withdrawNotice.set(null);
    this.withdrawKey = crypto.randomUUID();
    this.withdrawDialog()?.open();
    try {
      if (this.asPlaybook()) {
        const [running, blocked] = await Promise.all((['running', 'blocked'] as const).map((state) => firstValueFrom(this.api.get('/v1/runs', {query: {playbook: ref, state, limit: 1}}))));
        this.staying.set({ids: [], total: running.total !== undefined && blocked.total !== undefined ? running.total + blocked.total : null});
      } else {
        const page = await firstValueFrom(this.api.get('/v1/items', {query: {template: ref, limit: 3}}));
        this.staying.set({ids: page.items.map((item) => item.id), total: page.total ?? null});
      }
    } catch {
      // The line keeps its fallback sentence: the consequence holds whatever the number.
    }
  }

  protected async withdraw(reason: string): Promise<void> {
    const version = this.withdrawing();
    const fixed = this.fixedBy();
    const fix = fixed ? this.versionRef(fixed) : null;
    const parts = version ? refParts(this.versionRef(version) ?? '') : null;
    if (!version || !fix || !parts) return;
    this.withdrawBusy.set(true);
    this.withdrawError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/schemas/{kind}/{name}/versions/{version}:withdraw', {path: {kind: parts.kind as 'item-type' | 'playbook', name: parts.name, version}, body: {fixed_by: fix, reason}, idempotencyKey: this.withdrawKey}),
      );
    } catch (error) {
      const failure = toApiError(error);
      if (failure.problem && problemSlug(failure.problem) === 'recent-sign-in-required') {
        this.withdrawDialog()?.showStepUp();
        return;
      }
      this.withdrawError.set(failure.problem ? problemSentence(failure.problem, {organization: this.organization()}) : 'baton could not withdraw it. Your reason is kept; try again in a moment.');
      return;
    } finally {
      this.withdrawBusy.set(false);
    }
    this.withdrawDialog()?.close();
    const running = this.staying()?.total;
    this.toasts.show(
      this.asPlaybook()
        ? `Withdrew version ${version} of ${this.heading()}. New runs start on version ${fixed}${running ? `; the ${running} running keep version ${version}` : ''}.`
        : `Withdrew version ${version} of ${this.heading()}. Writes are sent to version ${fixed}.`,
    );
    await this.load(this.kind(), this.key(), this.namespace(), this.name());
  }

  /** The sign-in window: the reason stays in the dialog; the withdrawal runs only when the reader presses it again. */
  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.withdrawError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.lastSignIn();
    this.withdrawNotice.set(`Signed in again${at ? ` at ${at}` : ''}. Your reason is kept; check it and withdraw when ready.`);
    this.withdrawDialog()?.hideStepUp();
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
