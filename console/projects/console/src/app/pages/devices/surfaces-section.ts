import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, output, signal, viewChild} from '@angular/core';
import {DOCUMENT, NgTemplateOutlet} from '@angular/common';
import {ActivatedRoute, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, Clock, Command, FailureLine, Icon, READER_TIME_ZONE, ReasonDialog, type ReasonDialogResult, Toasts, absoluteTime, possessive, problemSlug, said, saidFor, type Member, type Organization, type Said, type SurfaceContact} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {
  CONTACT_LIMIT,
  SURFACES,
  type ContactSetting,
  type SurfaceRow,
  adminsCaption,
  adminsLine,
  characters,
  contactProblem,
  dialogLines,
  firstAdmins,
  notNamedLine,
  previewTitle,
  refusalSentence,
  savedToast,
  storedText,
  warningLine,
  whomToAsk,
} from './surfaces-model';

const DEFAULT_CONTACT: SurfaceContact = {setting: 'nobody', text: null};

/**
 * Surfaces, and whom a refused agent's member is told to ask (console.md, D567, D568, D571, D572; R38.25). On Agents
 * and devices, an admin's console session reads the three surfaces with the commands that switch them from a
 * terminal, and sets Whom to ask: three option cards, the contact field under its card, the preview of the sentence
 * a refused agent gives, a save bar and the reason dialog. Everyone else, and My agents, read Surfaces in Acme: the
 * surfaces, the sentence their agent gives, the admins, and who changes it.
 */
@Component({
  selector: 'bt-surfaces',
  imports: [Banner, Command, FailureLine, Icon, NgTemplateOutlet, ReasonDialog, RouterLink],
  templateUrl: './surfaces-section.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/surfaces.css',
})
export class SurfacesSection {
  /** manage: Whom to ask on Agents and devices; read: Surfaces in Acme. */
  readonly mode = input.required<'manage' | 'read'>();
  readonly organization = input.required<Organization>();
  /** The organization's active admins. */
  readonly admins = input<readonly Member[]>([]);
  /** The page reads the organization again: after a save another admin's save made stale. */
  readonly reload = output<void>();
  /** The organization as baton answered the save. */
  readonly saved = output<Organization>();

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly stepUp = inject(StepUp);
  private readonly toasts = inject(Toasts);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly dialog = viewChild<ReasonDialog>('dialog');

  protected readonly surfaces = SURFACES;
  protected readonly limit = CONTACT_LIMIT;
  /** The card the admin chose; null while it is the saved one. */
  private readonly choice = signal<ContactSetting | null>(null);
  /** The contact as typed; null while it is the saved text. Kept when another card is chosen. */
  private readonly typed = signal<string | null>(null);
  protected readonly fieldError = signal<string | null>(null);
  protected readonly busy = signal(false);
  protected readonly dialogError = signal<string | Said | null>(null);
  protected readonly dialogNotice = signal<string | null>(null);
  /** baton refused the contact (422 validation): the console's own sentence, with Edit the contact. */
  protected readonly refused = signal<Said | null>(null);
  /** A save another admin's save made stale: the page shows theirs and keeps this choice. */
  protected readonly stale = signal(false);
  /** baton said the reader is no longer an admin: the section turns read-only. */
  protected readonly demoted = signal(false);
  private reason = '';
  private key = newIdempotencyKey();

  constructor() {
    // While the save bar is pinned to the bottom, the page keeps a focused field above it (WCAG 2.4.11), as the policy does.
    const root = inject(DOCUMENT).documentElement;
    effect(() => {
      root.style.scrollPaddingBottom = this.manages() && this.changed() ? 'calc(var(--space-16) + var(--space-8))' : '';
    });
    inject(DestroyRef).onDestroy(() => (root.style.scrollPaddingBottom = ''));
    // "Change whom to ask" on My agents opens /org/devices#surfaces: the section is read after the page, so it
    // brings itself under the header and takes focus once it is there.
    const fragment = inject(ActivatedRoute, {optional: true})?.snapshot.fragment;
    if (fragment === 'surfaces') {
      afterNextRender(() => {
        const heading = this.host.nativeElement.querySelector<HTMLElement>('#surfaces');
        heading?.scrollIntoView({block: 'start'});
        heading?.focus({preventScroll: true});
      });
    }
  }

