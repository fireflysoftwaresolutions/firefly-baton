import {Component, ViewEncapsulation, computed, inject, signal} from '@angular/core';
import {toSignal} from '@angular/core/rxjs-interop';
import {ActivatedRoute} from '@angular/router';
import {map} from 'rxjs';
import {Banner, Icon} from 'baton-ui';
import {toApiError} from '../core/api';
import {pageName} from '../core/page-names';
import {ConsoleSession, safeReturnPath} from '../core/session';

type Notice = {tone: 'warning' | 'danger' | 'info'; heading: string; text: string} | null;

/** Sign in (console.md): one amber button to the identity provider, and what baton records about the reader. */
@Component({
  selector: 'bt-sign-in',
  imports: [Banner, Icon],
  template: `
    <main class="gate" id="main">
      <div class="gate-card">
        <span class="lockup">
          <img class="light" src="/brand/logos/firefly-baton-compact-color.svg" alt="firefly baton" width="206" height="36" />
          <img class="dark" src="/brand/logos/firefly-baton-compact-reversed.svg" alt="firefly baton" width="206" height="36" />
        </span>
        <h1>{{ organization() ? 'Sign in to ' + organization() : 'Sign in to baton' }}</h1>
        @if (notice(); as notice) {
          <bt-banner [tone]="notice.tone" [heading]="notice.heading" [live]="notice.tone === 'info' ? 'status' : 'alert'">{{ notice.text }}</bt-banner>
        }
        <button type="button" class="btn primary block" [disabled]="signingIn() || unreachable()" [attr.aria-busy]="signingIn() || null" (click)="signIn()">
          <bt-icon [name]="signingIn() ? 'refresh-cw' : 'log-in'" />
          {{ signingIn() ? 'Signing you in…' : provider() ? 'Sign in with ' + provider() : 'Sign in' }}
        </button>
        <p class="fine">baton shows who and which agents work on which part of the work. It keeps what sessions report: the parts they claim, times and outcomes; never the contents of your documents or what you type.</p>
      </div>
    </main>
  `,
  styleUrl: './sign-in.css',
  // The gate's lockup follows the theme through :root rules, so its styles are global.
  encapsulation: ViewEncapsulation.None,
})
export class SignIn {
  private readonly session = inject(ConsoleSession);
  private readonly route = inject(ActivatedRoute);
  protected readonly signingIn = signal(false);
  protected readonly unreachable = signal(false);
  private readonly params = toSignal(this.route.queryParamMap.pipe(map((params) => params)));

  protected readonly organization = computed(() => this.session.meta()?.organization?.name ?? null);
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly returnTo = computed(() => safeReturnPath(this.params()?.get('return_to')));
  protected readonly notice = computed<Notice>(() => {
    if (this.unreachable()) return {tone: 'danger', heading: 'baton is not answering', text: 'Your agents keep working. Try again in a moment.'};
    const params = this.params();
    const provider = this.provider() ?? 'Your identity provider';
    const organization = this.organization() ?? 'your organization';
    switch (params?.get('problem')) {
      case 'access-denied':
        return {tone: 'danger', heading: `${provider} did not sign you in`, text: 'It answered “access denied”. Try again, or ask your admin if it keeps happening.'};
      case 'membership-inactive':
        return {tone: 'danger', heading: `Your membership of ${organization} is not active`, text: `Ask an ${organization} admin to reactivate it.`};
      case 'expired-token':
        return {tone: 'danger', heading: 'The sign-in took too long', text: 'It expired before it finished. Sign in again.'};
      case 'bad-request':
        return {tone: 'danger', heading: 'The sign-in did not complete', text: 'Sign in again; if it keeps happening, ask your admin.'};
      default:
        break;
    }
    const ended = params?.get('ended');
    const back = pageName(this.returnTo());
    if (ended === 'absolute') return {tone: 'info', heading: 'You were signed out after 12 hours', text: `Sign in again to go back to ${back}.`};
    if (ended === 'idle') return {tone: 'info', heading: 'You were signed out after 8 hours without activity', text: `Sign in again to go back to ${back}.`};
    if (ended) return {tone: 'info', heading: 'Your session ended', text: `Sign in again to go back to ${back}.`};
    if (params?.get('signed_out')) return {tone: 'info', heading: 'You signed out', text: 'Your agents keep working with their own sign-in.'};
    return null;
  });

  constructor() {
    this.session.loadMeta().subscribe({
      error: (error: unknown) => {
        const failure = toApiError(error);
        if (failure.unreachable || failure.status >= 500) this.unreachable.set(true);
      },
    });
  }

  protected signIn(): void {
    this.signingIn.set(true);
    this.session.signIn(this.returnTo());
  }
}
