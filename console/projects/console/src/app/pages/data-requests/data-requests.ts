import {HttpClient} from '@angular/common/http';
import {Component, DestroyRef, computed, inject, signal, viewChild, input} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {Avatar,
  BusyButton,
  CopyDetails,
  Banner,
  FailureLine,
  Clock,
  Icon,
  PageHeader,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Skeleton,
  StateChip,
  Toasts,
  absoluteTime,
  chipFor,
  count,
  firstName,
  problemSlug,
  said,
  saidFor,
  type DataRequest, type Said, type Trail} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {dataContext, doneOrDue, exportFileName, exportStatus, latestExport, ownRequests, toApprove} from './data-requests-model';

const RETRY_MS = 10_000;

/**
 * Data requests (console.md): a copy of the reader's data, downloaded once within 24 hours (D55, ADR 0025), an
 * erasure request explained before it is asked, and, for admins, the erasures to approve or refuse after a fresh
 * sign-in (ADR 0024).
 */
@Component({
  selector: 'bt-data-requests-page',
  imports: [BusyButton, CopyDetails, Avatar, Banner, FailureLine, Icon, PageHeader, ReasonDialog, Skeleton, StateChip],
  templateUrl: './data-requests.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/data-requests.css',
})
export class DataRequestsPage {
  /** Your data (the reader's own) or the organization's Data requests, from the route (console.md, D245). */
  readonly scope = input<'mine' | 'everyone'>('mine');
  protected readonly trail = computed<Trail>(() =>
    this.scope() === 'everyone' ? [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, icon: 'building-2'}] : [{label: 'You', icon: 'user'}],
  );
  private readonly api = inject(BatonApi);
  private readonly http = inject(HttpClient);
  protected readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly stepUp = inject(StepUp);
  private readonly erasureDialog = viewChild.required<ReasonDialog>('erasureDialog');
  private readonly approveDialog = viewChild.required<ReasonDialog>('approveDialog');

  protected readonly requests = signal<readonly DataRequest[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly busy = signal<string | null>(null);
  protected readonly rowError = signal<{id: string; said: string | Said} | null>(null);
  protected readonly pageError = signal<Said | null>(null);
  protected readonly dialogError = signal<string | Said | null>(null);
  protected readonly dialogNotice = signal<string | null>(null);
  protected readonly deciding = signal<{request: DataRequest; approve: boolean} | null>(null);
  private decisionKey = newIdempotencyKey();
  private erasureKey = newIdempotencyKey();
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  private readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly own = computed(() => ownRequests(this.requests() ?? [], this.readerId()));
  protected readonly approvals = computed(() => (this.session.isAdmin() ? toApprove(this.requests() ?? [], this.readerId()) : []));
  protected readonly status = computed(() => latestExport(this.own(), this.clock.now()));
  protected readonly context = computed(() => {
    if (this.failure() && !this.requests()) return 'baton could not load your data requests';
    if (!this.requests()) return 'Loading your data requests…';
    return dataContext({own: this.own(), status: this.status(), waiting: this.approvals().length, legalHold: this.legalHold(), organization: this.organization()}, this.clock.now(), this.zone);
  });
  protected readonly exportBusy = computed(() => this.status().kind === 'preparing');
  protected readonly erasureOpen = computed(() => this.own().some((request) => request.kind === 'erasure' && ['requested', 'approved', 'running'].includes(request.state)));
  protected readonly retention = computed(() => this.session.me()?.organization.retention_months ?? 13);
  protected readonly legalHold = computed(() => this.session.me()?.organization.legal_hold ?? false);
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly chip = (request: DataRequest) => chipFor('data-request', request.state);
  protected readonly kindWord = (request: DataRequest) => (request.kind === 'export' ? 'A copy of my data' : 'Erase my personal data');
  protected readonly rowStatus = (request: DataRequest) => exportStatus(request, this.clock.now());
  protected readonly doneOrDue = (request: DataRequest) => doneOrDue(request, this.clock.now(), this.zone);
  protected readonly time = (at: string) => absoluteTime(new Date(at), this.clock.now(), this.zone);
  /** "Dec 19": the day a request was asked, for the requests to approve. */
  protected readonly day = (at: string) => this.time(at).replace(/, \d\d:\d\d$/, '');

  constructor() {
    void this.load();
    const subscription = inject(LiveStream)
      .on('data_request.', 'inbox.')
      .subscribe(() => void this.load());
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  protected async load(): Promise<void> {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    try {
      const page = await firstValueFrom(this.api.get('/v1/data-requests', {query: {limit: 200}}));
      this.requests.set(page.items);
      this.failure.set(null);
    } catch (error) {
      this.failure.set(toApiError(error));
      this.retryTimer = setTimeout(() => void this.load(), RETRY_MS);
    }
  }

  protected async askForCopy(): Promise<void> {
    this.busy.set('export');
    this.pageError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/data-requests', {body: {kind: 'export'}, idempotencyKey: newIdempotencyKey()}));
      this.toasts.show('Preparing your copy. It is ready within 1 hour; you get an inbox notice.');
      await this.load();
    } catch (error) {
      this.pageError.set(this.sentence(toApiError(error), 'baton could not ask for your copy. Try again in a moment.'));
    } finally {
      this.busy.set(null);
    }
  }

  /** Fetches the one-time link right before the download and streams the file with it; the link is never shown. */
  protected async download(request: DataRequest): Promise<void> {
    this.busy.set(request.id);
    this.rowError.set(null);
    try {
      const link = await firstValueFrom(this.api.post('/v1/data-requests/{dataRequestId}:link', {path: {dataRequestId: request.id}, idempotencyKey: newIdempotencyKey()}));
      const file = await firstValueFrom(this.http.get(link.url, {responseType: 'blob'}));
      const objectUrl = URL.createObjectURL(file);
      const anchor = document.createElement('a');
      anchor.href = objectUrl;
      anchor.download = exportFileName(this.organization(), this.clock.now());
      anchor.click();
      URL.revokeObjectURL(objectUrl);
      this.toasts.show('Downloaded. baton deleted its copy; ask for a new one any time.');
      await this.load();
    } catch (error) {
      const failure = toApiError(error);
      this.rowError.set({
        id: request.id,
        said:
          failure.status === 404
            ? 'This copy is no longer available: it was downloaded or its 24 hours passed. Ask for a new one.'
            : this.sentence(failure, 'baton could not start the download. Try again in a moment.'),
      });
      await this.load();
    } finally {
      this.busy.set(null);
    }
  }

  protected openErasure(): void {
    this.dialogError.set(null);
    this.erasureKey = newIdempotencyKey();
    this.erasureDialog().open();
  }

  protected async askErasure(result: ReasonDialogResult): Promise<void> {
    this.busy.set('erasure');
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/data-requests', {body: {kind: 'erasure', ...(result.reason ? {reason: result.reason} : {})}, idempotencyKey: this.erasureKey}));
      this.erasureDialog().close();
      this.toasts.show('Erasure asked. An admin answers within 30 days.');
      await this.load();
    } catch (error) {
      this.dialogError.set(this.sentence(toApiError(error), 'baton could not send your request. Try again in a moment.'));
    } finally {
      this.busy.set(null);
    }
  }

  protected openDecision(request: DataRequest, approve: boolean): void {
    this.deciding.set({request, approve});
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.decisionKey = newIdempotencyKey();
    queueMicrotask(() => this.approveDialog().open());
  }

  protected async decide(result: ReasonDialogResult): Promise<void> {
    const deciding = this.deciding();
    if (!deciding) return;
    this.busy.set('decision');
    this.dialogError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/data-requests/{dataRequestId}:approve', {
          path: {dataRequestId: deciding.request.id},
          body: {approve: deciding.approve, ...(result.reason ? {reason: result.reason} : {})},
          idempotencyKey: this.decisionKey,
        }),
      );
      this.approveDialog().close();
      const name = deciding.request.member.display_name;
      this.toasts.show(deciding.approve ? `Erasure approved for ${name}.` : `Erasure refused for ${name}. ${firstName(name)} is told in the inbox, with your reason.`);
      await this.load();
    } catch (error) {
      const failure = toApiError(error);
      if (failure.problem && problemSlug(failure.problem) === 'recent-sign-in-required') {
        this.approveDialog().showStepUp();
        return;
      }
      this.dialogError.set(this.sentence(failure, 'baton could not record your decision. Try again in a moment.'));
    } finally {
      this.busy.set(null);
    }
  }

  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.dialogError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    const verb = this.deciding()?.approve ? 'approve' : 'refuse';
    this.dialogNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your reason is kept; check it and ${verb} when ready.`);
    this.approveDialog().hideStepUp();
  }

  private sentence(failure: ApiError, fallback: string): Said {
    if (failure.unreachable) return said(fallback);
    if (failure.problem && problemSlug(failure.problem) === 'legal-hold') return said(`${this.organization()} is under a legal hold, so erasure waits until an admin lifts it. Exports still work.`);
    return saidFor(failure, fallback, {organization: this.organization(), now: this.clock.now(), zone: this.zone});
  }

  protected readonly count = count;
  protected readonly firstName = firstName;
}
