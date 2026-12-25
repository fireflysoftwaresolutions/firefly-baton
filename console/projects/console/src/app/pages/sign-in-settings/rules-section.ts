import {Component, DestroyRef, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, SaveBar, listOf, type Member, type SignInPolicy, type SignInPolicyPreview, type SignInSettings} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {SignInChanges} from './sign-in-changes';
import {keepEdits, providerWord, requireBlockers, windowLine} from './sign-in-settings-model';

const COUNT_DELAY_MS = 300;

/** The rules as the form holds them, break-glass admins by id in a fixed order. */
const rulesOf = (policy: SignInPolicy) => ({required: policy.required, breakGlass: policy.break_glass_admins.map((one) => one.id).sort(), days: policy.suspend_after_days});

/**
 * The sign-in rules (R61.8, R61.10, ADR 0049 decisions 9 and 10, ADR 0051 decision 3): whether only the provider
 * signs the organization's people in, the 1 or 2 break-glass admins who may still use the deployment's provider with
 * a second factor, and the suspension window. A shorter window says whom it stops at once before Save is offered
 * (previewSignInPolicy, D347); nothing changes until the admin saves with a reason.
 */
@Component({
  selector: 'bt-sign-in-rules',
  imports: [CopyDetails, SaveBar],
  styleUrl: '../../../../../baton-ui/src/styles/screens/sign-in-settings.css',
  template: `
    <section class="signin-part" aria-labelledby="sp-rules-title">
      <h2 class="part-title" id="sp-rules-title">Sign-in rules</h2>
      <form class="form rules" novalidate (submit)="$event.preventDefault(); save()">
        <fieldset class="choice">
          <legend>Who signs in with {{ deployment() }}</legend>
          <label class="opt">
            <input type="radio" name="sp-required" value="open" [checked]="!required()" (change)="required.set(false)" />
            <span>{{ deployment() }} also signs in {{ organization() }}’s people</span>
            <span class="explain">{{ providerName() }} is the usual way; anyone may still use {{ deployment() }}.</span>
          </label>
          <label class="opt">
            <input type="radio" name="sp-required" value="required" [checked]="required()" [disabled]="!required() && blockers().length > 0" [attr.aria-describedby]="!required() && blockers().length ? 'sp-required-why' : null" (change)="required.set(true)" />
            <span>Only {{ providerName() }}</span>
            <span class="explain">{{ deployment() }} signs in only the break-glass admins, with a second factor.</span>
          </label>
          @if (!required() && blockers().length) {
            <ul class="why-not" id="sp-required-why">
              @for (line of blockers(); track line) {
                <li>{{ line }}</li>
              }
            </ul>
          }
        </fieldset>
        <fieldset class="break-glass">
          <legend>Break-glass admins</legend>
          <p class="muted" id="sp-break-glass-hint">They can sign in with {{ deployment() }} when {{ providerName() }} fails, with a second factor there, for 1 hour. Every admin is told. Choose 1 or 2.</p>
          @for (admin of admins(); track admin.id) {
            <label class="check">
              <input type="checkbox" [checked]="breakGlass().includes(admin.id)" [disabled]="!breakGlass().includes(admin.id) && breakGlass().length >= 2" aria-describedby="sp-break-glass-hint" (change)="toggle(admin.id, $any($event.target).checked)" />
              <span>{{ admin.display_name }}@if (admin.id === readerId()) { (you)}</span>
            </label>
          }
        </fieldset>
        <fieldset>
          <legend>Suspension window</legend>
          <div class="field">
            <label for="sp-window">Days without a sign-in through {{ providerName() }} before a member’s agents and devices stop</label>
            <input id="sp-window" type="number" inputmode="numeric" min="1" max="30" [value]="days()" aria-describedby="sp-window-hint sp-window-line" (input)="setDays($any($event.target).value)" />
            <span class="hint" id="sp-window-hint">1 to 30 days. Members get a notice 2 days before; their next sign-in lifts it at once.</span>
            <p class="window-line"><span id="sp-window-line" role="status" [class.warn-text]="line().retry">{{ line().text ?? '' }}</span>@if (line().retry) { <button type="button" class="btn" (click)="count()">Retry</button> <bt-copy-details [failure]="countFailed()" />}</p>
          </div>
        </fieldset>
        @if (changed()) {
          <div class="savebar" btSaveBar role="region" aria-label="Unsaved sign-in rules">
            <span class="grow">{{ changedWords() }}</span>
            <button type="button" class="btn" (click)="discard()">Discard</button>
            <button type="submit" class="btn primary" [disabled]="!line().ready || !validDays() || (required() && !breakGlass().length)">Save the sign-in rules</button>
          </div>
        }
      </form>
    </section>
  `,
})
export class RulesSection {
  readonly settings = input.required<SignInSettings>();
  readonly members = input.required<readonly Member[]>();
  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly changes = inject(SignInChanges);

