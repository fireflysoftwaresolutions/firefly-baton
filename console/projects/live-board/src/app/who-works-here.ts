import {ChangeDetectionStrategy, Component, ElementRef, computed, inject, input, output, signal, viewChildren} from '@angular/core';
import {AgentMark, BusyButton, ClaimPill, Clock, Icon, SessionMark, firstName, resourceWords, type Claim} from 'baton-ui';
import {leaseWarning, sessionDoes, sessionTitle, sessionWhere, type PersonGroup, type Reader} from './board-model';
import {BoardStore} from './board-store';
import type {Answered} from './needs-you';

/** Inline, the list shows this many people before "Show all N people" (docs/design/mcp-app.md, States). */
const SHOWN_PEOPLE = 4;
const MESSAGE_MAX = 2000;

/**
 * Who works here: one row per agent session, named with its person, with where it works, what it does and its
 * claim pills under it. Each pill opens its details; the reader's own claim offers Release, another person's
 * claim offers "Ask … to hand it over" unless it is already in a handoff.
 */
@Component({
  selector: 'bt-who-works-here',
  imports: [AgentMark, BusyButton, ClaimPill, Icon, SessionMark],
  template: `
    <section class="sec" aria-labelledby="who-title">
      <h2 id="who-title" tabindex="-1">Who works here</h2>
      <ul class="people card list" [attr.aria-label]="'Agent sessions in ' + projectName()">
        @for (person of shown(); track person.key) {
          @for (row of person.rows; track row.session.id) {
            <li class="row" [attr.data-session]="row.session.id">
              <span class="who">
                <bt-session-mark [state]="row.session.state" />
                <bt-agent-mark [person]="person.name" [agent]="titleOf(row.session).agent" [decorative]="false" />
                <span class="name"><b>{{ titleOf(row.session).who }}</b> · {{ titleOf(row.session).agent }}</span>
              </span>
              <span class="does" [attr.data-tone]="doesOf(row).tone" [attr.hidden]="doesOf(row).text ? null : ''">
                @if (doesOf(row).tone === 'warn') {
                  <bt-icon name="triangle-alert" [size]="14" />
                }
                <span class="clip" [attr.title]="doesOf(row).text">{{ doesOf(row).text }}</span>
              </span>
              @if (row.actingFor; as actingFor) {
                <!-- A service account's session sits under the person it acts for, marked as such. -->
                <p class="where under acting"><bt-icon name="key-round" [size]="14" /><span class="clip">{{ actingFor }}</span></p>
              }
              @if (whereOf(row.session); as where) {
                <p class="where under"><span class="clip" [attr.title]="where">{{ where }}</span></p>
              }
              @if (row.claims.length) {
                <ul class="chips under" [attr.aria-label]="'Claims of ' + titleOf(row.session).who + ', ' + titleOf(row.session).agent">
                  @for (claim of row.claims; track claim.id) {
                    <li>
                      <bt-claim-pill [claim]="claim" [reader]="reader().memberId" [attr.data-claim]="claim.id">
                        @if (canRelease(claim)) {
                          <button pill-action type="button" class="btn" (click)="release(claim, $event)">Release</button>
                        } @else if (canAsk(claim)) {
                          <button pill-action type="button" class="btn" (click)="openAsk(claim, $event)">Ask {{ first(claim) }} to hand it over</button>
                        }
                      </bt-claim-pill>
                    </li>
                  }
                </ul>
                @for (claim of row.claims; track claim.id) {
                  @if (warningOf(claim); as warning) {
                    <p class="lapse under"><bt-icon name="triangle-alert" [size]="14" /><span>{{ labelOf(claim) }} {{ warning }}</span></p>
                  }
                }
              }
              @for (claim of row.claims; track claim.id) {
                @if (asking() === claim.id) {
                  <!-- No form submission: a host's sandboxed frame may not allow forms, so the buttons act on click. -->
                  <div class="reason under" role="group" [attr.aria-label]="'Ask ' + first(claim)" (keydown.escape)="closeAsk(claim)">
                    <label class="field" [for]="'ask-' + claim.id">
                      Message to {{ first(claim) }}
                      <textarea #message [id]="'ask-' + claim.id" rows="3" [attr.maxlength]="max" [value]="draft()" (input)="draft.set(message.value)"></textarea>
                    </label>
                    <div class="actions">
                      <button type="button" class="btn" [btBusy]="busy()" (click)="ask(claim)">{{ busy() ? 'Sending…' : 'Send request' }}</button>
                      <button type="button" class="btn quiet" [disabled]="busy()" (click)="closeAsk(claim)">Cancel</button>
                    </div>
                  </div>
                }
                @if (problems()[claim.id]; as problem) {
                  <p class="problem under" role="status"><bt-icon name="circle-alert" [size]="14" />{{ problem }}</p>
                }
              }
            </li>
          }
        }
      </ul>
      @if (people().length > shownPeople) {
        <button type="button" class="btn quiet more" [attr.aria-expanded]="all()" (click)="all.set(!all())">{{ all() ? 'Show fewer people' : 'Show all ' + people().length + ' people' }}</button>
      }
    </section>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {style: 'display: block'},
})
export class WhoWorksHere {
  readonly people = input.required<readonly PersonGroup[]>();
  readonly reader = input.required<Reader>();
  readonly projectName = input.required<string>();
  readonly answered = output<Answered>();

  private readonly store = inject(BoardStore);
  private readonly host: ElementRef<HTMLElement> = inject(ElementRef);
  private readonly clock = inject(Clock);
  protected readonly max = MESSAGE_MAX;
  protected readonly all = signal(false);
  protected readonly asking = signal<string | null>(null);
  protected readonly draft = signal('');
  protected readonly busy = signal(false);
  protected readonly problems = signal<Readonly<Record<string, string>>>({});
  private readonly messages = viewChildren<ElementRef<HTMLTextAreaElement>>('message');

  protected readonly shown = computed(() => (this.all() ? this.people() : this.people().slice(0, SHOWN_PEOPLE)));
  protected readonly shownPeople = SHOWN_PEOPLE;
  private readonly zone = this.store.zone;

  protected titleOf = (session: PersonGroup['rows'][number]['session']) => sessionTitle(session, this.reader());
  protected doesOf = (row: PersonGroup['rows'][number]) => sessionDoes(row, this.clock.now(), this.zone());
  protected whereOf = sessionWhere;
  protected warningOf = (claim: Claim) => leaseWarning(claim, this.reader(), this.clock.now());
  protected first = (claim: Claim) => firstName(claim.holder.member?.display_name ?? 'the holder');
  protected labelOf = (claim: Claim) => resourceWords(claim.resource, claim.source).label;

  /**
   * This chat's own claims; without a session here, only the reader's claims held by chat and connector sessions
   * (D442): a claim of Claude Code or Codex on a device is that session's to release.
   */
  protected canRelease(claim: Claim): boolean {
    if (claim.state !== 'granted' || claim.fencing_token == null) return false;
    const reader = this.reader();
    if (reader.sessionId) return claim.holder.session?.id === reader.sessionId;
    return !!reader.memberId && claim.holder.member?.id === reader.memberId && claim.holder.device?.kind === 'connector';
  }

  protected canAsk(claim: Claim): boolean {
    const reader = this.reader();
    // A claim in a handoff (carried_by) cannot be asked for: the handoff already carries it.
    return claim.state === 'granted' && !!claim.holder.member && claim.holder.member.id !== reader.memberId && !claim.carried_by;
  }

  protected async release(claim: Claim, event: Event): Promise<void> {
    closePopover(event);
    const label = resourceWords(claim.resource, claim.source).label;
    // The first waiter gets an exclusive claim when it is released (R7): the board says who, from what it showed.
    const waiter = (this.store.snapshot()?.claims ?? []).find((one) => one.state === 'waiting' && one.queue_position === 1 && one.resource_key === claim.resource_key);
    const next = waiter?.holder.member ? ` ${waiter.holder.member.display_name} holds it now.` : '';
    const outcome = await this.store.act('baton_release', {claim: claim.id, fencing_token: claim.fencing_token});
    if (outcome.ok) this.answered.emit({key: `claim:${claim.id}`, said: `Released ${label}.${next}`});
    else if (outcome.message) this.problems.update((all) => ({...all, [claim.id]: outcome.message!}));
  }

  protected openAsk(claim: Claim, event: Event): void {
    closePopover(event);
    this.draft.set(`Could you hand ${resourceWords(claim.resource, claim.source).label} to me when you reach a stopping point?`);
    this.asking.set(claim.id);
    setTimeout(() => this.messages()[0]?.nativeElement.focus());
  }

  /** Esc or Cancel: the field closes and focus goes back to the claim's pill, where the ask began (WCAG 2.4.3). */
  protected closeAsk(claim: Claim): void {
    // While the request is sent, the field stays open, like Cancel beside it.
    if (this.busy()) return;
    this.asking.set(null);
    setTimeout(() => this.host.nativeElement.querySelector<HTMLButtonElement>(`bt-claim-pill[data-claim="${CSS.escape(claim.id)}"] button.pill`)?.focus());
  }

  protected async ask(claim: Claim): Promise<void> {
    const text = this.draft().trim();
    if (!text) return;
    this.busy.set(true);
    const outcome = await this.store.act('baton_request_handoff', {claim: claim.id, text});
    this.busy.set(false);
    if (outcome.ok) {
      this.asking.set(null);
      this.answered.emit({key: `claim:${claim.id}`, said: `Asked ${claim.holder.member?.display_name ?? 'the holder'}. You hear back in this chat and in your baton inbox.`});
    } else if (outcome.message) this.problems.update((all) => ({...all, [claim.id]: outcome.message!}));
  }
}

function closePopover(event: Event): void {
  const popover = (event.target as HTMLElement | null)?.closest('[popover]') as HTMLElement | null;
  if (popover?.matches(':popover-open')) popover.hidePopover();
}
