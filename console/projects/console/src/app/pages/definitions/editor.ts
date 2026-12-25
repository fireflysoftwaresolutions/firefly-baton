import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Clock, Icon, PageHeader, READER_TIME_ZONE, ReasonDialog, Skeleton, Toasts, absoluteTime, count, possessive, problemSentence, problemSlug, type ItemType, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {playbooksInOrder, refParts, typesInOrder} from './definitions-model';
import {changesOf, checkProblems, droppedChecks, editableText, itemsStay, readDocument, refusedProblems, runsStay, type DefinitionKind, type EditorProblem} from './editor-model';

/** What the editor starts from: the version it publishes after, or for a new definition the one it copies. */
interface Base {
  readonly kind: DefinitionKind;
  /** The definition's name in words: "Research", "Vendor due diligence". */
  readonly title: string;
  /** Its registry name, the path's {name}: "research", "vendor-due-diligence". */
  readonly name: string;
  readonly namespace: 'baton' | 'org';
  /** The version it starts from; null for a new definition. */
  readonly version: number | null;
  /** The document of that version, which What changes compares with. */
  readonly document: Record<string, unknown>;
  /** The meta-schema the check validates against: "baton:meta/item-type@1". */
  readonly meta: string;
  /** A project playbook's project. */
  readonly project: string | null;
  /** The reference of the version it starts from, which Who it affects counts; null for a new definition. */
  readonly ref: string | null;
}

/** The parts the console fills in or leaves to baton: never sent as the reader's document. */
const LEFT_OUT = ['ref', 'version', 'built_in'];

type Route = 'type' | 'playbook' | 'new-type' | 'new-playbook';

/**
 * The definition editor (console.md, Publish a new version; D106: no form builder in v1): the JSON document of a
 * type's template or a playbook, prefilled from the version it starts from, or for a new type or a project's new
 * playbook from the one the reader picks under Start from. The check runs validateAgainstSchema 600 ms after the last
 * key and names each problem by line and place; What changes and Who it affects say, in words, what publishing does,
 * and the review dialog publishes only with a reason (AC-272). Publishing needs a sign-in under 15 minutes old (D116,
 * D128): the dialog asks for it at the moment of the action and keeps the document and reason in this page's memory
 * while the sign-in window runs, never in browser storage (C-FE-06). Someone else's version published meanwhile
 * (stale-version) keeps the edits and names the version to compare them with (AC-273).
 */