  protected readonly required = signal(false);
  protected readonly breakGlass = signal<readonly string[]>([]);
  protected readonly days = signal(7);
  private readonly preview = signal<SignInPolicyPreview | null>(null);
  protected readonly countFailed = signal<ApiError | null>(null);
  private timer: ReturnType<typeof setTimeout> | null = null;
  /** The saved rules the form was last filled from. */
  private filledFrom: SignInPolicy | null = null;

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly deployment = computed(() => this.settings().deployment_provider.name);
  protected readonly providerName = computed(() => this.settings().provider?.name ?? 'your provider');
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  /** Break-glass admins are active admins (D298). */
  protected readonly admins = computed(() => this.members().filter((member) => member.kind === 'person' && member.status === 'active' && member.org_role === 'admin').sort((a, b) => a.display_name.localeCompare(b.display_name)));
  protected readonly blockers = computed(() => {
    const chosen = this.breakGlass().map((id) => ({id, display_name: this.admins().find((admin) => admin.id === id)?.display_name ?? id}));
    return requireBlockers(this.settings(), chosen, this.session.me()?.principal.signed_in_through ?? null);
  });
  protected readonly validDays = computed(() => Number.isInteger(this.days()) && this.days() >= 1 && this.days() <= 30);
  protected readonly line = computed(() => {
    const settings = this.settings();
    const provider = settings.provider;
    return windowLine({
      saved: settings.policy.suspend_after_days,
      chosen: this.validDays() ? this.days() : settings.policy.suspend_after_days,
      on: provider?.status === 'on',
      provider: provider ? providerWord(provider) : 'the provider',
      preview: this.preview(),
      failed: !!this.countFailed(),
    });
  });
  protected readonly changed = computed(() => {
    const policy = this.settings().policy;
    const before = policy.break_glass_admins.map((one) => one.id).sort().join(',');
    return this.required() !== policy.required || [...this.breakGlass()].sort().join(',') !== before || this.days() !== policy.suspend_after_days;
  });
  protected readonly changedWords = computed(() => {
    const policy = this.settings().policy;
    const parts: string[] = [];
    if (this.required() !== policy.required) parts.push(this.required() ? `only ${this.providerName()}` : `${this.deployment()} also`);
    if ([...this.breakGlass()].sort().join(',') !== policy.break_glass_admins.map((one) => one.id).sort().join(',')) parts.push('the break-glass admins');
    if (this.days() !== policy.suspend_after_days) parts.push(`a ${this.days()}-day window`);
    return `Not saved: ${listOf(parts)}`;
  });

  constructor() {
    effect(() => {
      // The saved rules fill the form, again each time the page reads them; rules this admin changed and did not
      // save yet stay as they are, so another admin's save never throws them away.
      const policy = this.settings().policy;
      untracked(() => {
        const before = this.filledFrom;
        this.filledFrom = policy;
        const now = rulesOf(policy);
        const next = before ? keepEdits(rulesOf(before), now, {required: this.required(), breakGlass: [...this.breakGlass()].sort(), days: this.days()}) : now;
        if (next.days !== this.days() || !before) {
          this.preview.set(null);
          this.countFailed.set(null);
        }
        this.required.set(next.required);
        this.breakGlass.set(next.breakGlass);
        this.days.set(next.days);
      });
    });
    inject(DestroyRef).onDestroy(() => {
      if (this.timer) clearTimeout(this.timer);
    });
  }

  protected setDays(value: string): void {
    this.days.set(Number(value));
    this.countFailed.set(null);
    if (this.timer) clearTimeout(this.timer);
    const settings = this.settings();
    if (!this.validDays() || settings.provider?.status !== 'on' || this.days() >= settings.policy.suspend_after_days) return;
    // A count per pause in typing, not per key.
    this.timer = setTimeout(() => void this.count(), COUNT_DELAY_MS);
  }

  /** previewSignInPolicy for the window typed: who it stops at once and who gets the notice at once (D347). */
  async count(): Promise<void> {
    const days = this.days();
    this.countFailed.set(null);
    try {
      const preview = await firstValueFrom(this.api.get('/v1/organization/sign-in/policy:preview', {query: {suspend_after_days: days}}));
      if (this.days() === days) this.preview.set(preview);
    } catch (error) {
      if (this.days() === days) this.countFailed.set(toApiError(error));
    }
  }

  protected toggle(id: string, on: boolean): void {
    this.breakGlass.update((ids) => (on ? [...ids.filter((one) => one !== id), id].slice(0, 2) : ids.filter((one) => one !== id)));
  }

  protected discard(): void {
    const policy = this.settings().policy;
    this.required.set(policy.required);
    this.breakGlass.set(policy.break_glass_admins.map((one) => one.id));
    this.days.set(policy.suspend_after_days);
    this.preview.set(null);
    this.countFailed.set(null);
  }

  protected save(): void {
    if (!this.changed() || !this.line().ready || !this.validDays()) return;
    const settings = this.settings();
    const policy = settings.policy;
    const required = this.required();
    const breakGlass = [...this.breakGlass()];
    const days = this.days();
    const names = breakGlass.map((id) => this.admins().find((admin) => admin.id === id)?.display_name ?? id);
    const consequences: string[] = [];
    if (required !== policy.required) {
      consequences.push(
        required
          ? `Only ${this.providerName()} signs in ${this.organization()}’s people; ${this.deployment()} refuses them, except the break-glass admins. Requiring it stops nobody at once.`
          : `${this.deployment()} signs in ${this.organization()}’s people again, besides ${this.providerName()}.`,
      );
    }
    if (names.length) consequences.push(`${listOf(names)} ${names.length === 1 ? 'is the break-glass admin' : 'are the break-glass admins'}, with a second factor at ${this.deployment()}.`);
    if (days !== policy.suspend_after_days) {
      const line = this.line().text;
      consequences.push(line && days < policy.suspend_after_days ? line : `Members linked to ${this.providerName()} stop after ${days} days without a sign-in through it.`);
    }
    this.changes.ask({
      heading: 'Save the sign-in rules?',
      consequences,
      actionLabel: 'Save the sign-in rules',
      busyLabel: 'Saving…',
      safeLabel: 'Keep editing',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.put('/v1/organization/sign-in/policy', {body: {required, break_glass_admins: breakGlass, suspend_after_days: days, reason}, idempotencyKey: key, ifMatch: settings.version}),
      done: () => 'Sign-in rules saved.',
      refused: (slug) => (slug === 'transition-not-allowed' ? (this.blockers()[0] ?? `baton refused to require ${this.providerName()} now. Check that it is on and that the break-glass admins can sign in.`) : null),
    });
  }
}
