import {ChangeDetectionStrategy, Component, ElementRef, Injector, afterNextRender, computed, inject, input, output, signal, viewChild} from '@angular/core';
import {Icon} from '../icon/icon';
import {BusyButton} from '../busy-button/busy-button';
import {BusyDialog} from '../dialog/busy-dialog';

/** A person who can take the work: their open work against what they take on at once, and an away date. */
export interface GivePerson {
  readonly id: string;
  readonly name: string;
  readonly open: number;
  readonly capacity: number;
  /** "Jan 6" while they are away. */
  readonly away?: string | null;
  readonly you?: boolean;
}

/** A team of the project: a team can be responsible (R54, D278), and the first of its people to take it holds it. */
export interface GiveTeam {
  readonly id: string;
  readonly name: string;
  readonly size: number;
  /** Open work in the team's lane; null when the screen does not know it. */
  readonly laneOpen: number | null;
}

/** What is given, and who has it now. */
export interface GiveSubject {
  readonly title: string;
  readonly holder: {readonly kind: 'person' | 'team'; readonly id: string; readonly name: string; readonly away?: string | null} | null;
}

export interface Given {
  readonly to: {readonly kind: 'person' | 'team'; readonly id: string; readonly name: string};
  readonly reason: string;
  /** The toast that confirms it: "Given to Cara Lind. Raj sees your reason when back." */
  readonly toast: string;
}

/** More people than this and the dialog adds Find a person (console.md, Work). */
const FIND_FROM = 8;
/** The shortest reason the API takes for a give that replaces someone (assignment_reason, minLength 10). */
const REASON_MIN = 10;
/** The longest reason the API takes (assignment_reason, maxLength 500). */
const REASON_MAX = 500;

const first = (name: string) => name.split(/\s+/)[0] ?? name;
/** "4 of 5 open": open work of what a person takes on at once; "nothing open" for none, never "0 of 0". */
const openWords = (one: GivePerson) => (one.open ? `${one.open} of ${one.capacity} open` : 'nothing open');
let next = 0;

/**
 * Give to… (console.md, Work; D249, D278): the one dialog that changes who does a card, an item or a step. Who does
 * it next is one radio group: the people first under People, by name, each with their open work (an away date in
 * warning ink, the current holder shown but not selectable), then the project's teams under Teams. Past 8 people,
 * Find a person sits above them, takes the focus, filters people and teams as you type, keeps the chosen row, and
 * says the count in a polite status; the list scrolls under it. After a choice, the consequences follow in a polite
 * region, the reason names who sees it, and the primary is named by its result.
 */
