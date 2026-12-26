import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {
  CopyDetails,
  Banner,
  Clock,
  Icon,
  LiveAnnouncer,
  READER_TIME_ZONE,
  StateChip,
  count,
  listOf,
  possessive,
  timePhrase,
  type IdentityLink,
  type IdentityLinksCreated,
  type IdentityProvider,
  type Member,
} from 'baton-ui';
import {BatonApi, everyPage, type ApiError, toApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {SignInChanges} from './sign-in-changes';
import {linkChip} from './sign-in-settings-model';

const SKIPPED: Record<IdentityLinksCreated['skipped'][number]['reason'], string> = {
  has_open_link: 'who has an open link',
  not_active: 'who is not active',
};

/**
 * Moving people to the provider (R61.9, ADR 0049 decision 3, D296): an admin creates a link per member; the member
 * opens it, signs in the old way, then through the provider, and baton links that identity to them with their work.
 * A link works once, for 7 days, and is a record id rather than a secret (D310), so the admin may copy it again.
 */
@Component({
  selector: 'bt-sign-in-links',
  styleUrl: '../../../../../baton-ui/src/styles/screens/sign-in-settings.css',
  imports: [CopyDetails, Banner, Icon, StateChip],
  template: `
    <section class="signin-part" aria-labelledby="sp-links-title">
      <h2 class="part-title" id="sp-links-title">Moving people to {{ provider().name }}</h2>
      <p class="part-lead">People who sign in with {{ deployment() }} move with a link: they open it, sign in with {{ deployment() }}, then with {{ provider().name }}, and keep their work, devices and agents. A link works once, for 7 days.</p>
      <div class="link-actions">
        <button type="button" class="btn" (click)="askAll()">Create links for everyone not moved yet</button>
        <label class="field inline" for="sp-link-person"><span class="vh">Person</span>
          <select id="sp-link-person" [value]="person()" (change)="person.set($any($event.target).value)">
            <option value="" [selected]="!person()">Choose a person</option>
            @for (one of people(); track one.id) {
              <option [value]="one.id" [selected]="person() === one.id">{{ one.display_name }}</option>
            }
          </select>
        </label>
        <button type="button" class="btn" [disabled]="!person()" (click)="askOne()">Create a link</button>
      </div>
      @if (failed()) {
        <bt-banner tone="danger" live="alert" heading="baton could not load the links">
          Links already sent keep working.
          <button actions type="button" class="btn" (click)="load()">Retry</button>
          <bt-copy-details actions [failure]="failed()" />
        </bt-banner>
      } @else if (links(); as all) {
        @if (all.length) {
          <ul class="card list link-list" aria-labelledby="sp-links-title">
            @for (link of all; track link.id) {
              <li class="link-row">
                <span class="strong"><bdi>{{ link.member.display_name }}</bdi></span>
                <bt-state-chip [group]="chip(link).group" [state]="chip(link).state" [label]="chip(link).label" />
                <span class="muted">{{ when(link) }}</span>
                <span class="link-row-actions">
                  @if (link.state === 'open') {
                    <button type="button" class="btn quiet" (click)="copy(link)"><bt-icon name="copy" />Copy link<span class="vh"> for {{ link.member.display_name }}</span></button>
                    <button type="button" class="btn quiet" (click)="askRevoke(link)">Revoke…<span class="vh"> the link for {{ link.member.display_name }}</span></button>
                  }
                </span>
              </li>
            }
          </ul>
        } @else {
          <p class="muted">No link yet.</p>
        }
      }
    </section>
  `,
})
export class LinksSection {
  readonly provider = input.required<IdentityProvider>();
  readonly members = input.required<readonly Member[]>();
  /** The deployment's provider, the old way people sign in: "Acme ID". */
  readonly deployment = input.required<string>();
  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly changes = inject(SignInChanges);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly links = signal<readonly IdentityLink[] | null>(null);
  protected readonly failed = signal<ApiError | null>(null);
  protected readonly person = signal('');
  protected readonly people = computed(() => this.members().filter((member) => member.kind === 'person' && member.status === 'active').sort((a, b) => a.display_name.localeCompare(b.display_name)));
  protected readonly chip = (link: IdentityLink) => linkChip(link.state);
  protected readonly possessive = possessive;

  constructor() {
    effect(() => {
      // Read again for another provider, and after every accepted change of the page.
      if (this.provider().id && this.changes.saved() >= 0) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    this.failed.set(null);
    try {
      const links = await everyPage((cursor) => this.api.get('/v1/organization/identity-links', {query: {limit: 500, cursor}}));
      this.links.set(links.sort((a, b) => a.member.display_name.localeCompare(b.member.display_name) || a.id.localeCompare(b.id)));
    } catch (error) {
      this.failed.set(toApiError(error));
    }
  }

  protected when(link: IdentityLink): string {
    const now = this.clock.now();
    switch (link.state) {
      case 'open':
        return `Works until ${this.day(link.expires_at)}`;
      case 'used':
        return link.used_at ? `Moved ${timePhrase(new Date(link.used_at), now, this.zone)}` : 'Moved';
      case 'revoked':
        return 'Revoked';
      case 'expired':
        return `Ran out on ${this.day(link.expires_at)}`;
    }
  }

  private day(at: string): string {
    return new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: this.zone}).format(new Date(at));
  }

  /**
   * Copies the link's address with ?org= naming this organization, so its member's old-way sign-in lands here even when
   * they belong to other organizations too and the chooser leaves this one out.
   */
  protected async copy(link: IdentityLink): Promise<void> {
    const address = this.addressOf(link);
    try {
      await navigator.clipboard.writeText(address);
      this.announcer.announce(`Copied ${possessive(link.member.display_name)} link. Send it to them.`);
    } catch {
      this.announcer.announce(`Copying did not work here. The link is ${address}`);
    }
  }

  private addressOf(link: IdentityLink): string {
    const slug = this.session.me()?.organization.slug;
    if (!slug) return link.url;
    const address = new URL(link.url);
    address.searchParams.set('org', slug);
    return address.toString();
  }

  private created(answer: unknown): string {
    const result = answer as IdentityLinksCreated;
    const made = `${count(result.items.length, 'link')} created.`;
    const skipped = result.skipped.map((one) => `${one.member.display_name}, ${SKIPPED[one.reason]}`);
    return `${made}${skipped.length ? ` Skipped ${listOf(skipped)}.` : ''} Copy each link and send it to its person.`;
  }

  protected askAll(): void {
    const provider = this.provider();
    this.changes.ask({
      heading: `Create a link for everyone not moved to ${provider.name} yet?`,
      consequences: [`Each active person who does not sign in with ${provider.name} yet gets a link that works once, for 7 days.`, 'baton sends nothing: you copy each link and send it to its person.'],
      actionLabel: 'Create the links',
      busyLabel: 'Creating…',
      safeLabel: 'Cancel',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/identity-links', {body: {all_unlinked: true, reason}, idempotencyKey: key}),
      done: (answer) => this.created(answer),
    });
  }

  protected askOne(): void {
    const member = this.people().find((one) => one.id === this.person());
    if (!member) return;
    const provider = this.provider();
    this.changes.ask({
      heading: `Create a link for ${member.display_name}?`,
      consequences: [`${member.display_name} opens it, signs in with ${this.deployment()}, then with ${provider.name}. It works once, for 7 days.`],
      actionLabel: 'Create the link',
      busyLabel: 'Creating…',
      safeLabel: 'Cancel',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/identity-links', {body: {members: [member.id], reason}, idempotencyKey: key}),
      done: (answer) => {
        this.person.set('');
        return this.created(answer);
      },
    });
  }

  protected askRevoke(link: IdentityLink): void {
    this.changes.ask({
      heading: `Revoke ${possessive(link.member.display_name)} link?`,
      consequences: [`The link stops working. ${link.member.display_name} keeps signing in with ${this.deployment()} until you send a new one.`],
      actionLabel: 'Revoke the link',
      busyLabel: 'Revoking…',
      safeLabel: 'Keep it',
      tone: 'danger',
      reason: false,
      fresh: false,
      send: (_reason, key) => this.api.post('/v1/organization/identity-links/{linkId}:revoke', {path: {linkId: link.id}, idempotencyKey: key}),
      done: () => `${possessive(link.member.display_name)} link revoked.`,
    });
  }
}
