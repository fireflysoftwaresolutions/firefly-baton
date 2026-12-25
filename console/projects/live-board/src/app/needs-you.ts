import {ChangeDetectionStrategy, Component, ElementRef, inject, input, output, signal, viewChildren} from '@angular/core';
import {BusyButton, ClaimPill, Icon, StateChip, firstName, type Claim} from 'baton-ui';
import {placeWord, type ConflictCard, type NeedCard, type Reader, type WaiterCard} from './board-model';
import {BoardStore} from './board-store';
import {HandoffCard} from './handoff-card';
import {Said} from './said';

const MESSAGE_MAX = 2000;

/** What a card's action did, for the board's status line and focus. */
export interface Answered {
  readonly key: string;
  readonly said: string;
}

/**
 * Needs you: one card per ask, its one action first, named by its result (docs/design/mcp-app.md). A conflict of
 * the reader's agent, someone waiting for the reader's claim, a handoff, a step approval. Every action is a tool
 * call the host asks the member to confirm; the card says the consequence before, and why it failed in place. A
 * conflict the reader waits on, and a request the reader answered, fold to one line.
 */
@Component({
  selector: 'bt-needs-you',
  imports: [BusyButton, ClaimPill, HandoffCard, Icon, Said, StateChip],
  template: `
    <section class="sec" aria-labelledby="needs-title">
      <h2 id="needs-title" tabindex="-1">Needs you</h2>
      <ul class="cards">
        @for (card of cards(); track card.key) {
          <li [attr.data-card]="card.key" [attr.data-folded]="isFolded(card) ? '' : null">
            @switch (card.kind) {
              @case ('handoff') {
                <bt-handoff-card [need]="card" [reader]="reader()" [projectName]="projectName()" (done)="answered.emit({key: card.key, said: $event})" />
              }
              @case ('waiter') {
                @if (card.answered; as answer) {
                  <article class="card need fold" [attr.aria-labelledby]="card.key + '-t'">
                    <span class="kind asks"><bt-icon name="hourglass" /></span>
                    <p class="fold-text"><span class="fold-title" role="heading" aria-level="3" [id]="card.key + '-t'">{{ card.title }}.</span>{{ ' ' }}<bdi dir="auto">{{ answer }}</bdi></p>
                    <button type="button" class="btn quiet" [btBusy]="busy() === card.key" btWorking="Handing over…" (click)="handOver(card)">{{ busy() === card.key ? 'Handing over…' : 'Hand it over' }}</button>
                    @if (problems()[card.key]; as problem) {
                      <p class="problem" role="status"><bt-icon name="circle-alert" [size]="14" />{{ problem }}</p>
                    }
                  </article>
                } @else {
                  <article class="card need" [attr.aria-labelledby]="card.key + '-t'">
                    <header>
                      <span class="kind asks"><bt-icon name="hourglass" /></span>
                      <div class="t">
                        <h3 [id]="card.key + '-t'">{{ card.title }}</h3>
                        <p class="meta">{{ card.meta }}</p>
                      </div>
                    </header>
                    @if (card.note; as note) {
                      <bt-said [text]="note" [lines]="2" />
                    }
                    <p class="consequence">{{ card.before }}</p>
                    @if (answering() === card.key) {
                      <!-- No form submission: a host's sandboxed frame may not allow forms, so the buttons act on click. -->
                      <div class="reason" role="group" [attr.aria-label]="'Answer ' + receiverFirst(card)" (keydown.escape)="closeNotYet(card)">
                        <label class="field" [for]="card.key + '-ans'">
                          Answer to {{ receiverFirst(card) }}
                          <textarea #message [id]="card.key + '-ans'" rows="3" [attr.maxlength]="max" [value]="drafts()[card.key] ?? card.notYetText" (input)="draft(card.key, message.value)"></textarea>
                        </label>
                        <div class="actions">
                          <button type="button" class="btn" [btBusy]="busy() === card.key" (click)="notYet(card)">{{ busy() === card.key ? 'Sending…' : 'Send not yet' }}</button>
                          <button type="button" class="btn quiet" [disabled]="busy() === card.key" (click)="closeNotYet(card)">Cancel</button>
                        </div>
                      </div>
                    }
                    @if (problems()[card.key]; as problem) {
                      <p class="problem" role="status"><bt-icon name="circle-alert" [size]="14" />{{ problem }}</p>
                    }
                    @if (answering() !== card.key) {
                      <footer>
                        <button type="button" class="btn" data-first [btBusy]="busy() === card.key" btWorking="Handing over…" (click)="handOver(card)">{{ busy() === card.key ? 'Handing over…' : 'Hand it over' }}</button>
                        @if (card.request?.state === 'open') {
                          <button type="button" class="btn quiet" [attr.data-not-yet]="card.key" [disabled]="busy() === card.key" (click)="openNotYet(card)">Not yet</button>
                        }
                      </footer>
                    }
                  </article>
                }
              }
              @case ('conflict') {
                @if (card.folded && asking() !== card.key) {
                  <article class="card need fold" [attr.aria-labelledby]="card.key + '-t'">
                    <span class="kind warn-tile"><bt-icon name="triangle-alert" /></span>
                    <p class="fold-text"><span class="fold-title" role="heading" aria-level="3" [id]="card.key + '-t'">{{ card.title }}.</span> {{ card.place }}</p>
                    @if (!card.inHandoff) {
                      <button type="button" class="btn quiet" [attr.data-ask]="card.key" (click)="openAsk(card)">Ask {{ card.holderFirst }} to hand it over</button>
                    }
                  </article>
                } @else {
                  <article class="card need" [attr.aria-labelledby]="card.key + '-t'">
                    <header>
                      <span class="kind warn-tile"><bt-icon name="triangle-alert" /></span>
                      <div class="t">
                        <h3 [id]="card.key + '-t'">{{ card.title }}</h3>
                        <p class="meta">{{ card.meta }}</p>
                      </div>
                    </header>
                    @if (card.held; as held) {
                      <ul class="chips" aria-label="What it holds"><li><bt-claim-pill [claim]="held" [reader]="reader().memberId" /></li></ul>
                    } @else {
                      <ul class="chips" aria-label="What it holds">
                        @for (pattern of card.conflict.patterns; track pattern) {
                          <li><span class="pill m-exclusive"><bt-icon name="lock" [size]="14" /><span class="lbl key">{{ pattern }}</span></span></li>
                        }
                      </ul>
                    }
                    <p class="consequence">
                      {{ card.holds }}@if (card.conflict.reason; as reason) {
                        for <span class="vh">the reason {{ reason.author?.display_name ?? 'someone outside baton' }} wrote, </span><bdi dir="auto">“{{ reason.text }}”</bdi>
                      }. {{ card.place }}
                    </p>
                    @if (asking() === card.key) {
                      <div class="reason" role="group" [attr.aria-label]="'Ask ' + card.holderFirst" (keydown.escape)="closeAsk(card)">
                        <label class="field" [for]="card.key + '-msg'">
                          Message to {{ card.holderFirst }}
                          <textarea #message [id]="card.key + '-msg'" rows="3" [attr.maxlength]="max" [value]="drafts()[card.key] ?? card.askText" (input)="draft(card.key, message.value)"></textarea>
                        </label>
                        <div class="actions">
                          <button type="button" class="btn" [btBusy]="busy() === card.key" (click)="ask(card)">{{ busy() === card.key ? 'Sending…' : 'Send request' }}</button>
                          <button type="button" class="btn quiet" [disabled]="busy() === card.key" (click)="closeAsk(card)">Cancel</button>
                        </div>
                      </div>
                    }
                    @if (problems()[card.key]; as problem) {
                      <p class="problem" role="status"><bt-icon name="circle-alert" [size]="14" />{{ problem }}</p>
                    }
                    @if (asking() !== card.key) {
                      <footer>
                        @if (!card.inHandoff) {
                          <button type="button" class="btn" data-first [attr.data-ask]="card.key" (click)="openAsk(card)">Ask {{ card.holderFirst }} to hand it over</button>
                        }
                        <button type="button" class="btn quiet" [attr.data-first]="card.inHandoff ? '' : null" (click)="wait(card)">Wait</button>
                      </footer>
                    }
                  </article>
                }
              }
              @case ('approval') {
                <article class="card need" [attr.aria-labelledby]="card.key + '-t'">
                  <header>
                    <span class="kind asks"><bt-icon name="badge-check" /></span>
                    <div class="t">
                      <h3 [id]="card.key + '-t'">{{ card.title }}</h3>
                      <p class="meta">{{ card.meta }}</p>
                    </div>
                  </header>
                  @if (card.marks.length) {
                    <ul class="chips" aria-label="Marks of its results">
                      @for (mark of card.marks; track mark) {
                        <li><bt-state-chip group="marks" [state]="mark" /></li>
                      }
                    </ul>
                  }
                  <p class="consequence">An approval needs its evidence, so you approve it in baton.</p>
                  @if (store.consoleUrl(); as base) {
                    <footer>
                      <a class="btn" data-first [href]="base + '/inbox'" (click)="$event.preventDefault(); store.openConsole('/inbox')">Review it in baton<bt-icon name="external-link" [size]="14" /></a>
                    </footer>
                  }
                </article>
              }
            }
          </li>
        }
      </ul>
    </section>
  `,
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {style: 'display: block'},
})
export class NeedsYou {
  readonly cards = input.required<readonly NeedCard[]>();
  readonly reader = input.required<Reader>();
  readonly projectName = input.required<string>();
  readonly answered = output<Answered>();

