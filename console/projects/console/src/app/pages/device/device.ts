import {Component, ViewEncapsulation, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, BusyButton, Clock, Icon, READER_TIME_ZONE, absoluteTime, problemSlug, relativeTime, type DeviceApprovalView} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Preferences} from '../../core/preferences';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {normalizeCode, platformWords, spokenCode} from './device-model';

type Stage =
  | {readonly kind: 'entry'; readonly wrong: string | null}
  | {readonly kind: 'loading'}
  | {readonly kind: 'ready'; readonly view: DeviceApprovalView}
  | {readonly kind: 'approved'; readonly view: DeviceApprovalView; readonly name: string; readonly until: string | null}
  | {readonly kind: 'denied'}
  | {readonly kind: 'expired'; readonly at: string | null}
  | {readonly kind: 'locked'}
  | {readonly kind: 'used'; readonly at: string | null}
  | {readonly kind: 'error'; readonly text: string};

/**
 * Approve a device (console.md): the guard against a phished code. It shows what to compare (the code, the device,
 * where and when it asked), offers Deny first (C-FE-03), and for admin rights (`baton login --admin`) asks an admin
 * for a sign-in under 15 minutes old (ADR 0024). A gate like sign-in, behind sign-in, with no console around it.
 */
@Component({
  selector: 'bt-device-page',
  imports: [Banner, BusyButton, Icon, RouterLink],
  templateUrl: './device.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/device.css',
  // A gate outside the console's shell: the lockup follows the theme through :root rules, so its styles are global.
  encapsulation: ViewEncapsulation.None,
})
export class DevicePage {
  /** Query parameter: the user code from the CLI's link. */
  readonly code = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly router = inject(Router);
  private readonly stepUp = inject(StepUp);

  protected readonly stage = signal<Stage>({kind: 'entry', wrong: null});
  protected readonly entry = signal('');
  protected readonly entryError = signal<string | null>(null);
  protected readonly deviceName = signal('');
  /** The answer baton records now: only its button works, and the other waits for baton's answer. */
  protected readonly busy = signal<'approve' | 'deny' | null>(null);
  protected readonly stepUpShown = signal(false);
  protected readonly notice = signal<string | null>(null);
  protected readonly actionError = signal<string | null>(null);
  private key = newIdempotencyKey();

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly view = computed(() => {
    const stage = this.stage();
    return stage.kind === 'ready' ? stage.view : null;
  });
  protected readonly admin = computed(() => this.view()?.purpose === 'admin');
  protected readonly spoken = computed(() => (this.view() ? spokenCode(this.view()!.user_code) : ''));
  protected readonly platform = computed(() => (this.view() ? platformWords(this.view()!.platform) : ''));
  /** "10:41, from Spain" */
  protected readonly asked = computed(() => {
    const view = this.view();
    if (!view) return '';
    const from = view.ip_country ? `, from ${view.ip_country}` : '';
    return `${absoluteTime(new Date(view.created_at), this.clock.now(), this.zone)}${from}`;
  });
  /** "10:51, in 9 min" */
  protected readonly ends = computed(() => {
    const view = this.view();
    if (!view) return '';
    const now = this.clock.now();
    const ends = new Date(view.expires_at);
    return `${absoluteTime(ends, now, this.zone)}, ${relativeTime(ends, now)}`;
  });
  /** "Ana Ruiz, in Acme" or "Lea Park, an Acme admin" */
  protected readonly account = computed(() => {
    const me = this.session.me();
    if (!me) return '';
    return me.member.org_role === 'admin' ? `${me.member.display_name}, an ${me.organization.name} admin` : `${me.member.display_name}, in ${me.organization.name}`;
  });
  /** The organization's admins by name, for a member who cannot approve admin rights. */
  protected readonly admins = signal<readonly string[]>([]);
  protected readonly adminNames = computed(() => {
    const names = this.admins();
    const organization = this.organization();
    if (!names.length) return `an ${organization} admin`;
    const list = names.length > 1 ? `${names.slice(0, -1).join(', ')} or ${names[names.length - 1]}` : names[0];
    return `${list}, ${organization}’s ${names.length > 1 ? 'admins' : 'admin'}`;
  });
  protected readonly rightsUntil = computed(() => absoluteTime(new Date(this.clock.now().getTime() + 3600_000), this.clock.now(), this.zone));
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  /** An admin request that this reader can never approve: not an admin, or the device is not signed in yet. */
  protected readonly blocked = computed<'not-admin' | 'no-device' | null>(() => {
    const view = this.view();
    if (!view || view.purpose !== 'admin') return null;
    if (!this.session.isAdmin()) return 'not-admin';
    if (!view.reuses_device) return 'no-device';
    return null;
  });
  protected readonly needsStepUp = computed(() => this.admin() && !this.blocked() && !this.session.freshForAdmin());

  constructor() {
    // The reader's theme, which the shell applies elsewhere: this gate has no shell around it.
    inject(Preferences);
    effect(() => {
      const code = this.code();
      untracked(() => {
        if (!code) {
          this.stage.set({kind: 'entry', wrong: null});
          return;
        }
        const normalized = normalizeCode(code);
        if (!normalized) {
          this.entry.set(code);
          this.stage.set({kind: 'entry', wrong: code});
          return;
        }
        void this.load(normalized);
      });
    });
  }

