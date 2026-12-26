import {Component, ViewEncapsulation, computed, inject, signal} from '@angular/core';
import {toSignal} from '@angular/core/rxjs-interop';
import {ActivatedRoute} from '@angular/router';
import {map} from 'rxjs';
import {Banner, Icon} from 'baton-ui';
import {toApiError} from '../core/api';
import {pageName} from '../core/page-names';
import {ConsoleSession, safeReturnPath} from '../core/session';

type Notice = {tone: 'warning' | 'danger' | 'info'; heading: string; text: string} | null;

const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;
const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/**
 * Sign in (console.md): one amber button to the identity provider, and what baton records about the reader. When an
 * organization of the deployment signs in through its own provider (R61.6), the page asks for the work email first,
 * and baton routes it by its verified domain; `?org=<slug>` names the organization and its provider at once. The
 * deployment's provider stays one press away, for break-glass admins (R61.8), with the organization of ?org= kept.
 */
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
        @if (askEmail()) {
          <form class="email-form" novalidate (submit)="continueWithEmail($event)">
            <div class="field">
              <label for="sign-in-email">Work email</label>
              <input id="sign-in-email" type="email" autocomplete="email" inputmode="email" spellcheck="false" [value]="email()" [attr.aria-invalid]="!!emailError()" [attr.aria-describedby]="emailError() ? 'sign-in-email-hint sign-in-email-error' : 'sign-in-email-hint'" (input)="email.set($any($event.target).value); emailError.set(null)" />
              <span class="hint" id="sign-in-email-hint">baton sends you to your organization’s sign-in.</span>
              @if (emailError(); as error) {
                <span class="error" id="sign-in-email-error"><bt-icon name="circle-x" />{{ error }}</span>
              }
            </div>
            <button type="submit" class="btn primary block" [disabled]="signingIn() || unreachable()" [attr.aria-busy]="signingIn() || null">
              <bt-icon [name]="signingIn() ? 'refresh-cw' : 'log-in'" />
              {{ signingIn() ? 'Signing you in…' : 'Continue' }}
            </button>
          </form>
        } @else {
          <button type="button" class="btn primary block" [disabled]="signingIn() || unreachable()" [attr.aria-busy]="signingIn() || null" (click)="signIn()">
            <bt-icon [name]="signingIn() ? 'refresh-cw' : 'log-in'" />
            {{ signingIn() ? 'Signing you in…' : 'Sign in with ' + buttonName() }}
          </button>
        }
        @if (askEmail() || orgProvider()) {
          <button type="button" class="btn quiet other-way" [disabled]="signingIn() || unreachable()" (click)="signInWithDeployment()">Sign in with {{ deploymentName() }} instead</button>
        }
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
  protected readonly email = signal('');
  protected readonly emailError = signal<string | null>(null);
  private readonly params = toSignal(this.route.queryParamMap.pipe(map((params) => params)));

  /** The organization the address names (?org=), as a slug only: anything else is ignored. */
  protected readonly orgSlug = computed(() => {
    const slug = this.params()?.get('org') ?? null;
    return slug && SLUG.test(slug) ? slug : null;
  });
  protected readonly organization = computed(() => this.session.meta()?.organization?.name ?? null);
  /** The deployment's provider, which signs in organizations without their own and break-glass admins. */
  protected readonly deploymentName = computed(() => this.session.meta()?.auth.identity_provider_name ?? 'the usual sign-in');
  /** The provider of the organization named by ?org=, when it is on. */
  protected readonly orgProvider = computed(() => (this.orgSlug() ? (this.session.meta()?.auth.organization_provider ?? null) : null));
  protected readonly buttonName = computed(() => this.orgProvider()?.name ?? this.session.meta()?.auth.identity_provider_name ?? 'baton');
  /** Ask for the email when some organization has its own provider and the address names none that is on. */
  protected readonly askEmail = computed(() => !!this.session.meta()?.auth.organization_providers && !this.orgProvider());
  protected readonly returnTo = computed(() => safeReturnPath(this.params()?.get('return_to')));
  protected readonly notice = computed<Notice>(() => {
    if (this.unreachable()) return {tone: 'danger', heading: 'baton is not answering', text: 'Your agents keep working. Try again in a moment.'};
    const params = this.params();
    const provider = this.session.meta()?.auth.identity_provider_name ?? 'Your identity provider';
    const organization = this.organization() ?? 'your organization';
    const own = this.orgProvider()?.name ?? `${organization}’s own provider`;
    switch (params?.get('problem')) {
      case 'access-denied':
        return {tone: 'danger', heading: `${provider} did not sign you in`, text: 'It answered “access denied”. Try again, or ask your admin if it keeps happening.'};
      // No member, invitation, verified domain or mapped group lets the identity in (R61.6, AC-428). The organization
      // reads by getMeta's name when the address names its slug, else as the slug was sent: never a lookup (openapi).
      case 'invitation-required': {
        const slug = this.orgSlug();
        const named = slug && this.session.meta()?.organization?.slug === slug ? (this.organization() ?? slug) : null;
        if (named) return {tone: 'danger', heading: `You are not a member of ${named}`, text: `Ask an ${named} admin for an invitation.`};
        if (slug) return {tone: 'danger', heading: `You are not a member of ${slug}`, text: `Ask an admin of ${slug} for an invitation.`};
        return {tone: 'danger', heading: 'You are not a member of an organization here', text: 'Ask an admin of your organization for an invitation.'};
      }
      case 'membership-inactive':
        return {tone: 'danger', heading: `Your membership of ${organization} is not active`, text: `Ask an ${organization} admin to reactivate it.`};
      case 'expired-token':
        return {tone: 'danger', heading: 'The sign-in took too long', text: 'It expired before it finished. Sign in again.'};
      case 'bad-request':
        return {tone: 'danger', heading: 'The sign-in did not complete', text: 'Sign in again; if it keeps happening, ask your admin.'};
      // The organization requires its provider (R61.8), or the reader's agents stopped for want of a sign-in there (R61.10).
      case 'provider-required':
        return {tone: 'warning', heading: `${organization} signs in through ${own}`, text: `Sign in with ${own} to go on. If your agents or devices stopped, they work again once you do.`};
      case 'second-factor-required':
        return {tone: 'danger', heading: 'Break-glass sign-in needs a second factor', text: `${provider} signed you in without one. Sign in again and finish its second step, such as a one-time code.`};
      case 'link-required':
        return {tone: 'warning', heading: `Ask an ${organization} admin for a link`, text: `Your email belongs to a member of ${organization} who signs in another way. A link from an admin moves that sign-in to you, with its work.`};
      case 'transition-not-allowed':
        return {tone: 'danger', heading: `That account belongs to someone else in ${organization}`, text: `It is linked to another member, so nothing changed. Sign in with your own account, or ask an ${organization} admin.`};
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
    const slug = this.route.snapshot.queryParamMap.get('org');
    this.session.loadMeta(slug && SLUG.test(slug) ? slug : null).subscribe({
      error: (error: unknown) => {
        const failure = toApiError(error);
        if (failure.unreachable || failure.status >= 500) this.unreachable.set(true);
      },
    });
  }

  private go(query: Record<string, string>): void {
    this.signingIn.set(true);
    const search = new URLSearchParams({...query, return_to: this.returnTo()}).toString();
    this.session.leaveTo(`/auth/login?${search}`);
  }

  /** The one button: the organization of ?org= (its provider when on), else the deployment's provider. */
  protected signIn(): void {
    const slug = this.orgSlug() ?? (this.params()?.get('problem') === 'provider-required' ? (this.session.meta()?.organization?.slug ?? null) : null);
    if (slug) this.go({organization: slug});
    else {
      this.signingIn.set(true);
      this.session.signIn(this.returnTo());
    }
  }

  /** baton routes the email by its verified domain; the address is passed on to the provider and logged as its domain only. */
  protected continueWithEmail(event: Event): void {
    event.preventDefault();
    const email = this.email().trim();
    if (!EMAIL.test(email) || email.length > 254) {
      this.emailError.set('Write your work email, such as ana@acme.example.');
      return;
    }
    this.go({login_hint: email});
  }

  /**
   * The deployment's provider, for break-glass admins: it keeps the organization of ?org=, because a break-glass sign-in
   * names its organization and the callback checks the second factor there (ADR 0049 decision 9).
   */
  protected signInWithDeployment(): void {
    const slug = this.orgSlug();
    this.go(slug ? {provider: 'deployment', organization: slug} : {provider: 'deployment'});
  }
}
