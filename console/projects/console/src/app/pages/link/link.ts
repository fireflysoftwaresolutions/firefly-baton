import {Component, ViewEncapsulation, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {BusyButton, CopyDetails, Banner, Icon, READER_TIME_ZONE, problemSlug, type MyIdentityLink} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ConsoleSession, LEAVE_CONSOLE} from '../../core/session';

const LINK_ID = /^lnk_[0-9a-hjkmnp-tv-z]{26}$/;
/** An organization slug, as the sign-in page accepts it from ?org=; anything else is ignored. */
const SLUG = /^[a-z0-9][a-z0-9-]{1,62}$/;

type Stage =
  | {readonly kind: 'loading'}
  | {readonly kind: 'sign-in-first'}
  | {readonly kind: 'shown'; readonly link: MyIdentityLink}
  | {readonly kind: 'not-yours'}
  | {readonly kind: 'broken'}
  | {readonly kind: 'error'; readonly failure: ApiError | null};

/**
 * Move your sign-in (R61.9, ADR 0049 decision 3, D296): a link an admin sent. Its member signs in the way they do
 * today (consoleLogin link=, which reaches only this page while the provider is required), then through the
 * organization's provider; baton links that account to them with their work, devices and agents. The page names
 * the person signed in, so someone else's link is plain to see.
 */
@Component({
  selector: 'bt-link-page',
  imports: [BusyButton, CopyDetails, Banner, Icon, RouterLink],
  template: `
    <main class="gate" id="main">
      <div class="gate-card">
        <span class="lockup">
          <img class="light" src="/brand/logos/firefly-baton-compact-color.svg" alt="firefly baton" width="206" height="36" />
          <img class="dark" src="/brand/logos/firefly-baton-compact-reversed.svg" alt="firefly baton" width="206" height="36" />
        </span>
        @switch (stage().kind) {
          @case ('loading') {
            <h1 class="page">Move your sign-in</h1>
            <p class="lead" role="status">Reading the link…</p>
          }
          @case ('sign-in-first') {
            <h1 class="page">Move your sign-in</h1>
            <p class="lead">{{ organization() }} moves its people to its own sign-in. This link moves yours: your work, devices and agents come with you.</p>
            <ol class="steps">
              <li class="now">Sign in the way you do today</li>
              <li>Sign in with your organization’s provider</li>
            </ol>
            <button type="button" class="btn primary block" (click)="signInFirst()"><bt-icon name="log-in" />{{ provider() ? 'Sign in with ' + provider() : 'Sign in the way you do today' }}</button>
          }
          @case ('shown') {
            @if (shown(); as link) {
              @switch (link.state) {
                @case ('open') {
                  <h1 class="page">Sign in with {{ link.provider.name }}</h1>
                  <p class="lead">You signed in as {{ link.member.display_name }} with {{ through() }}. Now sign in with {{ link.provider.name }}, with your own {{ link.organization.name }} account: baton links it to you, with your work, devices and agents.</p>
                  <ol class="steps">
                    <li class="done"><bt-icon name="circle-check" class="inherit" />Signed in with {{ through() }}</li>
                    <li class="now" value="2">Sign in with {{ link.provider.name }}</li>
                  </ol>
                  @if (error(); as error) {
                    <p class="error-line" role="alert"><bt-icon name="circle-x" class="inherit" /><span>{{ error }}</span></p>
                  }
                  <button type="button" class="btn primary block" [btBusy]="busy()" (click)="start(link)"><bt-icon name="log-in" />{{ busy() ? 'Opening ' + link.provider.name + '…' : 'Sign in with ' + link.provider.name }}</button>
                  <p class="fine">Works until {{ day(link.expires_at) }}, once. If you are not {{ link.member.display_name }}, close this page.</p>
                }
                @case ('used') {
                  <h1 class="page">Your sign-in already moved</h1>
                  <p class="lead">You sign in with {{ link.provider.name }} now. Your work, devices and agents came with you.</p>
                  <a class="btn primary block" routerLink="/inbox">Open your inbox</a>
                }
                @case ('expired') {
                  <h1 class="page">This link ran out</h1>
                  <p class="lead">It ended on {{ day(link.expires_at) }}. Ask an {{ link.organization.name }} admin for a new one.</p>
                }
                @case ('revoked') {
                  <h1 class="page">This link was revoked</h1>
                  <p class="lead">An admin stopped it. Ask an {{ link.organization.name }} admin for a new one.</p>
                }
              }
            }
          }
          @case ('not-yours') {
            <h1 class="page">This link is not for you</h1>
            <p class="lead">It belongs to another member, or the address is cut short. Sign out, then open it signed in as the person it was sent to.</p>
            <button type="button" class="btn" (click)="signOut()">Sign out</button>
          }
          @case ('broken') {
            <h1 class="page">This link is not complete</h1>
            <p class="lead">The address may be cut short. Open the link exactly as your admin sent it.</p>
          }
          @case ('error') {
            <h1 class="page">Move your sign-in</h1>
            <bt-banner tone="danger" live="alert" heading="baton could not read this link">
              Nothing changed. Try again in a moment.
              <button actions type="button" class="btn" (click)="load()">Try again</button>
              <bt-copy-details actions [failure]="readFailure()" />
            </bt-banner>
          }
        }
      </div>
    </main>
  `,
  styleUrl: '../../../../../baton-ui/src/styles/screens/gates.css',
  encapsulation: ViewEncapsulation.None,
})
export class LinkPage {
  /** Route parameter: the link's lnk_ id, a record id rather than a secret (D310). */
  readonly id = input<string | undefined>(undefined);
  /** Query parameter ?org=: the slug of the link's organization, which the address an admin copies names. */
  readonly org = input<string | undefined>(undefined);
  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly leave = inject(LEAVE_CONSOLE);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly stage = signal<Stage>({kind: 'loading'});
  /** The failure the read met, for the error banner's Copy details. */
  protected readonly readFailure = computed(() => {
    const stage = this.stage();
    return stage.kind === 'error' ? stage.failure : null;
  });
  protected readonly busy = signal(false);
  protected readonly error = signal<string | null>(null);
  protected readonly shown = computed(() => {
    const stage = this.stage();
    return stage.kind === 'shown' ? stage.link : null;
  });
  protected readonly organization = computed(() => this.session.meta()?.organization?.name ?? 'Your organization');
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  /** The way the member signed in for this link: the deployment's provider. */
  protected readonly through = computed(() => this.session.me()?.principal.signed_in_through?.name ?? this.provider() ?? 'your usual sign-in');

