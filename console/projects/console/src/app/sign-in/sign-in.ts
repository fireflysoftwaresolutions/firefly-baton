import {Component, computed, inject, signal} from '@angular/core';
import {toSignal} from '@angular/core/rxjs-interop';
import {ActivatedRoute} from '@angular/router';
import {map} from 'rxjs';
import {Banner} from 'baton-ui';
import {toApiError} from '../core/api';
import {pageName} from '../core/page-names';
import {ConsoleSession, safeReturnPath} from '../core/session';

type Notice = {tone: 'warning' | 'danger' | 'info'; text: string} | null;

/** Sign in (console.md): one amber button to the identity provider, and what baton records about the reader. */
@Component({
  selector: 'bt-sign-in',
  imports: [Banner],
  template: `
    <main class="sign-in" id="main">
      <img class="lockup light" src="/brand/logos/firefly-baton-lockup-color.svg" alt="firefly baton" width="240" height="60" />
      <img class="lockup dark" src="/brand/logos/firefly-baton-lockup-reversed.svg" alt="firefly baton" width="240" height="60" />
      <h1>{{ organization() ? 'Sign in to ' + organization() + '’s baton' : 'Sign in to baton' }}</h1>
      @if (notice(); as notice) {
        <bt-banner [tone]="notice.tone" [live]="notice.tone === 'danger' ? 'alert' : 'status'">{{ notice.text }}</bt-banner>
      }
      <button type="button" class="btn primary go" [disabled]="signingIn() || unreachable()" (click)="signIn()">
        {{ signingIn() ? 'Signing you in…' : provider() ? 'Sign in with ' + provider() : 'Sign in' }}
      </button>
      <p class="about">baton shows who works on what. It records what sessions report: paths, times and outcomes, never file contents or what you type.</p>
    </main>
  `,
  styleUrl: './sign-in.css',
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
    if (this.unreachable()) return {tone: 'danger', text: 'baton is not answering. Your agents keep working; try again in a moment.'};
    const params = this.params();
    const provider = this.provider() ?? 'Your identity provider';
    const organization = this.organization() ?? 'your organization';
    switch (params?.get('problem')) {
      case 'access-denied':
        return {tone: 'danger', text: `${provider} did not sign you in (access denied). Try again, or ask your admin if it keeps happening.`};
      case 'membership-inactive':
        return {tone: 'danger', text: `Your membership of ${organization} is not active. Ask an ${organization} admin to reactivate it.`};
      case 'expired-token':
        return {tone: 'danger', text: 'The sign-in took too long and expired. Sign in again.'};
      case 'bad-request':
        return {tone: 'danger', text: 'The sign-in did not complete. Sign in again; if it keeps happening, ask your admin.'};
      default:
        break;
    }
    const ended = params?.get('ended');
    const back = pageName(this.returnTo());
    if (ended === 'absolute') return {tone: 'warning', text: `You were signed out after 12 hours. Sign in again to go back to ${back}.`};
    if (ended === 'idle') return {tone: 'warning', text: `You were signed out after 8 hours without activity. Sign in again to go back to ${back}.`};
    if (ended) return {tone: 'warning', text: `Your session ended. Sign in again to go back to ${back}.`};
    if (params?.get('signed_out')) return {tone: 'info', text: 'You signed out. Your agents keep working with their own sign-in.'};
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
