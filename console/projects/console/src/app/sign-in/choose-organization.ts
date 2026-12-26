import {Component, ViewEncapsulation, computed, inject, signal} from '@angular/core';
import {toSignal} from '@angular/core/rxjs-interop';
import {ActivatedRoute, Router, RouterLink} from '@angular/router';
import {firstValueFrom, map} from 'rxjs';
import {Banner, BusyButton, Icon, LiveAnnouncer, Rows, TeamMark} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../core/api';
import {problemSlug} from 'baton-ui';
import {ConsoleSession, LEAVE_CONSOLE, safeReturnPath} from '../core/session';
import {SIGN_IN_CSRF} from './sign-in-csrf';

interface Organization {
  readonly slug: string;
  readonly name: string;
}

type Trouble = {kind: 'refused'; name: string} | {kind: 'expired'} | {kind: 'restart'} | {kind: 'error'} | null;

/** Where a broker sign-in (an agent's connector asking for the person) goes on after the choice: a server path. */
const BROKER_AUTHORIZE = '/auth/broker/authorize';

/**
 * Choose an organization (console.md, D160): after one sign-in at the identity provider, a person who belongs to
 * several organizations of this deployment picks the one to work in now. The console session is bound to it;
 * switching means signing in again.
 */
@Component({
  selector: 'bt-choose-organization',
  imports: [Banner, BusyButton, Icon, RouterLink, Rows, TeamMark],
  template: `
    <main class="gate" id="main">
      <div class="gate-card">
        <span class="lockup">
          <img class="light" src="/brand/logos/firefly-baton-compact-color.svg" alt="firefly baton" width="206" height="36" />
          <img class="dark" src="/brand/logos/firefly-baton-compact-reversed.svg" alt="firefly baton" width="206" height="36" />
        </span>
        <div class="stack">
          <h1>Choose an organization</h1>
          @if (trouble()?.kind === 'expired') {
            <p class="lead">Your sign-in waited more than 5 minutes for a choice.</p>
          } @else if (organizations().length) {
            <p class="lead">{{ belongs() }}</p>
          } @else if (loading()) {
            <p class="lead" role="status">Loading your organizations…</p>
          }
        </div>

        @switch (trouble()?.kind) {
          @case ('refused') {
            <bt-banner tone="danger" live="alert" [heading]="'Your membership of ' + refusedName() + ' is not active'">
              Ask {{ refusedName() === 'this organization' ? 'an' : 'a ' + refusedName() }} admin to reactivate it, or choose another organization.
            </bt-banner>
          }
          @case ('restart') {
            <bt-banner tone="danger" live="alert" heading="baton could not finish this sign-in">Nothing was chosen. Sign in again to choose an organization.</bt-banner>
          }
          @case ('error') {
            <bt-banner tone="danger" icon="wifi-off" live="alert" heading="baton did not answer">
              Nothing was chosen. Try again in a moment.
              <button actions type="button" class="btn" (click)="retry()">Try again</button>
            </bt-banner>
          }
        }

        @if (trouble()?.kind === 'expired' || trouble()?.kind === 'restart') {
          <a class="btn primary block" [href]="signInAgain()"><bt-icon name="log-in" />Sign in again</a>
        } @else if (organizations().length) {
          <div class="card list orgs" role="group" aria-label="Your organizations">
            <div class="row-list lined" btRows>
              @for (organization of organizations(); track organization.slug) {
                <div class="row-item">
                  <span class="cell"><bt-team-mark size="md" [name]="organization.name" /></span>
                  <span class="cell">
                    <span class="t2">
                      <!-- The pressed row stays a focused button while it opens, so a refusal leaves the person on it. -->
                      <button class="row-link" type="button" [btBusy]="choosing() === organization.slug" [disabled]="!!choosing() && choosing() !== organization.slug" (click)="choose(organization)">
                        {{ choosing() === organization.slug ? 'Opening ' + organization.name + '…' : organization.name }}
                      </button>
                      <span class="meta key">{{ organization.slug }}</span>
                    </span>
                  </span>
                  <span class="cell end"><bt-icon name="chevron-right" /></span>
                </div>
              }
            </div>
          </div>
          <p class="fine">You work in one organization at a time. To switch later, sign out and choose again. <a routerLink="/sign-in" [queryParams]="{prompt: 'select_account'}">Use another account</a></p>
        }
      </div>
    </main>
  `,
  styleUrl: './sign-in.css',
  // The gate's lockup follows the theme through :root rules, so its styles are global.
  encapsulation: ViewEncapsulation.None,
})
export class ChooseOrganization {
  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly session = inject(ConsoleSession);
  private readonly csrf = inject(SIGN_IN_CSRF);
  private readonly leave = inject(LEAVE_CONSOLE);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly params = toSignal(inject(ActivatedRoute).queryParamMap.pipe(map((params) => params)));