  protected readonly orgName = computed(() => this.organization().name);
  protected readonly possessiveOrg = computed(() => possessive(this.orgName()));
  protected readonly switches = computed(() => this.organization().surfaces);
  protected readonly current = computed<SurfaceContact>(() => this.organization().surface_contact ?? DEFAULT_CONTACT);
  protected readonly adminNames = computed(() => firstAdmins(this.admins()));
  /** Only an admin's console session is offered the change (D558); every other reader reads it. */
  protected readonly manages = computed(() => this.mode() === 'manage' && this.session.isAdmin() && this.session.me()?.principal.kind === 'console' && !this.demoted());
  protected readonly chosen = computed<ContactSetting>(() => this.choice() ?? this.current().setting);
  protected readonly written = computed(() => this.typed() ?? this.current().text ?? '');
  /** The setting as it would be saved: the text only for a contact, trimmed as the server stores it. */
  protected readonly draft = computed<SurfaceContact>(() => ({setting: this.chosen(), text: this.chosen() === 'text' ? storedText(this.written()) : null}));
  protected readonly changed = computed(() => {
    const draft = this.draft();
    const current = this.current();
    return draft.setting !== current.setting || (draft.setting === 'text' && draft.text !== (current.text ?? ''));
  });
  protected readonly count = computed(() => characters(storedText(this.written())));
  protected readonly cards = computed(() => [
    {setting: 'nobody' as const, name: 'The console', default: true, explain: `No name leaves baton. The agent says ${possessive(this.orgName())} admins are listed in the console.`},
    {setting: 'admins' as const, name: `${possessive(this.orgName())} admins, by name`, default: false, explain: adminsCaption(this.adminNames())},
    {setting: 'text' as const, name: 'A contact you write', default: false, explain: 'A team, a desk, a channel or a shared mailbox, in your words.'},
  ]);
  protected readonly cardName = (setting: ContactSetting) => this.cards().find((one) => one.setting === setting)!.name;
  protected readonly namesWarning = computed(() => warningLine('names', this.switches()));
  protected readonly textWarning = computed(() => warningLine('text', this.switches()));
  protected readonly previewTitle = computed(() => previewTitle(this.switches()));
  /** A contact chosen with nothing written yet: the preview waits for the text. */
  protected readonly waitingForText = computed(() => this.chosen() === 'text' && !this.draft().text?.trim());
  protected readonly preview = computed(() => {
    const whom = this.waitingForText() ? `${this.orgName()} says whom to ask: …` : whomToAsk(this.draft(), this.orgName(), this.adminNames());
    return refusalSentence(this.switches(), this.orgName(), whom);
  });
  protected readonly notNamed = computed(() => (this.chosen() === 'admins' ? notNamedLine(this.adminNames()) : null));
  protected readonly consequences = computed(() => dialogLines(this.draft(), this.orgName(), this.adminNames(), this.switches()));
  /** Surfaces in Acme: the sentence a member's agent gives for the saved setting, and the admins under it. */
  protected readonly memberSentence = computed(() => whomToAsk(this.current(), this.orgName(), this.adminNames()));
  protected readonly membersAdmins = computed(() => adminsLine(this.current(), this.orgName(), this.adminNames()));
  protected readonly savedNow = computed(() => {
    const current = this.current();
    return current.setting === 'text' && current.text ? `${this.cardName('text')}, “${current.text}”` : this.cardName(current.setting);
  });
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);

  /** The command that switches a surface the other way, for its row's popover. */
  protected readonly switchCommand = (row: SurfaceRow) => `baton org surface ${row.slug} ${this.switches()[row.key] ? 'off' : 'on'} --reason "…"`;

  protected pick(setting: ContactSetting): void {
    this.choice.set(setting === this.current().setting ? null : setting);
    this.fieldError.set(null);
  }

  protected write(text: string): void {
    this.typed.set(text);
    if (this.fieldError()) this.fieldError.set(null);
  }

  /** Back to the saved setting. */
  discard(): void {
    this.choice.set(null);
    this.typed.set(null);
    this.fieldError.set(null);
    this.stale.set(false);
  }

  /** Whether the admin has a choice the page would lose. */
  hasChanges(): boolean {
    return this.manages() && this.changed();
  }

  /** Save whom to ask…: checks the contact first, then asks for the reason. */
  protected ask(): void {
    if (this.chosen() === 'text') {
      const problem = contactProblem(this.written());
      if (problem) {
        this.fieldError.set(problem);
        this.focusField();
        return;
      }
    }
    this.key = newIdempotencyKey();
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.refused.set(null);
    this.dialog()?.open({reason: this.reason});
  }

  protected async confirm(result: ReasonDialogResult): Promise<void> {
    const dialog = this.dialog();
    if (!dialog || this.busy()) return;
    this.reason = result.reason;
    const draft = this.draft();
    this.busy.set(true);
    this.dialogError.set(null);
    this.refused.set(null);
    try {
      const answer = await firstValueFrom(
        this.api.patch('/v1/organization', {body: {surface_contact: draft, reason: result.reason}, ifMatch: this.organization().version, idempotencyKey: this.key}),
      );
      dialog.close();
      this.reason = '';
      this.choice.set(null);
      this.typed.set(null);
      this.stale.set(false);
      this.saved.emit(answer);
      const contact = answer.surface_contact ?? draft;
      this.toasts.show(savedToast(contact, this.orgName(), this.adminNames()));
      // The dialog hands focus back to Save whom to ask…, whose bar leaves now that nothing differs from the saved
      // setting: focus moves to the saved card's choice once the bar is gone, never to the page.
      afterNextRender(() => this.host.nativeElement.querySelector<HTMLInputElement>(`#whom-${contact.setting}`)?.focus(), {injector: this.injector});
    } catch (error) {
      const failure = toApiError(error);
      const slug = failure.problem ? problemSlug(failure.problem) : null;
      if (slug === 'recent-sign-in-required') return dialog.showStepUp();
      if (failure.status === 412 || slug === 'stale-version') {
        dialog.close();
        this.stale.set(true);
        this.reload.emit();
        return;
      }
      if (failure.status === 403 && slug === 'forbidden') {
        dialog.close();
        this.demoted.set(true);
        return;
      }
      // The console's sentence, never the server's detail (console.md, Errors); its own words need no Copy details.
      if (slug === 'validation') {
        this.refused.set(said(`baton did not save it: the contact must be 1 to 200 characters on one line, with no hidden control or direction character. Whom to ask is still ${this.cardName(this.current().setting)}.`));
        // Focus moves to the refusal's one fix once it is drawn, as the alert reads the sentence.
        afterNextRender(() => this.host.nativeElement.querySelector<HTMLElement>('.refused button')?.focus(), {injector: this.injector});
        return;
      }
      const why = saidFor(failure, 'baton did not answer, so whom to ask did not change. Try again in a moment.', {organization: this.orgName()});
      this.dialogError.set(failure.unreachable || !failure.problem ? why.text : said(`${why.text} Whom to ask did not change.`, failure));
    } finally {
      this.busy.set(false);
    }
  }

  /** Edit the contact: closes the dialog and puts focus on the field; the reason waits for the next save. */
  protected editContact(): void {
    this.dialog()?.close();
    this.refused.set(null);
    this.pick('text');
    this.focusField();
  }

  protected async signInAgain(): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.dialogError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    this.dialogNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your choice and reason are kept; check them and save when ready.`);
    this.dialog()?.hideStepUp();
  }

  private focusField(): void {
    afterNextRender(() => this.host.nativeElement.querySelector<HTMLInputElement>('#contact-text')?.focus(), {injector: this.injector});
  }
}