@Component({
  selector: 'bt-give-dialog',
  imports: [BusyButton, BusyDialog, Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <!-- While baton gives it, Escape is a way out like Keep: the dialog stays until baton answers. -->
    <dialog #dialog [attr.aria-labelledby]="id + '-t'" [btBusy]="busy()" (close)="onClose()">
      <form class="dlg give-dlg" method="dialog" (submit)="submit($event)">
        <h1 [id]="id + '-t'">Give {{ subject().title }} to…</h1>
        <fieldset class="choice give-list">
          <legend>Who does it next</legend>
          @if (many()) {
            <div class="give-find">
              <label class="search">
                <bt-icon name="search" />
                <span class="vh">Find a person</span>
                <input #find type="search" placeholder="Find a person" autocomplete="off" [value]="words()" (input)="words.set($any($event.target).value)" />
              </label>
              <p class="give-found" role="status">{{ found() }}</p>
            </div>
          }
          <div class="give-scroll" [class.many]="many()">
            <div class="give-group" role="group" [attr.aria-labelledby]="id + '-people'" [hidden]="!shownPeople().length">
              <p class="give-head" [id]="id + '-people'">People</p>
              <div class="give-opts">
                @for (one of sortedPeople(); track one.id) {
                  <label class="opt" [hidden]="!isShown('person:' + one.id, one.name)">
                    <input type="radio" [name]="id + '-to'" [value]="'person:' + one.id" [attr.aria-label]="one.name + ', ' + personWords(one)" [disabled]="isHolder('person', one.id)" [checked]="chosen() === 'person:' + one.id" (change)="chosen.set('person:' + one.id)" />
                    <b>{{ one.name }}@if (one.you) {<span class="muted"> (you)</span>}</b><span class="vh">, </span>
                    <span class="explain" [class.warn-text]="!!one.away && !isHolder('person', one.id)">{{ personWords(one) }}</span>
                  </label>
                }
              </div>
            </div>
            @if (teams().length) {
              <div class="give-group" role="group" [attr.aria-labelledby]="id + '-teams'" [hidden]="!shownTeams().length">
                <p class="give-head" [id]="id + '-teams'">Teams</p>
                <div class="give-opts">
                  @for (one of teams(); track one.id) {
                    <label class="opt" [hidden]="!isShown('team:' + one.id, one.name)">
                      <input type="radio" [name]="id + '-to'" [value]="'team:' + one.id" [attr.aria-label]="one.name + ', ' + teamWords(one)" [disabled]="isHolder('team', one.id)" [checked]="chosen() === 'team:' + one.id" (change)="chosen.set('team:' + one.id)" />
                      <b>{{ one.name }}</b><span class="vh">, </span>
                      <span class="explain">{{ teamWords(one) }}</span>
                    </label>
                  }
                </div>
              </div>
            }
          </div>
        </fieldset>
        <ul class="consequences" aria-live="polite">
          @for (line of consequences(); track line) {
            <li>{{ line }}</li>
          }
        </ul>
        <div class="field">
          <label [for]="id + '-why'">{{ why() }}</label>
          <textarea [id]="id + '-why'" [value]="reason()" [maxLength]="reasonMax" [attr.aria-describedby]="id + '-count'" (input)="reason.set($any($event.target).value)"></textarea>
          <span class="counter" [id]="id + '-count'" [attr.data-short]="!reasoned()">{{ counter() }}</span>
        </div>
        @if (error(); as error) {
          <p class="error-line" role="alert"><bt-icon name="circle-x" /> <span>{{ error }}</span></p>
        }
        <div class="actions">
          <button type="button" class="btn" [disabled]="busy()" (click)="close()">{{ keep() }}</button>
          <button type="submit" class="btn primary" [disabled]="!target() || !reasoned()" [btBusy]="busy()" [btWorking]="working()">{{ busy() ? working() : action() }}</button>
        </div>
      </form>
    </dialog>
  `,
})
export class GiveDialog {
  readonly subject = input.required<GiveSubject>();
  readonly people = input.required<readonly GivePerson[]>();
  readonly teams = input<readonly GiveTeam[]>([]);
  /** The project, for the sentence when nobody matches: "Nobody in EU fee launch matches …". */
  readonly place = input('this project');
  /** The person chosen before the dialog opens, such as the Move to menu's Give to group. */
  readonly preselected = input<string | null>(null);
  /** Why the last attempt was refused, in the problem's sentence. */
  readonly error = input<string | null>(null);
  readonly busy = input(false);
  readonly given = output<Given>();
  readonly dismissed = output<void>();

  protected readonly id = `bt-give-${next++}`;
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly findField = viewChild<ElementRef<HTMLInputElement>>('find');
  private readonly injector = inject(Injector);
  protected readonly chosen = signal<string | null>(null);
  protected readonly words = signal('');
  protected readonly reason = signal('');

  protected readonly many = computed(() => this.people().length > FIND_FROM);
  protected readonly sortedPeople = computed(() => [...this.people()].sort((a, b) => a.name.localeCompare(b.name)));
  private readonly filter = computed(() => (this.many() ? this.words().trim().toLowerCase() : ''));
  protected readonly shownPeople = computed(() => this.sortedPeople().filter((one) => this.isShown(`person:${one.id}`, one.name)));
  protected readonly shownTeams = computed(() => this.teams().filter((one) => this.isShown(`team:${one.id}`, one.name)));
  /** The polite count under Find a person, or the sentence when nobody matches. */
  protected readonly found = computed(() => {
    const words = this.words().trim();
    if (!words) return '';
    const people = this.shownPeople().length;
    const teams = this.shownTeams().length;
    if (!people && !teams) return `Nobody in ${this.place()} matches “${words}”. Search by first or last name, or by team.`;
    const parts = [people ? `${people} ${people === 1 ? 'person' : 'people'}` : null, teams ? `${teams} ${teams === 1 ? 'team' : 'teams'}` : null].filter(Boolean);
    return `${parts.join(' and ')} ${people + teams === 1 ? 'matches' : 'match'}`;
  });

  /** Who or which team is chosen. */
  protected readonly target = computed<Given['to'] | null>(() => {
    const chosen = this.chosen();
    if (!chosen) return null;
    const [kind, id] = [chosen.slice(0, chosen.indexOf(':')), chosen.slice(chosen.indexOf(':') + 1)];
    if (kind === 'team') {
      const team = this.teams().find((one) => one.id === id);
      return team ? {kind: 'team', id, name: team.name} : null;
    }
    const person = this.people().find((one) => one.id === id);
    return person ? {kind: 'person', id, name: person.name} : null;
  });
  private readonly short = (to: Given['to']) => (to.kind === 'team' ? `the ${to.name}` : first(to.name));
  /** A give that replaces someone waits for its reason, as long as the API asks for it (R16.19, R54.4). */
  protected readonly reasoned = computed(() => !this.subject().holder || this.reason().trim().length >= REASON_MIN);
  protected readonly reasonMax = REASON_MAX;
  /**
   * Under the reason, as ReasonDialog says it: "4 more characters" while the give waits for it, counted as baton
   * counts the reason, without the spaces around it; then "488 left" of what the field takes, spaces included.
   */
  protected readonly counter = computed(() => {
    const missing = this.subject().holder ? REASON_MIN - this.reason().trim().length : 0;
    if (missing > 0) return `${missing} more ${missing === 1 ? 'character' : 'characters'}`;
    return `${REASON_MAX - this.reason().length} left`;
  });

  protected readonly consequences = computed(() => {
    const to = this.target();
    if (!to) return [];
    const holder = this.subject().holder;
    const lines: string[] = [];
    if (holder?.kind === 'person') lines.push(holder.away ? `${holder.name} is away until ${holder.away} and sees your reason when back.` : `${holder.name} is told, with your reason.`);
    else if (holder?.kind === 'team') lines.push(`It leaves the ${holder.name}’s lane.`);
    if (to.kind === 'team') {
      const team = this.teams().find((one) => one.id === to.id)!;
      lines.push(`It goes to the ${team.name}’s lane: the first of its ${team.size} ${team.size === 1 ? 'person' : 'people'} to take it holds it.`);
    } else {
      const person = this.people().find((one) => one.id === to.id)!;
      lines.push(`${person.name} finds it in the inbox. ${first(person.name)} has ${openWords(person)}, ${person.open + 1} after this.`);
    }
    return lines;
  });
  protected readonly why = computed(() => {
    const holder = this.subject().holder;
    const to = this.target();
    const was = holder?.kind === 'person' ? first(holder.name) : null;
    if (!to) return was ? `Why, shown to ${was} and the person you choose` : 'Why, shown to the person you choose';
    return was ? `Why, shown to ${was} and ${this.short(to)}` : `Why, shown to ${this.short(to)}`;
  });
  protected readonly keep = computed(() => {
    const holder = this.subject().holder;
    if (!holder) return 'Cancel';
    return holder.kind === 'team' ? `Keep it with the ${holder.name}` : `Keep it with ${first(holder.name)}`;
  });
  protected readonly action = computed(() => {
    const to = this.target();
    return to ? `Give it to ${this.short(to)}` : 'Give it';
  });
  protected readonly working = computed(() => {
    const to = this.target();
    return to ? `Giving it to ${this.short(to)}…` : 'Giving it…';
  });

  protected isHolder(kind: 'person' | 'team', id: string): boolean {
    const holder = this.subject().holder;
    return !!holder && holder.kind === kind && holder.id === id;
  }

  /** A row stays while it matches the words found, or while it is the chosen one. */
  protected isShown(key: string, name: string): boolean {
    const words = this.filter();
    return !words || name.toLowerCase().includes(words) || this.chosen() === key;
  }

  protected personWords(one: GivePerson): string {
    if (this.isHolder('person', one.id)) return 'Has it now';
    const room = openWords(one);
    return one.away ? `${room}, away until ${one.away}` : room;
  }

  protected teamWords(one: GiveTeam): string {
    if (this.isHolder('team', one.id)) return 'Has it now';
    const size = `${one.size} ${one.size === 1 ? 'person' : 'people'}`;
    if (one.laneOpen === null) return size;
    return `${size}, ${one.laneOpen ? `${one.laneOpen} open in its lane` : 'nothing in its lane'}`;
  }

  open(): void {
    this.chosen.set(this.preselected());
    this.words.set('');
    this.reason.set('');
    const dialog = this.dialog().nativeElement;
    if (!dialog.open) dialog.showModal();
    afterNextRender(
      () => {
        const target = this.many() ? this.findField()?.nativeElement : dialog.querySelector<HTMLInputElement>('input[type="radio"]:checked, input[type="radio"]:not(:disabled)');
        target?.focus();
      },
      {injector: this.injector},
    );
  }

  close(): void {
    const dialog = this.dialog().nativeElement;
    if (dialog.open) dialog.close();
  }

  protected onClose(): void {
    this.dismissed.emit();
  }

  protected submit(event: Event): void {
    event.preventDefault();
    const to = this.target();
    if (!to || !this.reasoned()) return;
    const holder = this.subject().holder;
    const after = holder?.kind === 'person' ? ` ${first(holder.name)} ${holder.away ? 'sees your reason when back' : 'is told'}.` : '';
    this.given.emit({to, reason: this.reason().trim(), toast: `Given to ${to.kind === 'team' ? `the ${to.name}` : to.name}.${after}`});
  }
}