  protected readonly store = inject(BoardStore);
  protected readonly max = MESSAGE_MAX;
  protected readonly busy = signal<string | null>(null);
  protected readonly problems = signal<Readonly<Record<string, string>>>({});
  /** The conflict whose message field is open. */
  protected readonly asking = signal<string | null>(null);
  /** The waiter card whose Not yet field is open. */
  protected readonly answering = signal<string | null>(null);
  protected readonly drafts = signal<Readonly<Record<string, string>>>({});
  private readonly messages = viewChildren<ElementRef<HTMLTextAreaElement>>('message');

  protected isFolded(card: NeedCard): boolean {
    return (card.kind === 'conflict' && card.folded && this.asking() !== card.key) || (card.kind === 'waiter' && !!card.answered);
  }

  protected receiverFirst(card: WaiterCard): string {
    return firstName(card.receiver?.display_name ?? 'them');
  }

  protected async handOver(card: WaiterCard): Promise<void> {
    const receiver = card.receiver;
    if (!receiver || card.mine.fencing_token == null) return;
    const mine: Claim = card.mine;
    // The claim is carried by the handoff until the receiver accepts; the next read leaves the card out.
    await this.run(card.key, 'baton_handoff', {receiver: {kind: 'member', member: receiver.id}, claims: [{claim: mine.id, fencing_token: mine.fencing_token}], context: {}}, `Handed over. ${receiver.display_name} gets ${this.label(card)} after accepting.`);
  }

