import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {DOCUMENT, NgTemplateOutlet} from '@angular/common';
import {firstValueFrom} from 'rxjs';
import {
  CopyDetails,
  AuthoredTextBlock,
  Banner,
  Clock,
  Icon,
  PageHeader,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Sheet,
  Skeleton,
  Time,
  Toasts,
  absoluteTime,
  count,
  problemSentence,
  saidFor,
  problemSlug,
  type Policy,
  type PolicyDocument,
  type Session,
  type SourceBinding,
  type Trail,
  type Said,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {SettingsTabs} from '../project/settings-tabs';
import {unavailableLine} from '../project/project-tabs';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {
  FIELD_NAMES,
  KIND_WORDS,
  NUMBER_FIELDS,
  POLICY_FIELDS,
  type PolicyField,
  changeMeaning,
  changedFields,
  conflictLine,
  numberHint,
  numberProblem,
  overridesOf,
  patternProblem,
  reach,
  repositoriesLine,
  unchangedSessions,
  unsavedField,
  unsavedSummary,
  valueWords,
  versionContext,
} from './policy-model';
import {StepUp} from '../../core/step-up';

type NumberField = keyof typeof NUMBER_FIELDS;
type PatternField = 'exempt_paths' | 'shared_paths';

type Kind = PolicyDocument['kinds_needing_claims'][number];

/** The kinds of parts agents claim, in the form's order: documents, data and questions first, then paths. */
const KINDS: readonly Kind[] = ['doc_part', 'doc', 'dataset', 'named', 'item', 'activity', 'path'];

/** A copy of a document that edits cannot reach back into. */
const clone = (document: PolicyDocument): PolicyDocument => JSON.parse(JSON.stringify(document)) as PolicyDocument;

/**
 * Project policy (console.md): what rules the project follows and what happens if a maintainer changes one. Each
 * field shows its range, its meaning and whether it is the organization default; changes are reviewed with their
 * reach and saved with a reason against the version read (If-Match).
 */
@Component({
  selector: 'bt-policy-page',
  imports: [CopyDetails, AuthoredTextBlock, Banner, Icon, NgTemplateOutlet, PageHeader, ProjectUnavailable, ReasonDialog, SettingsTabs, Sheet, Skeleton, Time],
  templateUrl: './policy.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/policy.css',
})
export class PolicyPage {
  readonly org = input.required<string>();
  readonly project = input.required<string>();

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly reviewDialog = viewChild.required<ReasonDialog>('reviewDialog');
  private readonly leaveDialog = viewChild.required<ElementRef<HTMLDialogElement>>('leaveDialog');

  protected readonly policy = signal<Policy | null>(null);
  protected readonly defaults = signal<PolicyDocument | null>(null);
  protected readonly sessions = signal<readonly Session[]>([]);
  protected readonly memberCount = signal<number | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly form = signal<PolicyDocument | null>(null);
  protected readonly overridden = signal<ReadonlySet<PolicyField>>(new Set());
  protected readonly touched = signal<ReadonlySet<string>>(new Set());
  /** What the reader typed in a pattern field, until it is checked and taken on blur; null shows the saved list. */
  protected readonly patternDrafts = signal<Record<PatternField, string | null>>({exempt_paths: null, shared_paths: null});
  /** The project's repositories, the only sources the path rules apply to. */
  protected readonly repositoryNames = signal<readonly string[]>([]);
  protected readonly patternErrors = signal<Partial<Record<PatternField, string>>>({});
  protected readonly saving = signal(false);
  protected readonly saveError = signal<string | Said | null>(null);
  protected readonly saveNotice = signal<string | null>(null);
  private readonly stepUp = inject(StepUp);
  /** A policy change needs a sign-in under 15 minutes old, for maintainers as for admins (ADR 0043). */
  protected readonly needsFreshSignIn = computed(() => !this.session.freshSignIn());
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly conflict = signal<{policy: Policy; lines: string[]} | null>(null);
  protected readonly historyOpen = signal(false);
  protected readonly versions = signal<readonly Policy[] | null>(null);
  protected readonly shownVersion = signal<Policy | null>(null);
  private saveKey = newIdempotencyKey();
  private leaveResolve: ((leave: boolean) => void) | null = null;

  protected readonly key = computed(() => `${this.org()}/${this.project()}`);
  protected readonly record = computed(() => this.projects.byKey(this.key()) ?? null);
  /** An address naming no project the reader can see, or a project list that did not load: the page reads nothing. */
  protected readonly unavailable = computed(() => {
    const kind = this.projects.scopeOf(this.key()).kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.key())]);
  protected readonly projectName = computed(() => this.record()?.name ?? 'this project');
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly canChange = computed(() => this.record()?.your_role === 'maintainer' || this.session.isAdmin());
  protected readonly archived = computed(() => this.record()?.status === 'archived');
  protected readonly editable = computed(() => this.canChange() && !this.archived());
  protected readonly base = computed(() => this.policy()?.effective ?? null);
  protected readonly changes = computed(() => {
    const base = this.base();
    const form = this.form();
    return base && form ? changedFields(base, form) : [];
  });
  protected readonly invalid = computed(() => POLICY_FIELDS.some((field) => field in NUMBER_FIELDS && this.numberError(field as NumberField)));
  protected readonly context = computed(() => {
    const gone = unavailableLine(this.unavailable(), this.key());
    if (gone) return gone;
    if (this.failure()?.status === 403) return `${this.projectName()} is visible to its team only`;
    if (this.failure() && !this.policy()) return 'baton could not load the policy';
    const policy = this.policy();
    if (!policy) return 'Loading the policy…';
    return versionContext(policy, this.clock.now(), this.zone);
  });
  protected readonly nextVersion = computed(() => (this.policy()?.version ?? 0) + 1);
  /** "Lea Park or Raj Mehta, its maintainers": who to ask, from the owning team's leads. */
  protected readonly maintainers = computed(() => {
    const names = (this.record()?.team_leads ?? []).map((lead) => lead.display_name);
    if (!names.length) return `a maintainer of ${this.projectName()}, or an admin`;
    const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}` : names[0];
    return `${list}, its ${names.length > 1 ? 'maintainers' : 'maintainer'}`;
  });
  protected readonly repositories = computed(() => repositoriesLine(this.repositoryNames(), this.projectName()));
  protected readonly summary = computed(() => {
    const base = this.base();
    const form = this.form();
    return base && form && this.changes().length ? unsavedSummary(this.changes(), base, form) : null;
  });
  protected readonly reviewLabel = computed(() => (this.changes().length === 1 ? 'Review the change' : `Review ${count(this.changes().length, 'change')}`));
  protected readonly reachLine = computed(() => reach(this.sessions()));
  protected readonly reviewLines = computed(() => {
    const form = this.form();
    if (!form) return [];
    return this.changes().flatMap((field) => changeMeaning(field, form, this.projectName()));
  });
  protected readonly notChanged = computed(() => unchangedSessions(this.sessions(), this.changes()));
  protected readonly oneMember = computed(() => {
    const members = this.memberCount();
    if (members === null) return null;
    return members === 1
      ? `${this.organization()} has 1 member, so this applies.`
      : `${this.organization()} has ${count(members, 'member')}, so this does not apply.`;
  });

  protected readonly kinds = KINDS;
  protected readonly kindWords = KIND_WORDS;
  protected readonly hint = numberHint;
  protected readonly numberFields = Object.keys(NUMBER_FIELDS) as NumberField[];
  protected readonly patternFields: readonly PatternField[] = ['exempt_paths', 'shared_paths'];
  protected readonly ranges = NUMBER_FIELDS;
  protected readonly names = FIELD_NAMES;
  protected readonly fieldsOf = () => POLICY_FIELDS;
  protected readonly nameOf = (field: PolicyField) => FIELD_NAMES[field];

  constructor() {
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load());
    });
    const subscription = inject(LiveStream)
      .on('policy.')
      .subscribe(() => {
        if (!this.changes().length) void this.load();
      });
    // While the save bar is pinned to the bottom, the page keeps a focused field above it (WCAG 2.4.11).
    const root = inject(DOCUMENT).documentElement;
    effect(() => {
      root.style.scrollPaddingBottom = this.editable() && this.summary() ? 'calc(var(--space-16) + var(--space-8))' : '';
    });
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (this.changes().length) event.preventDefault();
    };
    window.addEventListener('beforeunload', beforeUnload);
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      window.removeEventListener('beforeunload', beforeUnload);
      root.style.scrollPaddingBottom = '';
    });
  }

  protected async load(): Promise<void> {
    const project = this.record();
    if (!project) return;
    try {
      const [policy, defaults] = await Promise.all([
        firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: project.id}})),
        firstValueFrom(this.api.get('/v1/policy-defaults')).catch(() => null),
      ]);
      this.policy.set(policy);
      this.defaults.set(defaults?.effective ?? null);
      this.form.set(clone(policy.effective));
      this.overridden.set(new Set(policy.overrides.filter((field): field is PolicyField => (POLICY_FIELDS as readonly string[]).includes(field))));
      this.failure.set(null);
      this.conflict.set(null);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
    void firstValueFrom(this.api.get('/v1/projects/{projectId}/sources', {path: {projectId: project.id}}))
      .then((bindings) => this.repositoryNames.set(repositoryNamesOf(bindings)))
      .catch(() => this.repositoryNames.set([]));
    void firstValueFrom(this.api.get('/v1/sessions', {query: {project: project.id, live: true, limit: 500}}))
      .then((page) => this.sessions.set(page.items))
      .catch(() => this.sessions.set([]));
    void firstValueFrom(this.api.get('/v1/members', {query: {limit: 500}}))
      .then((page) => this.memberCount.set(page.items.filter((member) => member.kind === 'person' && member.status === 'active').length))
      .catch(() => this.memberCount.set(null));
  }

  /** The fields of a fieldset set for the project rather than taken from the organization default. */
  protected overriddenOf(fields: readonly PolicyField[]): PolicyField[] {
    return fields.filter((field) => this.overridden().has(field));
  }

  /** The fields of a fieldset the reader changed and has not saved. */
  protected changedOf(fields: readonly PolicyField[]): PolicyField[] {
    return fields.filter((field) => this.changes().includes(field));
  }

  /** "Not saved: you changed this from Warn to Stop", for a field the reader changed. */
  protected unsaved(field: PolicyField): string {
    const base = this.base();
    const form = this.form();
    return base && form ? unsavedField(field, base, form) : '';
  }

  protected set<K extends PolicyField>(field: K, value: PolicyDocument[K]): void {
    const form = this.form();
    if (!form) return;
    this.form.set({...form, [field]: value});
    this.overridden.update((set) => new Set([...set, field]));
  }

  protected setApprovers(value: 'maintainers' | 'contributors'): void {
    const form = this.form();
    if (form) this.set('approvals', {...form.approvals, plan_approvers: value});
  }

  protected setAgentApprovals(on: boolean): void {
    const form = this.form();
    if (form) this.set('approvals', {...form.approvals, agent_approvals_for: on ? ['*'] : []});
  }

  protected toggleKind(kind: Kind, on: boolean): void {
    const form = this.form();
    if (!form) return;
    const next = on ? [...new Set([...form.kinds_needing_claims, kind])] : form.kinds_needing_claims.filter((one) => one !== kind);
    this.set('kinds_needing_claims', KINDS.filter((value) => next.includes(value)));
  }

  protected setNumber(field: NumberField, raw: string): void {
    const value = Number(raw);
    this.set(field, (Number.isFinite(value) ? Math.round(value) : NaN) as PolicyDocument[NumberField]);
  }

  protected touch(name: string): void {
    this.touched.update((set) => new Set([...set, name]));
  }

  /** "Use 2 to 60 minutes." when a number is out of its range. */
  protected numberError(field: NumberField): string | null {
    const value = this.form()?.[field];
    return value === undefined ? null : numberProblem(field, value);
  }

  /** Puts the fields of a fieldset back to the organization default. */
  protected resetFields(fields: readonly PolicyField[]): void {
    const defaults = this.defaults();
    const form = this.form();
    if (!defaults || !form) return;
    const next = {...form} as Record<PolicyField, unknown>;
    for (const field of fields) next[field] = JSON.parse(JSON.stringify(defaults[field]));
    this.form.set(next as unknown as PolicyDocument);
    this.overridden.update((set) => new Set([...set].filter((field) => !fields.includes(field))));
    this.patternDrafts.set({exempt_paths: null, shared_paths: null});
    this.patternErrors.set({});
  }

  protected draft(field: PatternField, value: string): void {
    this.patternDrafts.update((drafts) => ({...drafts, [field]: value}));
    if (this.patternErrors()[field]) this.patternErrors.update((errors) => ({...errors, [field]: undefined}));
  }

  /** Takes the patterns typed in a field, separated by commas, once every one of them follows the claim pattern rules. */
  protected commitPatterns(field: PatternField): void {
    const form = this.form();
    const typed = this.patternDrafts()[field];
    if (!form || typed === null) return;
    const patterns = [...new Set(typed.split(',').map((one) => one.trim()).filter(Boolean))];
    const wrong = patterns.find((pattern) => patternProblem(pattern));
    if (wrong) {
      this.patternErrors.update((errors) => ({...errors, [field]: `${wrong}: ${patternProblem(wrong)}`}));
      return;
    }
    this.patternErrors.update((errors) => ({...errors, [field]: undefined}));
    this.patternDrafts.update((drafts) => ({...drafts, [field]: null}));
    if (JSON.stringify(patterns) !== JSON.stringify(form[field])) this.set(field, patterns);
  }

  protected discard(): void {
    const policy = this.policy();
    if (!policy) return;
    this.form.set(clone(policy.effective));
    this.overridden.set(new Set(policy.overrides.filter((field): field is PolicyField => (POLICY_FIELDS as readonly string[]).includes(field))));
    this.patternDrafts.set({exempt_paths: null, shared_paths: null});
    this.patternErrors.set({});
  }

  protected openReview(): void {
    if (this.invalid()) return;
    this.saveError.set(null);
    this.saveNotice.set(null);
    this.saveKey = newIdempotencyKey();
    this.reviewDialog().open();
  }

  protected async save(result: ReasonDialogResult): Promise<void> {
    const project = this.record();
    const policy = this.policy();
    const form = this.form();
    if (!project || !policy || !form) return;
    const changed = new Set(this.changes());
    this.saving.set(true);
    this.saveError.set(null);
    try {
      const saved = await firstValueFrom(
        this.api.put('/v1/projects/{projectId}/policy', {
          path: {projectId: project.id},
          body: {document: overridesOf(form, this.overridden()), base_version: policy.version, reason: result.reason},
          ifMatch: policy.version,
          idempotencyKey: this.saveKey,
        }),
      );
      this.reviewDialog().close();
      const version = (saved as Policy | undefined)?.version ?? policy.version + 1;
      this.toasts.show(`Saved as version ${version}.`);
      await this.load();
      // The dialog hands focus back to the save bar's button, and the bar leaves with the saved version: focus moves
      // to the first change in the page once the bar is gone, never to the page.
      afterNextRender(() => this.controlOf(changed)?.focus(), {injector: this.injector});
    } catch (error) {
      const failure = toApiError(error);
      if (failure.status === 412 || (failure.problem && problemSlug(failure.problem) === 'stale-version')) {
        this.reviewDialog().close();
        await this.showConflict();
        return;
      }
      if (failure.problem && problemSlug(failure.problem) === 'recent-sign-in-required') {
        this.reviewDialog().showStepUp();
        return;
      }
      this.saveError.set(
        failure.status === 403
          ? `Only maintainers of ${this.projectName()} and organization admins can change its policy.`
          : saidFor(failure, 'baton did not answer, so the policy is unchanged. Try again in a moment.', {project: this.projectName(), organization: this.organization()}),
      );
    } finally {
      this.saving.set(false);
    }
  }

  /** The control of the first of `fields` in the page: a choice's checked radio, otherwise the field's first box. */
  private controlOf(fields: ReadonlySet<PolicyField>): HTMLElement | undefined {
    return [...this.host.nativeElement.querySelectorAll<HTMLElement>('[data-field]')].find(
      (control) => fields.has(control.dataset['field'] as PolicyField) && !(control instanceof HTMLInputElement && control.type === 'radio' && !control.checked),
    );
  }

  /** The fresh sign-in in a window, keeping the reason the reader typed (ADR 0024, ADR 0043). */
  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.saveError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    this.saveNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your reason is kept; check it and save when ready.`);
    this.reviewDialog().hideStepUp();
  }

  /** Someone saved a newer version meanwhile: say who and what changed, and offer to keep the reader's edits on it. */
  private async showConflict(): Promise<void> {
    const project = this.record();
    const mine = this.policy();
    if (!project || !mine) return;
    try {
      const current = await firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: project.id}}));
      const by = current.created_by?.member?.display_name ?? 'Someone';
      const lines = changedFields(mine.effective, current.effective).map((field) => conflictLine(by, field, mine.effective, current.effective));
      this.conflict.set({policy: current, lines});
    } catch (error) {
      this.saveError.set(saidFor(toApiError(error), problemSentence({type: 'stale-version', title: '', status: 412})));
    }
  }

  protected conflictHeading(): string {
    const conflict = this.conflict();
    if (!conflict) return '';
    const by = conflict.policy.created_by?.member?.display_name ?? 'Someone';
    return `${by} saved version ${conflict.policy.version} while you were editing`;
  }

  /** Takes the newer version as the base and applies the reader's changed fields on top of it. */
  protected rebase(): void {
    const conflict = this.conflict();
    const form = this.form();
    const mine = this.policy();
    if (!conflict || !form || !mine) return;
    const edits = changedFields(mine.effective, form);
    const next = clone(conflict.policy.effective);
    for (const field of edits) (next as unknown as Record<string, unknown>)[field] = JSON.parse(JSON.stringify(form[field]));
    this.policy.set(conflict.policy);
    this.form.set(next);
    this.patternDrafts.set({exempt_paths: null, shared_paths: null});
    this.overridden.set(new Set([...conflict.policy.overrides.filter((field): field is PolicyField => (POLICY_FIELDS as readonly string[]).includes(field)), ...edits]));
    this.conflict.set(null);
  }

  protected async openHistory(): Promise<void> {
    this.historyOpen.set(true);
    this.shownVersion.set(null);
    const project = this.record();
    if (!project) return;
    try {
      const page = await firstValueFrom(this.api.get('/v1/projects/{projectId}/policy/versions', {path: {projectId: project.id}, query: {limit: 100}}));
      this.versions.set([...page.items].sort((a, b) => b.version - a.version));
    } catch {
      this.versions.set([]);
    }
  }

  protected versionWords(field: PolicyField, version: Policy): string {
    return valueWords(field, version.effective);
  }

  /** The route guard asks before leaving with unsaved changes. */
  confirmLeave(): Promise<boolean> | boolean {
    const changes = this.changes().length;
    if (!changes) return true;
    this.leaveDialog().nativeElement.showModal();
    return new Promise((resolve) => (this.leaveResolve = resolve));
  }

  protected leave(answer: boolean): void {
    this.leaveDialog().nativeElement.close();
    this.leaveResolve?.(answer);
    this.leaveResolve = null;
  }

  protected readonly count = count;
}

/** "acme/fee-engine" for each repository source of the project, its host left out. */
function repositoryNamesOf(bindings: readonly SourceBinding[]): string[] {
  return bindings.filter((binding) => binding.source.kind === 'git').map((binding) => binding.source.display_url.replace(/^[a-z0-9.-]+\.[a-z]{2,}\//i, ''));
}
