import {Component, computed, inject, input, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {BusyButton, Clock, CopyValue, Icon, READER_TIME_ZONE, StateChip, Toasts, problemSlug, type SignInSettings, type VerifiedDomain} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {SignInChanges} from './sign-in-changes';
import {domainChip} from './sign-in-settings-model';

const LAPSE_DAYS = 7;
const DOMAIN = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/;

/**
 * Verified domains (R61.5, ADR 0049 decision 14): a domain the organization proved with a DNS TXT record sends its
 * people straight to the provider, and may let anyone with a verified email in it join. A domain covers itself
 * only. Verify is a lookup, not a change, so it needs no reason; adding, joining and removing go through the page's
 * dialog.
 */
@Component({
  selector: 'bt-sign-in-domains',
  styleUrl: '../../../../../baton-ui/src/styles/screens/sign-in-settings.css',
  imports: [BusyButton, CopyValue, Icon, StateChip],
  template: `
    <section class="signin-part" aria-labelledby="sp-domains-title">
      <h2 class="part-title" id="sp-domains-title">Verified domains</h2>
      <p class="part-lead">People who type an email in a verified domain go straight to {{ providerName() }}. A domain covers itself only, never its subdomains.</p>
      @if (domains().length) {
        <ul class="card list domain-list" aria-labelledby="sp-domains-title">
          @for (one of domains(); track one.id) {
            <li class="domain">
              <div class="domain-head">
                <span class="domain-name strong">{{ one.domain }}</span>
                <bt-state-chip [group]="chip(one).group" [state]="chip(one).state" [label]="chip(one).label" />
                <span class="domain-join muted">{{ one.join ? 'Anyone verified here joins' : 'Sign-in only' }}</span>
              </div>
              <p class="domain-why">{{ why(one) }}</p>
              @if (one.status !== 'verified') {
                <dl class="record">
                  <dt>Type</dt>
                  <dd>TXT</dd>
                  <dt>Name</dt>
                  <dd><bt-copy-value [value]="one.record.name" what="the record’s name" /></dd>
                  <dt>Value</dt>
                  <dd><bt-copy-value [value]="one.record.value" what="the record’s value" /></dd>
                </dl>
              }
              <div class="domain-actions">
                @if (one.status !== 'verified') {
                  <button type="button" class="btn" [btBusy]="looking() === one.id" [attr.aria-label]="'Verify ' + one.domain" (click)="verify(one)">{{ looking() === one.id ? 'Looking it up…' : 'Verify' }}</button>
                }
                <button type="button" class="btn quiet" (click)="askJoin(one)">{{ one.join ? 'Stop joining…' : 'Let people join…' }}<span class="vh"> through {{ one.domain }}</span></button>
                <button type="button" class="btn quiet" (click)="askRemove(one)">Remove…<span class="vh"> {{ one.domain }}</span></button>
              </div>
              @if (lookupError()[one.id]; as error) {
                <p class="error-line" role="alert"><bt-icon name="circle-alert" class="inherit" /><span>{{ error }}</span></p>
              }
            </li>
          }
        </ul>
      }
      <form class="add-domain" novalidate (submit)="add($event)">
        <div class="field">
          <label for="sp-new-domain">{{ domains().length ? 'Add another domain' : 'Add an email domain' }}</label>
          <input id="sp-new-domain" type="text" inputmode="url" autocomplete="off" spellcheck="false" placeholder="acme.example" [value]="draft()" [attr.aria-invalid]="!!draftError()" [attr.aria-describedby]="draftError() ? 'sp-new-domain-error' : null" (input)="draft.set($any($event.target).value); draftError.set(null)" />
          @if (draftError(); as error) {
            <span class="error" id="sp-new-domain-error"><bt-icon name="circle-x" />{{ error }}</span>
          }
        </div>
        <label class="check"><input id="sp-new-join" type="checkbox" [checked]="draftJoin()" (change)="draftJoin.set($any($event.target).checked)" />Anyone whose provider says their email here is verified joins {{ organization() }}</label>
        <div><button type="submit" class="btn">Add the domain</button></div>
      </form>
    </section>
  `,
})
export class DomainsSection {
  readonly settings = input.required<SignInSettings>();
  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly changes = inject(SignInChanges);
  private readonly toasts = inject(Toasts);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly draft = signal('');
  protected readonly draftJoin = signal(false);
  protected readonly draftError = signal<string | null>(null);
  protected readonly looking = signal<string | null>(null);
  protected readonly lookupError = signal<Record<string, string>>({});

  protected readonly domains = computed(() => [...this.settings().domains].sort((a, b) => a.domain.localeCompare(b.domain)));
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly providerName = computed(() => this.settings().provider?.name ?? 'the organization’s provider');
  protected readonly chip = (domain: VerifiedDomain) => domainChip(domain.status);

  protected why(domain: VerifiedDomain): string {
    switch (domain.status) {
      case 'pending':
        return 'Add this TXT record at your DNS host, then press Verify.';
      case 'verified': {
        const since = domain.verified_at ? ` since ${this.day(domain.verified_at)}` : '';
        return `Verified${since}; baton checks the record again every day.`;
      }
      case 'failing': {
        if (!domain.failing_since) return 'The daily check did not find the record. Put it back before the domain lapses.';
        const lapses = new Date(Date.parse(domain.failing_since) + LAPSE_DAYS * 86_400_000);
        return `The daily check has not found the record since ${this.day(domain.failing_since)}. It lapses on ${this.day(lapses.toISOString())} unless the record is back.`;
      }
      case 'lapsed':
        return 'It no longer sends anyone to the provider or lets anyone join. Add the record again, then press Verify.';
    }
  }

  /** "Dec 19" this year, "Dec 19, 2025" another year, in the reader's time zone. */
  private day(at: string): string {
    const options = (date: Date) => new Intl.DateTimeFormat('en-US', {year: 'numeric', timeZone: this.zone}).format(date);
    const sameYear = options(new Date(at)) === options(this.clock.now());
    return new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', ...(sameYear ? {} : {year: 'numeric'}), timeZone: this.zone}).format(new Date(at));
  }

  protected async verify(domain: VerifiedDomain): Promise<void> {
    if (this.looking()) return;
    this.looking.set(domain.id);
    this.lookupError.update((errors) => ({...errors, [domain.id]: ''}));
    try {
      await firstValueFrom(this.api.post('/v1/organization/domains/{domainId}:verify', {path: {domainId: domain.id}, idempotencyKey: newIdempotencyKey()}));
      this.toasts.show(`${domain.domain} verified.`);
      this.changes.saved.update((value) => value + 1);
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      const words =
        slug === 'domain-unverified'
          ? `baton found no TXT record at ${domain.record.name} yet. DNS changes can take an hour to show; try again later.`
          : slug === 'domain-taken'
            ? `This domain cannot be verified for ${this.organization()}.`
            : slug === 'rate-limited'
              ? 'baton looks a domain up at most once a minute. Try again in a minute.'
              : failure.unreachable
                ? 'baton did not answer, so nothing was looked up. Try again in a moment.'
                : `baton could not look it up (${slug ?? failure.status}). Try again.`;
      this.lookupError.update((errors) => ({...errors, [domain.id]: words}));
    } finally {
      this.looking.set(null);
    }
  }

  protected add(event: Event): void {
    event.preventDefault();
    const domain = this.draft().trim().toLowerCase().replace(/\.$/, '');
    if (!DOMAIN.test(domain)) {
      this.draftError.set('Write a domain such as acme.example, without @ or https://.');
      return;
    }
    const join = this.draftJoin();
    this.changes.ask({
      heading: `Add ${domain}?`,
      consequences: [
        'baton gives you a TXT record to add at your DNS host; nothing changes until baton finds it.',
        join
          ? `Once verified, anyone whose provider says their ${domain} email is verified joins ${this.organization()} as a member.`
          : `Once verified, ${domain} emails go straight to ${this.providerName()}; nobody joins without an invitation.`,
      ],
      actionLabel: 'Add the domain',
      busyLabel: 'Adding…',
      safeLabel: 'Cancel',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/domains', {body: {domain, join, reason}, idempotencyKey: key}),
      done: () => {
        this.draft.set('');
        this.draftJoin.set(false);
        return `${domain} added. Add its TXT record, then press Verify.`;
      },
    });
  }

  protected askJoin(domain: VerifiedDomain): void {
    const join = !domain.join;
    this.changes.ask({
      heading: join ? `Let anyone with a verified ${domain.domain} email join ${this.organization()}?` : `Stop people joining through ${domain.domain}?`,
      consequences: join
        ? [`They join as members the first time they sign in with ${this.providerName()}.`, 'An email another member already holds joins nobody: that person gets a link from an admin instead.']
        : ['People already in stay.', 'New people need an invitation or a mapped group.'],
      actionLabel: join ? 'Let them join' : 'Stop joining',
      busyLabel: 'Saving…',
      safeLabel: 'Cancel',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.patch('/v1/organization/domains/{domainId}', {path: {domainId: domain.id}, body: {join, reason}, idempotencyKey: key, ifMatch: domain.version}),
      done: () => (join ? `Anyone verified in ${domain.domain} joins now.` : `${domain.domain} no longer lets people join.`),
    });
  }

  protected askRemove(domain: VerifiedDomain): void {
    this.changes.ask({
      heading: `Remove ${domain.domain}?`,
      consequences: [`${domain.domain} emails stop going straight to ${this.providerName()}.`, 'Nobody already in loses access.', 'Adding it again needs a new TXT record.'],
      actionLabel: 'Remove the domain',
      busyLabel: 'Removing…',
      safeLabel: 'Keep it',
      tone: 'danger',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.post('/v1/organization/domains/{domainId}:remove', {path: {domainId: domain.id}, body: {reason}, idempotencyKey: key}),
      done: () => `${domain.domain} removed.`,
    });
  }

}
