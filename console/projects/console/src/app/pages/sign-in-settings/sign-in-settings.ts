import {Component, DestroyRef, ElementRef, Injector, InjectionToken, afterNextRender, computed, effect, inject, signal, untracked, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {
  BusyButton,
  CopyDetails,
  Banner,
  Clock,
  CopyValue,
  Empty,
  Icon,
  PageHeader,
  READER_TIME_ZONE,
  ReasonDialog,
  Skeleton,
  StateChip,
  Toasts,
  absoluteTime,
  problemSentence,
  problemSlug,
  said,
  type IdentityProvider,
  type IdentityProviderTest,
  type Member,
  type Said,
  type SignInSettings,
  type Trail,
} from 'baton-ui';
import {BatonApi, everyPage, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {DomainsSection} from './domains-section';
import {GroupsSection} from './groups-section';
import {LinksSection} from './links-section';
import {RulesSection} from './rules-section';
import {PROVIDER_TEST_CHANNEL, SignInChanges, type SignInChange} from './sign-in-changes';
import {
  KINDS,
  contextLine,
  createPayload,
  formErrors,
  formOf,
  keepEdits,
  kindWords,
  nextStep,
  noticeTone,
  secretWords,
  stagedFields,
  stepChip,
  stepWords,
  testChip,
  updatePayload,
  wouldLines,
  type FormErrors,
  type NextStep,
  type ProviderForm,
} from './sign-in-settings-model';

/** Opens the test sign-in's window; tests replace it. It opens blank in the click, so no pop-up blocker stops it. */
export const OPEN_TEST_WINDOW = new InjectionToken<() => Window | null>('OPEN_TEST_WINDOW', {
  factory: () => () => window.open('about:blank', 'baton-provider-test', 'popup,width=520,height=720'),
});

const POLL_MS = 2000;
const POLL_LIMIT_MS = 10 * 60_000;

const emptyForm = (organization: string): ProviderForm => ({
  kind: 'entra_id',
  name: `${organization} Entra ID`,
  tenant_id: '',
  workspace_domain: '',
  issuer: '',
  client_id: '',
  client_secret: '',
  client_secret_ends_on: '',
  groups_from: 'groups',
  groups_claim: 'groups',
  reason: '',
});

const SHORT_NAME: Record<ProviderForm['kind'], string> = {entra_id: 'Entra ID', google_workspace: 'Google', oidc: 'sign-in'};

/**
 * Organization › Sign-in (ADR 0049, ADR 0051, R61): how the organization's people sign in, set up by its admins.
 * The page reads getSignInSettings once and answers its one question, "who signs us in, and does it work?", in
 * the order an admin sets it up: the provider, its test, verified domains, teams from groups, moving people over,
 * and the rules (required, break-glass admins, the suspension window). Every change goes through one dialog with
 * its consequences and the reason the API journals, after a sign-in under 15 minutes old.
 */
@Component({
  selector: 'bt-sign-in-settings',
  imports: [BusyButton, CopyDetails, Banner, CopyValue, DomainsSection, Empty, GroupsSection, Icon, LinksSection, PageHeader, ReasonDialog, RulesSection, Skeleton, StateChip],
  providers: [SignInChanges],
  templateUrl: './sign-in-settings.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/sign-in-settings.css',
})
export class SignInSettingsPage {
  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly stepUp = inject(StepUp);
  protected readonly changes = inject(SignInChanges);
  private readonly openTestWindow = inject(OPEN_TEST_WINDOW);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly dialog = viewChild<ReasonDialog>('changeDialog');

  protected readonly settings = signal<SignInSettings | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly members = signal<readonly Member[]>([]);

  /** The provider form: closed, adding one, or changing the provider's settings. */
  protected readonly formMode = signal<'create' | 'change' | null>(null);
  protected readonly form = signal<ProviderForm>(emptyForm('your organization'));
  protected readonly shownErrors = signal<FormErrors>({});

  /** The test this admin started or may read; null shows the provider's last test summary only. */
  protected readonly test = signal<IdentityProviderTest | null>(null);
  protected readonly testNotice = signal<string | null>(null);
  protected readonly testBusy = signal(false);
  private polling: ReturnType<typeof setInterval> | null = null;
  private pollingSince = 0;
  private testWindow: Window | null = null;

  protected readonly dialogBusy = signal(false);
  protected readonly dialogError = signal<string | Said | null>(null);
  protected readonly dialogNotice = signal<string | null>(null);
  private dialogKey = newIdempotencyKey();

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.organization()} organization`, link: '/org/people'}]);
  protected readonly admin = computed(() => this.session.isAdmin());
  protected readonly provider = computed(() => this.settings()?.provider ?? null);
  protected readonly deploymentName = computed(() => this.settings()?.deployment_provider.name ?? this.session.meta()?.auth.identity_provider_name ?? 'the deployment’s provider');
  protected readonly next = computed<NextStep>(() => {
    const settings = this.settings();
    if (!settings || this.formMode()) return null;
    return nextStep(settings, this.clock.now());
  });
  protected readonly context = computed(() => {
    const settings = this.settings();
    if (settings) return contextLine(settings, this.organization());
    if (this.failure()) return this.denied() ? `Only ${this.organization()} admins see how it signs in` : 'baton could not load the sign-in settings';
    return 'Loading the sign-in settings…';
  });
  protected readonly denied = computed(() => {
    const failure = this.failure();
    return !!failure && (failure.status === 403 || failure.status === 404);
  });
  protected readonly notices = computed(() => (this.settings()?.notices ?? []).map((notice) => ({...notice, tone: noticeTone(notice.kind)})));
  protected readonly kinds = KINDS;
  protected readonly kindWords = kindWords;
  protected readonly secret = computed(() => {
    const provider = this.provider();
    return provider ? secretWords(provider.settings.client_secret, this.clock.now(), this.zone) : '';
  });
  protected readonly staged = computed(() => {
    const provider = this.provider();
    return provider ? stagedFields(provider) : [];
  });
  protected readonly stagedLine = computed(() => {
    const fields = this.staged();
    if (!fields.length) return null;
    const what = fields.length === 1 ? fields[0] : `${fields.slice(0, -1).join(', ')} and ${fields.at(-1)}`;
    return `Your change to ${what} waits for a test. Sign-in keeps the live settings until a test of the change passes.`;
  });
  protected readonly groupsWords = computed(() => {
    const provider = this.provider();
    if (!provider) return '';
    const settings = provider.settings;
    if (provider.kind === 'google_workspace') return 'None: Google Workspace sends no groups at sign-in, so teams are set in baton';
    if (settings.groups_from === 'roles') return 'App roles (the roles claim)';
    if (settings.groups_from === 'groups') return 'Group object ids (the groups claim)';
    if (settings.groups_from === 'claim') return `The ${settings.groups_claim ?? 'groups'} claim`;
    return 'None: teams are set in baton';
  });
  protected readonly lastTestLine = computed(() => {
    const provider = this.provider();
    const last = provider?.last_test;
    if (!provider || !last) return 'Never tested';
    const at = last.ended_at ? ` at ${this.time(last.ended_at)}` : '';
    const of = last.of === 'staged' ? ' of the saved changes' : '';
    if (last.state === 'passed') {
      const until = provider.turn_on_until && provider.status !== 'on' ? `; Turn on is offered until ${this.time(provider.turn_on_until)}` : '';
      return `Passed${of}${at}${until}`;
    }
    if (last.state === 'failed') return `Failed${of}${last.failed_step ? ` at “${stepWords(last.failed_step, provider.name)}”` : ''}${at}`;
    if (last.state === 'expired') return `Ran out${of}${at}: no sign-in came back within 10 minutes`;
    return `Waiting for a sign-in${of}`;
  });
  protected readonly testChipOf = testChip;
  protected readonly stepChipOf = stepChip;
  protected readonly stepWordsOf = (step: IdentityProviderTest['steps'][number]['step']) => stepWords(step, this.provider()?.name ?? 'the provider');
  protected readonly would = computed(() => {
    const test = this.test();
    return test && test.state === 'passed' ? wouldLines(test, this.organization()) : [];
  });
  protected readonly subjectLabel = computed(() => (this.provider()?.kind === 'entra_id' ? 'Object id (oid)' : 'Subject (sub)'));
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  /** A fresh sign-in goes to the provider this session came through (ADR 0049 decision 11). */
  protected readonly signInName = computed(() => this.session.me()?.principal.signed_in_through?.name ?? this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly time = (at: string) => absoluteTime(new Date(at), this.clock.now(), this.zone);

  constructor() {
    void this.load();
    effect(() => {
      // Every accepted change, from any section, reads the settings again.
      if (this.changes.saved()) untracked(() => void this.load());
    });
    effect(() => {
      const change = this.changes.asked();
      if (!change) return;
      untracked(() => this.openDialog());
    });
    const channel = new BroadcastChannel(PROVIDER_TEST_CHANNEL);
    channel.onmessage = () => void this.readTest();
    inject(DestroyRef).onDestroy(() => {
      channel.close();
      this.stopPolling();
    });
  }

  async load(): Promise<void> {
    try {
      const [answer, people] = await Promise.all([
        firstValueFrom(this.api.get('/v1/organization/sign-in')),
        // Every active member, so the break-glass admins and the people to move are all there (500 a page).
        everyPage((cursor) => this.api.get('/v1/members', {query: {status: 'active', limit: 500, cursor}})).catch(() => null),
      ]);
      const before = this.provider();
      this.settings.set(answer);
      this.keepFormEdits(before, answer.provider);
      if (people) this.members.set(people);
      this.failure.set(null);
      void this.readLastTest(answer.provider);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  /** The provider form, open while another admin saved the provider: it keeps this admin's edits over their change. */
  private keepFormEdits(before: IdentityProvider | null, now: IdentityProvider | null): void {
    if (this.formMode() !== 'change' || !before || !now || before.version === now.version) return;
    this.form.update((edited) => keepEdits(formOf(before), formOf(now), edited));
  }

  /** The provider's last test in full, when this admin started it (getIdentityProviderTest answers only them). */
  private async readLastTest(provider: IdentityProvider | null): Promise<void> {
    const last = provider?.last_test;
    if (!provider || !last || this.test()?.id === last.id) return;
    try {
      const test = await firstValueFrom(this.api.get('/v1/organization/identity-providers/{providerId}/tests/{testId}', {path: {providerId: provider.id, testId: last.id}}));
      this.test.set(test);
      if (test.state === 'waiting_for_sign_in') this.startPolling();
    } catch {
      // Another admin's test: the provider's summary line says how it ended.
    }
  }

  // ---------------------------------------------------------------- the header's one primary action

  protected act(step: Exclude<NextStep, null>): void {
    if (step.kind === 'add') this.openForm('create');
    else if (step.kind === 'test') this.startTest();
    else this.askTurnOn();
  }

  // ---------------------------------------------------------------- the provider form

  protected openForm(mode: 'create' | 'change'): void {
    const provider = this.provider();
    this.form.set(mode === 'change' && provider ? formOf(provider) : emptyForm(this.organization()));
    this.shownErrors.set({});
    this.formMode.set(mode);
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('#sp-form-title')?.focus(), {injector: this.injector});
  }

  protected closeForm(): void {
    this.formMode.set(null);
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('#sp-provider-title')?.focus(), {injector: this.injector});
  }

  protected set<K extends keyof ProviderForm>(key: K, value: ProviderForm[K]): void {
    this.form.update((form) => {
      const next = {...form, [key]: value};
      // A new kind gets its own default name and groups, unless the admin typed a name of their own.
      if (key === 'kind') {
        const kind = value as ProviderForm['kind'];
        const defaultName = (one: ProviderForm['kind']) => `${this.organization()} ${SHORT_NAME[one] === 'sign-in' ? 'sign-in' : SHORT_NAME[one]}`;
        if (form.name === defaultName(form.kind)) next.name = defaultName(kind);
        next.groups_from = kind === 'entra_id' ? 'groups' : kind === 'oidc' ? 'claim' : 'none';
      }
      return next;
    });
    if (this.shownErrors()[key]) this.shownErrors.update((errors) => ({...errors, [key]: undefined}));
  }

  protected submitForm(event: Event): void {
    event.preventDefault();
    const mode = this.formMode();
    const provider = this.provider();
    if (!mode) return;
    const errors = formErrors(this.form(), mode);
    this.shownErrors.set(errors);
    const first = Object.keys(errors)[0];
    if (first) {
      afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>(`#sp-${first}`)?.focus(), {injector: this.injector});
      return;
    }
    const form = this.form();
    if (mode === 'create') {
      this.changes.ask({
        heading: `Add ${form.name.trim()}?`,
        consequences: [
          'It starts off: nobody signs in through it until a test passes and you turn it on.',
          'baton encrypts the client secret and never shows it again, only its last 4 characters.',
        ],
        actionLabel: 'Add the provider',
        busyLabel: 'Adding…',
        safeLabel: 'Keep editing',
        tone: 'primary',
        reason: true,
        fresh: true,
        send: (reason, key) => this.api.post('/v1/organization/identity-providers', {body: createPayload({...form, reason}), idempotencyKey: key}),
        done: () => {
          this.formMode.set(null);
          return `${form.name.trim()} added. Test it next.`;
        },
      });
      return;
    }
    if (!provider) return;
    const body = updatePayload({...form, reason: 'the reason follows'}, provider);
    const changed = Object.keys(body).filter((key) => key !== 'reason');
    if (!changed.length) {
      this.closeForm();
      return;
    }
    const staged = provider.status === 'on' && changed.some((key) => key !== 'name' && key !== 'client_secret_ends_on');
    this.changes.ask({
      heading: `Save the changes to ${provider.name}?`,
      consequences: staged
        ? [`${provider.name} is on, so sign-in keeps the live settings until a test of these changes passes.`, 'The name and the secret’s end date apply at once.']
        : provider.status === 'on'
          ? ['They apply at once.']
          : ['They apply at once, and the last test no longer counts: test again before you turn it on.'],
      actionLabel: 'Save the changes',
      busyLabel: 'Saving…',
      safeLabel: 'Keep editing',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.patch('/v1/organization/identity-providers/{providerId}', {path: {providerId: provider.id}, body: updatePayload({...form, reason}, provider), idempotencyKey: key, ifMatch: provider.version}),
      done: () => {
        this.formMode.set(null);
        return staged ? 'Changes saved. Test them to apply them.' : 'Changes saved.';
      },
    });
  }

  protected fieldError(key: keyof ProviderForm): string | null {
    return this.shownErrors()[key] ?? null;
  }

  // ---------------------------------------------------------------- turning on, off and removing

  protected askTurnOn(): void {
    const provider = this.provider();
    if (!provider) return;
    this.changes.ask({
      heading: `Turn on ${provider.name}?`,
      consequences: [
        `The sign-in page sends ${this.organization()}’s people to ${provider.name}, by their email’s verified domain or by ${this.organization()}’s address.`,
        `${this.deploymentName()} keeps signing them in too until you require ${provider.name}.`,
        `Members linked to ${provider.name} who do not sign in with it within ${this.settings()?.policy.suspend_after_days ?? 7} days stop their agents and devices until they do.`,
      ],
      actionLabel: `Turn on ${provider.name}`,
      busyLabel: 'Turning on…',
      safeLabel: 'Keep it off',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/identity-providers/{providerId}:enable', {path: {providerId: provider.id}, body: {reason}, idempotencyKey: key, ifMatch: provider.version}),
      done: () => `${provider.name} is on.`,
      refused: (slug) => (slug === 'transition-not-allowed' ? `Turn on needs a test of the live settings that passed in the last 24 hours. Test ${provider.name} again.` : null),
    });
  }

  protected askTurnOff(): void {
    const provider = this.provider();
    if (!provider) return;
    this.changes.ask({
      heading: `Turn off ${provider.name}?`,
      consequences: [`${this.organization()}’s people sign in with ${this.deploymentName()} again.`, 'Nobody’s agents or devices stop for not signing in with it.', 'Its settings, domains, mappings and links stay for when you turn it on again.'],
      actionLabel: `Turn off ${provider.name}`,
      busyLabel: 'Turning off…',
      safeLabel: 'Keep it on',
      tone: 'danger',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/identity-providers/{providerId}:disable', {path: {providerId: provider.id}, body: {reason}, idempotencyKey: key, ifMatch: provider.version}),
      done: () => `${provider.name} is off. ${this.deploymentName()} signs everyone in.`,
      refused: (slug) => (slug === 'transition-not-allowed' ? `${this.organization()} requires ${provider.name}. Stop requiring it in the sign-in rules first.` : null),
    });
  }

  protected askRemove(): void {
    const provider = this.provider();
    if (!provider) return;
    this.changes.ask({
      heading: `Remove ${provider.name}?`,
      consequences: ['baton wipes its client secret.', 'The record, its linked identities and its mappings stay in the history.', 'You can add a provider again afterwards.'],
      actionLabel: 'Remove the provider',
      busyLabel: 'Removing…',
      safeLabel: 'Keep it',
      tone: 'danger',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/identity-providers/{providerId}:remove', {path: {providerId: provider.id}, body: {reason}, idempotencyKey: key, ifMatch: provider.version}),
      done: () => {
        this.test.set(null);
        return `${provider.name} removed.`;
      },
    });
  }

  // ---------------------------------------------------------------- the test sign-in

  /** Runs in the click: a blank window opens at once, then goes to the provider once baton answers (D346). */
  protected startTest(): void {
    const provider = this.provider();
    if (!provider || this.testBusy()) return;
    this.testNotice.set(null);
    if (!this.session.freshForAdmin()) {
      void this.signInAgainForTest();
      return;
    }
    this.testWindow = this.openWindow();
    this.testBusy.set(true);
    void this.sendTest(provider);
  }

  private async signInAgainForTest(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.testNotice.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press Test sign-in again.');
      return;
    }
    const at = this.session.signedInAt();
    this.testNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Press Test sign-in to start the test.`);
  }

  private async sendTest(provider: IdentityProvider): Promise<void> {
    try {
      const test = await firstValueFrom(this.api.post('/v1/organization/identity-providers/{providerId}:test', {path: {providerId: provider.id}, idempotencyKey: newIdempotencyKey()}));
      this.test.set(test);
      if (test.state === 'waiting_for_sign_in' && test.authorization_url) {
        if (this.testWindow && !this.testWindow.closed) this.testWindow.location.href = test.authorization_url;
        else this.testNotice.set('Your browser blocked the test’s window. Allow pop-ups for baton, or open the sign-in from the link below.');
        this.startPolling();
      } else {
        this.testWindow?.close();
        void this.load();
      }
      this.focusTest();
    } catch (error) {
      this.testWindow?.close();
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (slug === 'recent-sign-in-required') void this.signInAgainForTest();
      else if (slug === 'rate-limited') this.testNotice.set(`baton runs at most 10 tests an hour for ${this.organization()}. Try again in a few minutes.`);
      else this.testNotice.set(failure.unreachable ? 'baton did not answer, so no test started. Try again in a moment.' : `baton could not start the test (${slug ?? failure.status}). Try again.`);
    } finally {
      this.testBusy.set(false);
      this.testWindow = null;
    }
  }

  protected openTestSignIn(url: string): void {
    const opened = this.openWindow();
    if (opened) opened.location.href = url;
  }

  /**
   * The test sign-in's window, cut off from this tab: it opens blank to keep the click's permission to open, so it
   * cannot take noopener, and the provider's pages must not reach back through window.opener.
   */
  private openWindow(): Window | null {
    const opened = this.openTestWindow();
    if (opened) opened.opener = null;
    return opened;
  }

  private startPolling(): void {
    this.stopPolling();
    this.pollingSince = Date.now();
    this.polling = setInterval(() => void this.readTest(), POLL_MS);
  }

  private stopPolling(): void {
    if (this.polling) clearInterval(this.polling);
    this.polling = null;
  }

  private async readTest(): Promise<void> {
    const test = this.test();
    if (!test) return;
    if (Date.now() - this.pollingSince > POLL_LIMIT_MS) this.stopPolling();
    try {
      const next = await firstValueFrom(this.api.get('/v1/organization/identity-providers/{providerId}/tests/{testId}', {path: {providerId: test.provider, testId: test.id}}));
      this.test.set(next);
      if (next.state !== 'waiting_for_sign_in') {
        this.stopPolling();
        void this.load();
        this.focusTest();
      }
    } catch {
      // The next poll tries again; the live stream and the window's message also read it.
    }
  }

  private focusTest(): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('#sp-test-title')?.focus(), {injector: this.injector});
  }

  // ---------------------------------------------------------------- the one dialog for every change

  private openDialog(): void {
    this.dialogKey = newIdempotencyKey();
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    afterNextRender(() => this.dialog()?.open(), {injector: this.injector});
  }

  protected closed(): void {
    this.changes.asked.set(null);
  }

  protected async confirm(reason: string): Promise<void> {
    const change = this.changes.asked();
    const dialog = this.dialog();
    if (!change || !dialog || this.dialogBusy()) return;
    this.dialogBusy.set(true);
    this.dialogError.set(null);
    try {
      const answer = await firstValueFrom(change.send(reason, this.dialogKey));
      const words = change.done(answer);
      dialog.close();
      this.toasts.show(words);
      this.changes.saved.update((value) => value + 1);
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (slug === 'recent-sign-in-required') {
        dialog.showStepUp();
        return;
      }
      if (failure.status === 412) {
        // The request carries the version read when it was asked, so sending it again would fail the same way: the
        // page reads the settings again, the forms keep this admin's edits, and asking again sends the version now.
        dialog.close();
        this.toasts.show('Another admin saved a change first, so yours is not saved. The page shows theirs and keeps your edits: check them, then save again.');
        this.changes.saved.update((value) => value + 1);
        return;
      }
      const own = change.refused?.(slug, failure.status);
      this.dialogError.set(
        own ??
          (failure.unreachable
            ? 'baton did not answer, so nothing changed. Try again in a moment.'
            : failure.problem
              ? said(`${problemSentence(failure.problem, {organization: this.organization()})} Nothing changed.`, failure)
              : `baton refused it (${failure.status}). Nothing changed.`),
      );
    } finally {
      this.dialogBusy.set(false);
    }
  }

  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.dialogError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    this.dialogNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your reason is kept; check it and confirm when ready.`);
    this.dialog()?.hideStepUp();
  }

  /** The change dialog of the page's last asked change, for the template. */
  protected readonly asked = computed<SignInChange | null>(() => this.changes.asked());
}