  constructor() {
    effect(() => {
      this.id();
      untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    const id = this.id();
    this.error.set(null);
    if (!id || !LINK_ID.test(id)) {
      this.stage.set({kind: 'broken'});
      return;
    }
    this.stage.set({kind: 'loading'});
    await this.session.ensureMeta();
    let me;
    try {
      me = await this.session.load(true);
    } catch (error) {
      this.stage.set({kind: 'error', failure: toApiError(error)});
      return;
    }
    if (!me) {
      this.stage.set({kind: 'sign-in-first'});
      return;
    }
    try {
      const link = await firstValueFrom(this.api.get('/v1/me/identity-links/{linkId}', {path: {linkId: id}}));
      this.stage.set({kind: 'shown', link});
    } catch (error) {
      const failure = toApiError(error);
      this.stage.set(failure.status === 404 || failure.status === 403 ? {kind: 'not-yours'} : {kind: 'error', failure});
    }
  }

  /**
   * Signs in the old way, naming the link's organization when the address does (?org=): the callback then holds the
   * ID token there and gives the link-only session, even when the chooser leaves an organization that requires its
   * provider out (ADR 0049 decisions 4 and 9). A wrong slug only refuses the sign-in.
   */
  protected signInFirst(): void {
    const id = this.id();
    if (!id) return;
    const org = this.org();
    const organization = org && SLUG.test(org) ? `&organization=${encodeURIComponent(org)}` : '';
    this.leave(`/auth/login?link=${encodeURIComponent(id)}${organization}&return_to=${encodeURIComponent(`/link/${id}`)}`);
  }

  protected async start(link: MyIdentityLink): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set(null);
    try {
      const answer = await firstValueFrom(this.api.post('/v1/me/identity-links/{linkId}:start', {path: {linkId: link.id}, idempotencyKey: newIdempotencyKey()}));
      // A replay answers without the address: the sign-in already started, so show the link as it is now.
      if (answer.authorization_url) this.leave(answer.authorization_url);
      else {
        this.busy.set(false);
        void this.load();
      }
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      this.busy.set(false);
      // Used, expired or revoked meanwhile: show what it is now.
      if (failure.status === 409 || slug === 'transition-not-allowed') void this.load();
      else this.error.set(failure.unreachable ? 'baton did not answer, so nothing changed. Try again in a moment.' : `baton could not start the sign-in (${slug ?? failure.status}). Nothing changed; try again.`);
    }
  }

  protected signOut(): void {
    void this.session.signOut();
  }

  protected day(at: string): string {
    return new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: this.zone}).format(new Date(at));
  }
}