@Component({
  selector: 'bt-definition-editor',
  imports: [Banner, Icon, PageHeader, ReasonDialog, RouterLink, Skeleton],
  templateUrl: './editor.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/definitions.css',
})
export class DefinitionEditor {
  /** Route data: what the editor publishes. */
  readonly kind = input<Route>('type');
  /** Route parameters: a type's key, a playbook's namespace and name; for a new type, its name, key and prefix. */
  readonly key = input<string | undefined>(undefined);
  readonly namespace = input<string | undefined>(undefined);
  readonly name = input<string | undefined>(undefined);
  readonly prefix = input<string | undefined>(undefined);
  /** A new playbook's project (prj_…). */
  readonly project = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  protected readonly base = signal<Base | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  /** The document as the reader types it. */
  protected readonly text = signal('');
  /** Start from, for a new definition: the types' keys or the playbooks' references, with their names. */
  protected readonly starts = signal<readonly {readonly value: string; readonly label: string}[]>([]);
  protected readonly startFrom = signal('');
  /** A new type's Start from: each type's current template reference, by its key. */
  private templates = new Map<string, string>();
  private readonly router = inject(Router);
  private readonly toasts = inject(Toasts);
  private readonly docField = viewChild<ElementRef<HTMLTextAreaElement>>('docField');
  private readonly reviewDialog = viewChild(ReasonDialog);
  protected readonly checkState = signal<'idle' | 'checking' | 'valid' | 'invalid' | 'failed'>('idle');
  protected readonly problems = signal<readonly EditorProblem[]>([]);
  /** The items or runs that stay on the version it starts from, as listItems or listRuns total them; null until then or when a read failed. */
  protected readonly stays = signal<number | null>(null);
  protected readonly publishing = signal(false);
  protected readonly publishError = signal<string | null>(null);
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** Each check: only the last one's answer counts. */
  private checkRequest = 0;
  /** One idempotency key a review, so a retried publication is not published twice. */
  private publishKey = '';
  /** The reason of a publication baton refused for a problem in the document: the next review opens with it. */
  private keptReason = '';
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  /** The checks each item type requires, by its key, read once for the check of a playbook of that type. */
  private readonly typeChecks = new Map<string, ItemType['required_checks']>();
  private readonly stepUp = inject(StepUp);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  /** A line above the dialog's actions after a fresh sign-in. */
  protected readonly notice = signal<string | null>(null);
  /** The version someone else published while the reader edited: who, when, and its reference. */
  protected readonly stale = signal<{readonly version: number; readonly ref: string; readonly words: string} | null>(null);
  /** A project playbook is a maintainer's: her fresh sign-in suffices; everything else is the organization's (admin). */
  private readonly forProject = computed(() => this.base()?.kind === 'playbook' && !!this.base()?.project);
  protected readonly needsStepUp = computed(() => (this.forProject() ? !this.session.freshSignIn() : !this.session.freshForAdmin()));
  protected readonly stepUpWhy = computed(() =>
    this.forProject() ? `changes to ${possessive(this.projectName())} playbooks, which every new run in it follows` : `changes to ${possessive(this.organization())} definitions, which every new item and run follows`,
  );
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);

  protected readonly read = computed(() => readDocument(this.text()));
  protected readonly document = computed(() => {
    const read = this.read();
    return 'document' in read ? read.document : null;
  });
  protected readonly changes = computed(() => {
    const base = this.base();
    const document = this.document();
    return base?.version && document ? changesOf(base.kind, base.document, document) : [];
  });
  protected readonly unchanged = computed(() => !!this.base()?.version && !!this.document() && !this.changes().length);
  protected readonly checkLine = computed(() => {
    const problems = this.problems().length;
    switch (this.checkState()) {
      case 'checking':
        return 'Checking…';
      case 'valid':
        return `Valid against ${this.base()?.meta}.`;
      case 'invalid':
        return problems === 1 ? '1 problem. Fix it to publish.' : `${problems} problems. Fix them to publish.`;
      case 'failed':
        return 'baton could not check the document now. Publishing checks it again.';
      default:
        return '';
    }
  });
  /** Why Review is not offered, under it. */
  protected readonly blocked = computed(() => {
    const stale = this.stale();
    if (stale) return `Compare your edits with version ${stale.version} first.`;
    if (this.checkState() === 'invalid') return `Fix ${count(this.problems().length, 'problem')} to publish.`;
    if (this.checkState() === 'checking' || this.checkState() === 'idle') return 'Checking the document…';
    return null;
  });
  protected readonly canReview = computed(() => (this.checkState() === 'valid' || this.checkState() === 'failed') && !!this.document() && !this.unchanged() && !this.stale());
  protected readonly lowerTitle = computed(() => (this.base()?.title ?? '').toLowerCase());
  protected readonly affects = computed(() => {
    const base = this.base();
    if (!base?.version) return '';
    return base.kind === 'item-type' ? itemsStay(this.stays(), base.title, base.version, this.organization()) : runsStay(this.stays(), base.version);
  });
  /** Announced once after each check: "2 changes, 1 problem". */
  protected readonly announcement = computed(() => (this.checkState() === 'valid' || this.checkState() === 'invalid' ? `${count(this.changes().length, 'change')}, ${count(this.problems().length, 'problem')}` : ''));
  protected readonly reviewLabel = computed(() => {
    if (this.kind() === 'new-type') return `Review the type ${this.name() ?? ''}…`;
    if (this.kind() === 'new-playbook') return 'Review the playbook…';
    return `Review version ${this.next()}…`;
  });
  private readonly documentTitle = computed(() => String(this.document()?.['title'] ?? this.base()?.title ?? ''));
  protected readonly reviewHeading = computed(() => {
    if (this.kind() === 'new-type') return `Add the type ${this.name() ?? ''} (${this.prefix() ?? ''})?`;
    if (this.kind() === 'new-playbook') return `Publish ${this.documentTitle()} for ${this.projectName()}?`;
    return `Publish version ${this.next()} of ${this.base()?.title ?? ''}?`;
  });
  protected readonly actionLabel = computed(() => (this.kind() === 'new-type' ? 'Add type' : this.kind() === 'new-playbook' ? 'Publish the playbook' : `Publish version ${this.next()}`));
  protected readonly reviewLines = computed(() => {
    const base = this.base();
    if (!base) return [];
    const kept = `Version ${base.version} never changes and stays readable. A published version cannot be edited; a wrong one is withdrawn by a fixed one.`;
    switch (this.kind()) {
      case 'new-type':
        return [`Items get ids like ${this.prefix() ?? ''}-ii8w2k4m9pqa. The prefix never changes once you add it.`];
      case 'new-playbook':
        return [`Members of ${this.projectName()} can start it from their agents, or with baton playbook start ${String(this.document()?.['name'] ?? '')}.`, 'A published version cannot be edited; a wrong one is withdrawn by a fixed one.'];
      case 'type':
        return [`New ${this.lowerTitle()} items use version ${this.next()} from now on: ${this.changes().join(' ')}`, this.affects(), kept];
      default:
        return [`New runs of ${base.title} start on version ${this.next()}: ${this.changes().join(' ')}`, this.affects(), kept];
    }
  });

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'Your organization');
  protected readonly isNew = computed(() => this.kind() === 'new-type' || this.kind() === 'new-playbook');
  /** The newest version someone published while the reader edited, from a stale-version refusal (AC-273). */
  private readonly newest = signal<number | null>(null);
  /** The version this publishes: the one after the newest published, or 1 for a new definition. */
  protected readonly next = computed(() => Math.max(this.base()?.version ?? 0, this.newest() ?? 0) + 1);
  /** The playbook's project as people name it, as Work types' Publish a playbook for Market study… does. */
  protected readonly projectName = computed(() => {
    const id = this.base()?.project ?? this.project();
    return (id ? this.projects.all().find((one) => one.id === id)?.name : null) ?? 'the project';
  });
  protected readonly heading = computed(() => {
    const base = this.base();
    if (this.kind() === 'new-type') return `Add the type ${this.name() ?? ''}`;
    if (this.kind() === 'new-playbook') return `Publish a playbook for ${this.projectName()}`;
    return base ? `Publish version ${this.next()} of ${base.title}` : this.kind() === 'type' ? 'Publish a new version' : 'Publish a playbook version';
  });
  protected readonly context = computed(() => {
    const base = this.base();
    if (this.failure()) return 'It could not open';
    if (!base) return 'Loading…';
    const from = base.version ? `starts from version ${base.version}` : `starts from ${this.starts().find((one) => one.value === this.startFrom())?.label ?? 'another definition'}`;
    const newer = this.newest();
    return `Checked against ${base.meta}; ${from}${newer && newer > (base.version ?? 0) ? `, version ${newer} is newer` : ''}`;
  });
  /** Where the editor goes back to: the definition's page, or the list it adds to. */
  protected readonly back = computed(() => {
    if (this.kind() === 'type') return ['/org/work-types', this.key() ?? ''];
    if (this.kind() === 'playbook') return ['/org/work-types/playbooks', this.namespace() ?? 'org', this.name() ?? ''];
    return this.kind() === 'new-type' ? ['/org/work-types'] : ['/org/work-types/playbooks'];
  });
  protected readonly trail = computed<Trail>(() => [
    {label: `${this.organization()} organization`, link: '/org/people'},
    {label: 'Work types', link: '/org/work-types'},
  ]);
  /** The gutter's line numbers, one a line of the document. */
  protected readonly numbers = computed(() => Array.from({length: this.text().split('\n').length}, (_, at) => at + 1).join('\n'));

  constructor() {
    effect(() => {
      const route = this.kind();
      const key = this.key();
      const namespace = this.namespace();
      const name = this.name();
      untracked(() => void this.load(route, key, namespace, name));
    });
  }

  /** Each key: the check runs 600 ms after the last one. */
  protected edit(text: string): void {
    this.text.set(text);
    if (this.timer) clearTimeout(this.timer);
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.check();
    }, 600);
  }

  /** A problem moves the caret to its place. */
  protected goTo(problem: EditorProblem): void {
    const field = this.docField()?.nativeElement;
    if (!field) return;
    field.focus();
    field.setSelectionRange(problem.offset, problem.offset);
  }

  protected review(): void {
    if (!this.canReview()) return;
    this.publishError.set(null);
    this.notice.set(null);
    this.publishKey = crypto.randomUUID();
    this.reviewDialog()?.open({reason: this.keptReason});
  }

  /** Publishes the document as the next version, a new type or a project's playbook, with the reason it is kept with. */
  protected async publish(reason: string): Promise<void> {
    const base = this.base();
    const document = this.document();
    if (!base || !document) return;
    const outgoing = Object.fromEntries(Object.entries(document).filter(([key]) => !LEFT_OUT.includes(key)));
    const idempotencyKey = this.publishKey;
    this.publishing.set(true);
    this.publishError.set(null);
    try {
      if (this.kind() === 'type') {
        await firstValueFrom(this.api.patch('/v1/item-types/{typeKey}', {path: {typeKey: base.name}, body: {template: outgoing, base_version: base.version ?? 1, reason}, idempotencyKey}));
      } else if (this.kind() === 'new-type') {
        await firstValueFrom(this.api.post('/v1/item-types', {body: {key: this.key() ?? '', name: this.name() ?? '', prefix: this.prefix() ?? '', template: outgoing, reason}, idempotencyKey}));
      } else {
        const body = {document: outgoing, reason, ...(base.ref ? {based_on: base.ref} : {}), ...(base.project ? {project: base.project} : {})};
        await firstValueFrom(this.api.post('/v1/schemas/{kind}/{name}/versions', {path: {kind: 'playbook', name: this.registryName(document)}, body, idempotencyKey}));
      }
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      const refused = slug === 'validation' ? refusedProblems(this.text(), base.document, failure.problem?.errors ?? []) : [];
      if (slug === 'recent-sign-in-required') {
        // The 15 minutes passed while the dialog was open: nothing was published.
        this.reviewDialog()?.showStepUp();
      } else if (slug === 'stale-version') {
        this.reviewDialog()?.close();
        void this.newerVersion();
      } else if (refused.length) {
        // baton refused the document itself (AC-275): its problems join the list, where the reader fixes them.
        this.keptReason = reason;
        this.checkRequest++;
        this.reviewDialog()?.close();
        this.problems.set(refused);
        this.checkState.set('invalid');
        afterNextRender(() => this.host.nativeElement.querySelector<HTMLButtonElement>('#doc-problems button')?.focus(), {injector: this.injector});
      } else if (!this.isNew() && (slug === 'not-found' || slug === 'forbidden')) {
        // The definition is gone, or the reader may no longer change it: what was not published, and how to keep the work.
        this.publishError.set(
          `Version ${this.next()} of ${base.title} was not published: baton no longer finds ${base.title}, or you can no longer change it. Your document and reason are kept; copy the document, then reload Work types.`,
        );
      } else {
        this.publishError.set(failure.problem ? problemSentence(failure.problem, {organization: this.organization()}) : 'baton could not publish it. Your document is kept; try again in a moment.');
      }
      return;
    } finally {
      this.publishing.set(false);
    }
    this.reviewDialog()?.close();
    this.toasts.show(this.published(document));
    await this.router.navigate(this.kind() === 'type' || this.kind() === 'new-type' ? ['/org/work-types', base.name] : ['/org/work-types/playbooks', 'org', this.registryName(document)]);
  }

  private published(document: Record<string, unknown>): string {
    const base = this.base()!;
    switch (this.kind()) {
      case 'new-type':
        return `Added ${this.name() ?? base.title}. New items can use it now.`;
      case 'new-playbook':
        return `Published ${String(document['title'] ?? base.title)} for ${this.projectName()}. Its members can start it now.`;
      case 'type':
        return `Published version ${this.next()} of ${base.title}. New ${this.lowerTitle()} items use it.`;
      default:
        return `Published version ${this.next()} of ${base.title}. New runs start on it.`;
    }
  }

  /** The sign-in window: the document and reason stay where they are; the check runs again before the reader publishes. */
  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.publishError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    this.publishError.set(null);
    const at = this.lastSignIn();
    this.notice.set(`Signed in again${at ? ` at ${at}` : ''}. Your document and reason are kept; check them and publish when ready.`);
    this.reviewDialog()?.hideStepUp();
    await this.check();
  }

  /** After stale-version: the newest version, who published it and when, read from its versions (newest first). */
  private async newerVersion(): Promise<void> {
    const base = this.base();
    if (!base) return;
    try {
      const page = await firstValueFrom(this.api.get('/v1/schemas/{kind}/{name}/versions', {path: {kind: base.kind, name: base.name}, query: {limit: 1}}));
      const newest = page.items[0];
      if (!newest) throw new Error('no newer version');
      const who = newest.published_by?.display_name ?? 'Someone';
      this.newest.set(newest.version);
      const when = absoluteTime(new Date(newest.published_at), this.clock.now(), this.zone);
      this.stale.set({
        version: newest.version,
        ref: newest.ref,
        words: `${who} published version ${newest.version} at ${when} while you were editing. Your edits are kept below; check them against version ${newest.version}, then publish them as version ${newest.version + 1}.`,
      });
    } catch {
      const published = this.next();
      this.newest.set(published);
      this.stale.set({version: published, ref: '', words: `Someone published version ${published} while you were editing. Your edits are kept below; reload the page to compare them with it.`});
    }
  }

  /** Compare with the newer version: it becomes what the edits start from, so What changes and the next version follow it. */
  protected async compare(): Promise<void> {
    const base = this.base();
    const stale = this.stale();
    if (!base || !stale?.ref) return;
    try {
      const parts = refParts(stale.ref);
      const version = await firstValueFrom(
        this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: base.kind, name: base.name, version: stale.version}, query: {namespace: parts?.namespace ?? 'org'}}),
      );
      this.stale.set(null);
      this.started({...base, version: stale.version, ref: stale.ref, document: (version.document ?? {}) as Record<string, unknown>});
    } catch (error) {
      this.publishError.set(null);
      this.failure.set(toApiError(error));
    }
  }

  /** The registry name the publication goes to: a new playbook's own name, else the definition's. */
  private registryName(document: Record<string, unknown>): string {
    return this.kind() === 'new-playbook' ? String(document['name'] ?? this.base()?.name ?? '') : (this.base()?.name ?? '');
  }

  /** The document as the next version holds it: the reference, the version and, for a template, built_in filled in. */
  private filled(document: Record<string, unknown>): Record<string, unknown> {
    const base = this.base()!;
    return {...document, ref: `org:${base.kind}/${this.registryName(document)}@${this.next()}`, version: this.next(), ...(base.kind === 'item-type' ? {built_in: false} : {})};
  }

  /** validateAgainstSchema against the kind's meta-schema; a JSON mistake or a size over the limit is named without asking. */
  private async check(): Promise<void> {
    const base = this.base();
    if (!base) return;
    const request = ++this.checkRequest;
    const text = this.text();
    const read = readDocument(text);
    if ('problem' in read) {
      this.problems.set([read.problem]);
      this.checkState.set('invalid');
      return;
    }
    this.checkState.set('checking');
    try {
      const result = await firstValueFrom(this.api.post('/v1/schemas:validate', {body: {schema: base.meta, instance: this.filled(read.document)}}));
      if (request !== this.checkRequest) return;
      const type = base.kind === 'playbook' && typeof read.document['item_type'] === 'string' ? read.document['item_type'] : null;
      const required = result.valid && type ? (this.typeChecks.get(type) ?? (await this.requiredChecks(type))) : [];
      if (request !== this.checkRequest) return;
      // A playbook adds requirements to its type's template, never removes them (AC-275): publishing checks it again.
      const problems = result.valid ? refusedProblems(text, base.document, droppedChecks(read.document, required)) : checkProblems(text, result.errors);
      this.problems.set(problems);
      this.checkState.set(problems.length ? 'invalid' : 'valid');
    } catch {
      if (request !== this.checkRequest) return;
      this.problems.set([]);
      this.checkState.set('failed');
    }
  }

  /** The checks a playbook's type requires, kept once read; none while the type cannot be read (publishing checks it). */
  private async requiredChecks(key: string): Promise<ItemType['required_checks']> {
    try {
      const type = await firstValueFrom(this.api.get('/v1/item-types/{typeKey}', {path: {typeKey: key}}));
      this.typeChecks.set(key, type.required_checks ?? []);
      return type.required_checks ?? [];
    } catch {
      return [];
    }
  }

  /** Who it affects: the total of listItems?template= for a template, of listRuns?playbook= running and blocked for a playbook (ADR 0042). */
  private async countStays(base: Base): Promise<void> {
    this.stays.set(null);
    if (!base.ref) return;
    const ref = base.ref;
    try {
      if (base.kind === 'item-type') {
        const page = await firstValueFrom(this.api.get('/v1/items', {query: {template: ref, limit: 3}}));
        this.stays.set(page.total ?? null);
      } else {
        const [running, blocked] = await Promise.all((['running', 'blocked'] as const).map((state) => firstValueFrom(this.api.get('/v1/runs', {query: {playbook: ref, state, limit: 1}}))));
        this.stays.set(running.total !== undefined && blocked.total !== undefined ? running.total + blocked.total : null);
      }
    } catch {
      this.stays.set(null);
    }
  }

  /** Once the editor has what it starts from: the first check, and for a new version the counts of Who it affects. */
  private started(base: Base): void {
    this.base.set(base);
    void this.check();
    void this.countStays(base);
  }

  /** Start from another type or playbook: the document starts again from its current version. */
  protected async pickStart(value: string): Promise<void> {
    this.startFrom.set(value);
    try {
      await this.startNew(value);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  private async load(route: Route, key?: string, namespace?: string, name?: string): Promise<void> {
    this.base.set(null);
    this.failure.set(null);
    try {
      if (route === 'type') await this.loadType(key ?? '');
      else if (route === 'playbook') await this.loadPlaybook(namespace === 'org' ? 'org' : 'baton', name ?? '');
      else if (route === 'new-type') {
        const types = typesInOrder(await firstValueFrom(this.api.get('/v1/item-types', {})));
        this.templates = new Map(types.map((type) => [type.key, type.template]));
        this.starts.set(types.map((type) => ({value: type.key, label: type.name})));
        await this.pickStart(types.some((type) => type.key === 'task') ? 'task' : (types[0]?.key ?? ''));
      } else {
        const page = await firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}));
        const playbooks = playbooksInOrder(page.items);
        this.starts.set(playbooks.map((one) => ({value: `${one.namespace}/${one.name}`, label: one.title})));
        await this.pickStart(playbooks[0] ? `${playbooks[0].namespace}/${playbooks[0].name}` : '');
      }
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  private async templateOf(ref: string): Promise<{readonly document: Record<string, unknown>; readonly meta: string}> {
    const parts = refParts(ref);
    if (!parts) throw new Error(`not a reference: ${ref}`);
    const version = await firstValueFrom(
      this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: 'item-type', name: parts.name, version: parts.version}, query: {namespace: parts.namespace}}),
    );
    const document = (version.document ?? {}) as Record<string, unknown>;
    return {document, meta: String(version.meta ?? document['meta'] ?? 'baton:meta/item-type@1')};
  }

  private async loadType(key: string): Promise<void> {
    const type = await firstValueFrom(this.api.get('/v1/item-types/{typeKey}', {path: {typeKey: key}}));
    const {document, meta} = await this.templateOf(type.template);
    this.text.set(editableText(document));
    this.started({kind: 'item-type', title: type.name, name: type.key, namespace: 'org', version: type.version, document, meta, project: null, ref: type.template});
  }

  private async loadPlaybook(namespace: 'baton' | 'org', name: string): Promise<void> {
    const playbook = await firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace, name}}));
    const document = playbook.document as Record<string, unknown>;
    this.text.set(editableText(document));
    this.started({
      kind: 'playbook',
      title: playbook.summary.title,
      name: playbook.summary.name,
      namespace,
      version: playbook.summary.version,
      document,
      meta: String(document['meta'] ?? 'baton:meta/playbook@1'),
      project: playbook.summary.project ?? null,
      ref: playbook.summary.ref,
    });
  }

  /** A new type takes the name, key and prefix from Add a type; a new playbook keeps the one it copies until edited. */
  private async startNew(value: string): Promise<void> {
    if (!value) return;
    if (this.kind() === 'new-type') {
      const {document, meta} = await this.templateOf(this.templates.get(value) ?? `baton:item-type/${value}@1`);
      const key = this.key() ?? '';
      const named = {...document, kind: 'item-type', name: key, title: this.name() ?? key, key, prefix: this.prefix() ?? ''};
      this.text.set(editableText(named));
      this.started({kind: 'item-type', title: this.name() ?? key, name: key, namespace: 'org', version: null, document: {}, meta, project: null, ref: null});
      return;
    }
    const [namespace, name] = value.split('/');
    const playbook = await firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace: namespace === 'org' ? 'org' : 'baton', name}}));
    const document = playbook.document as Record<string, unknown>;
    this.text.set(editableText(document));
    this.started({kind: 'playbook', title: String(document['title'] ?? name), name, namespace: 'org', version: null, document: {}, meta: String(document['meta'] ?? 'baton:meta/playbook@1'), project: this.project() ?? null, ref: null});
  }
}