  protected openNotYet(card: WaiterCard): void {
    this.problems.update((all) => ({...all, [card.key]: ''}));
    this.answering.set(card.key);
    setTimeout(() => this.messages()[0]?.nativeElement.focus());
  }

  protected closeNotYet(card: WaiterCard): void {
    // While the answer is sent, it stays open: Esc would otherwise bring back a Hand it over nobody pressed, working.
    if (this.busy() === card.key) return;
    this.answering.set(null);
    setTimeout(() => (document.querySelector(`[data-not-yet="${card.key}"]`) as HTMLElement | null)?.focus());
  }

  /** Answers the open request (`baton_answer`): the waiter keeps their place in line, and the card folds. */
  protected async notYet(card: WaiterCard): Promise<void> {
    const request = card.request;
    const text = (this.drafts()[card.key] ?? card.notYetText).trim();
    if (!request || !text) return;
    const first = this.receiverFirst(card);
    const position = card.waiter?.queue_position;
    const place = card.waiter ? ` ${first} stays ${position ? `${placeWord(position)} in line` : 'in line'}.` : '';
    const ok = await this.run(card.key, 'baton_answer', {request: request.id, text}, `Answered ${first}: not yet.${place}`);
    if (ok) this.answering.set(null);
  }

  protected openAsk(card: ConflictCard): void {
    this.problems.update((all) => ({...all, [card.key]: ''}));
    this.store.unfold(card.key);
    this.asking.set(card.key);
    setTimeout(() => this.messages()[0]?.nativeElement.focus());
  }

  protected closeAsk(card: ConflictCard): void {
    if (this.busy() === card.key) return;
    this.asking.set(null);
    setTimeout(() => (document.querySelector(`[data-ask="${card.key}"]`) as HTMLElement | null)?.focus());
  }

  protected draft(key: string, text: string): void {
    this.drafts.update((all) => ({...all, [key]: text}));
  }

  protected async ask(card: ConflictCard): Promise<void> {
    const text = (this.drafts()[card.key] ?? card.askText).trim();
    if (!text) return;
    const holder = card.conflict.holder.member?.display_name ?? 'the holder';
    const ok = await this.run(card.key, 'baton_request_handoff', {claim: card.conflict.claim, text}, `Asked ${holder}. You hear back in this chat and in your baton inbox.`);
    if (ok) this.asking.set(null);
  }

  /** Changes nothing in baton: the reader's waiting claim is the wait. The card folds to one line with the place. */
  protected wait(card: ConflictCard): void {
    this.store.fold(card.key);
    this.answered.emit({key: card.key, said: 'Waiting. Your agent keeps its place in line.'});
  }

  private label(card: WaiterCard): string {
    return card.title.replace(/^.+? waits for /, '');
  }

  private async run(key: string, tool: string, args: Record<string, unknown>, said: string): Promise<boolean> {
    this.busy.set(key);
    this.problems.update((all) => ({...all, [key]: ''}));
    const outcome = await this.store.act(tool, args);
    this.busy.set(null);
    if (outcome.ok) {
      this.answered.emit({key, said});
      return true;
    }
    if (outcome.message) this.problems.update((all) => ({...all, [key]: outcome.message!}));
    return false;
  }
}