  protected readonly organizations = signal<readonly Organization[]>([]);
  /** Who signed in at the identity provider, shown only to that person (D181); the provider may not give it. */
  protected readonly email = signal<string | null>(null);
  /** "You signed in as lea@acme.example, who belongs to 3 organizations here." */
  protected readonly belongs = computed(() => {
    const count = this.organizations().length;
    const organizations = `${count} ${count === 1 ? 'organization' : 'organizations'} here`;
    const email = this.email();
    return email ? `You signed in as ${email}, who belongs to ${organizations}.` : `You belong to ${organizations}.`;
  });
  protected readonly loading = signal(true);
  protected readonly choosing = signal<string | null>(null);
  protected readonly trouble = signal<Trouble>(null);
  protected readonly refusedName = computed(() => {
    const trouble = this.trouble();
    return trouble?.kind === 'refused' ? trouble.name : 'this organization';
  });
  protected readonly signInAgain = computed(() => `/auth/login?return_to=${encodeURIComponent(safeReturnPath(this.params()?.get('return_to')))}`);

  constructor() {
    void this.load();
  }

  protected retry(): void {
    this.trouble.set(null);
    void this.load();
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    try {
      const answer = await firstValueFrom(this.api.get('/auth/organizations', {}));
      this.organizations.set(answer.items);
      this.email.set(answer.email ?? null);
    } catch (error) {
      const failure = toApiError(error);
      this.trouble.set(failure.status === 401 ? {kind: 'expired'} : {kind: 'error'});
    } finally {
      this.loading.set(false);
    }
  }

  protected async choose(organization: Organization): Promise<void> {
    this.choosing.set(organization.slug);
    this.announcer.announce(`Opening ${organization.name}…`);
    this.trouble.set(null);
    try {
      // No console session exists yet, so the CSRF header echoes the pending sign-in's own cookie (D180).
      const token = this.csrf();
      const answer = await firstValueFrom(
        this.api.post('/auth/organizations/{slug}:choose', {path: {slug: organization.slug}, idempotencyKey: newIdempotencyKey(), headers: token ? {'X-Baton-CSRF': token} : {}}),
      );
      await this.session.load();
      // A broker sign-in finishes on the server: the router cannot serve that path, so the page loads it.
      if (answer.return_to === BROKER_AUTHORIZE) {
        this.leave(answer.return_to);
        return;
      }
      await this.router.navigateByUrl(safeReturnPath(answer.return_to));
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (failure.status === 401) this.trouble.set({kind: 'expired'});
      else if (slug === 'membership-inactive') this.trouble.set({kind: 'refused', name: organization.name});
      // A refused CSRF token or another refusal of the pending sign-in: only a new sign-in can finish it.
      else if (failure.status === 403 || failure.status === 400 || failure.status === 422) this.trouble.set({kind: 'restart'});
      else this.trouble.set({kind: 'error'});
    } finally {
      this.choosing.set(null);
    }
  }
}