  protected continue(event: Event): void {
    event.preventDefault();
    const normalized = normalizeCode(this.entry());
    if (!normalized) {
      this.entryError.set('Enter the 8 letters your terminal shows; the hyphen is optional.');
      return;
    }
    this.entryError.set(null);
    void this.router.navigate([], {queryParams: {code: normalized}});
  }

  private async load(code: string): Promise<void> {
    this.stage.set({kind: 'loading'});
    this.actionError.set(null);
    this.stepUpShown.set(false);
    this.notice.set(null);
    try {
      const view = await firstValueFrom(this.api.get('/v1/auth/device/requests/{userCode}', {path: {userCode: code}}));
      if (view.state === 'used') return this.stage.set({kind: 'used', at: view.used_at ?? null});
      if (view.locked) return this.stage.set({kind: 'locked'});
      if (view.state === 'denied') return this.stage.set({kind: 'denied'});
      if (view.state === 'expired' || new Date(view.expires_at).getTime() <= this.clock.now().getTime()) {
        this.stage.set({kind: 'expired', at: view.expires_at});
        return;
      }
      if (view.purpose === 'admin' && !this.session.isAdmin()) void this.loadAdmins();
      this.deviceName.set(view.reuses_device?.name ?? view.device_name);
      this.key = newIdempotencyKey();
      this.stage.set({kind: 'ready', view});
    } catch (error) {
      this.stage.set(this.failed(toApiError(error), code));
    }
  }

  private failed(failure: ApiError, code: string): Stage {
    const slug = failure.problem ? problemSlug(failure.problem) : null;
    if (failure.status === 404) {
      this.entry.set(code);
      return {kind: 'entry', wrong: code};
    }
    if (slug === 'expired-token' || failure.status === 410) return {kind: 'expired', at: null};
    if (failure.status === 429 || slug === 'access-denied') return {kind: 'locked'};
    if (failure.status === 409) return {kind: 'used', at: null};
    if (failure.unreachable) return {kind: 'error', text: 'baton is not answering. Your terminal keeps waiting; try again in a moment.'};
    return {kind: 'error', text: `baton could not read this sign-in (${slug ?? failure.status}). Run baton login again if it keeps failing.`};
  }

  protected async answer(approve: boolean): Promise<void> {
    const view = this.view();
    if (!view) return;
    if (approve && this.needsStepUp()) {
      this.stepUpShown.set(true);
      return;
    }
    const name = this.deviceName().trim() || view.device_name;
    this.busy.set(approve ? 'approve' : 'deny');
    this.actionError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/auth/device/approve', {
          body: {user_code: view.user_code, approve, ...(approve && view.purpose !== 'admin' ? {device_name: name} : {})},
          idempotencyKey: this.key,
        }),
      );
      this.stage.set(approve ? {kind: 'approved', view, name: view.purpose === 'admin' ? view.reuses_device?.name ?? name : name, until: view.purpose === 'admin' ? this.rightsUntil() : null} : {kind: 'denied'});
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (slug === 'recent-sign-in-required') {
        this.stepUpShown.set(true);
      } else if (failure.status === 403 && view.purpose === 'admin') {
        this.actionError.set(`Only ${this.organization()} admins can approve this.`);
      } else if (failure.status === 404 || failure.status === 409 || failure.status === 429 || failure.status === 410 || slug === 'expired-token' || slug === 'access-denied') {
        this.stage.set(this.failed(failure, view.user_code));
      } else {
        this.actionError.set(failure.unreachable ? 'baton did not answer, so nothing was approved. Try again in a moment.' : `baton could not record your answer (${slug ?? failure.status}). Try again.`);
      }
    } finally {
      this.busy.set(null);
    }
  }

  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.actionError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    this.stepUpShown.set(false);
    this.notice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Check the code once more, then approve.`);
  }

  protected readonly stageWrong = computed(() => {
    const stage = this.stage();
    return stage.kind === 'entry' ? stage.wrong : null;
  });
  /** The field still holds the code no sign-in waits for, so it stays marked and described by the refusal. */
  protected readonly stillWrong = computed(() => !!this.stageWrong() && this.entry() === this.stageWrong());
  protected readonly approved = computed(() => {
    const stage = this.stage();
    return stage.kind === 'approved' ? stage : null;
  });
  protected readonly usedAt = computed(() => {
    const stage = this.stage();
    return stage.kind === 'used' && stage.at ? this.time(stage.at) : null;
  });
  protected readonly expiredAt = computed(() => {
    const stage = this.stage();
    return stage.kind === 'expired' && stage.at ? this.time(stage.at) : null;
  });
  protected readonly errorText = computed(() => {
    const stage = this.stage();
    return stage.kind === 'error' ? stage.text : '';
  });

  private async loadAdmins(): Promise<void> {
    const page = await firstValueFrom(this.api.get('/v1/members', {query: {status: 'active', limit: 500}})).catch(() => null);
    this.admins.set((page?.items ?? []).filter((member) => member.kind === 'person' && member.org_role === 'admin').map((member) => member.display_name).sort((a, b) => a.localeCompare(b)));
  }

  /** "Nov 2": the day only, for "You signed in ana-mbp before, on Nov 2." */
  protected day(at: string): string {
    return this.time(at).replace(/, \d\d:\d\d$/, '');
  }

  protected time(at: string): string {
    return absoluteTime(new Date(at), this.clock.now(), this.zone);
  }

  protected deviceSince(view: DeviceApprovalView): string {
    const device = view.reuses_device;
    return device?.created_at ? `${device.name}, signed in ${this.day(device.created_at)}` : device?.name ?? '';
  }
}
