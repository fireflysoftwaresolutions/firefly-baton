import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, inject, signal} from '@angular/core';
import {RouterLink} from '@angular/router';
import {debounceTime, firstValueFrom} from 'rxjs';
import {CopyDetails, AgentMark, Avatar, Banner, Icon, LiveAnnouncer, Rows, Skeleton, StateChip, TeamMark, type Trail, type WorkUnit, type WorkUnitCounts} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {LiveStream} from '../../core/live-stream';
import {Projects, teamLine} from '../../core/projects';
import {projectLink} from '../../core/routes';
import {ConsoleSession} from '../../core/session';
import {PageHead} from '../../ui/page-head';
import {myWorkChange, myWorkContext, myWorkGroups, teamWorkLine} from './my-work-model';

const RETRY_MS = 10_000;
const SLOW_MS = 10_000;
/** How long a row that arrives keeps the selected background. */
const ARRIVED_MS = 2_000;
/** The shell's polite region speaks a summary at most this often (LiveAnnouncer). */
const SUMMARY_MS = 10_000;

/**
 * My work (console.md, You › My work): the items and steps the reader and their agents are responsible for, in every
 * project, in one row list per project (D480); the context line counts them, the total first (D481); one line under
 * the last card counts the work given to the reader's teams, which the Inbox lets them take (D472).
 */
@Component({
  selector: 'bt-my-work-page',
  imports: [CopyDetails, AgentMark, Avatar, Banner, Icon, PageHead, RouterLink, Rows, Skeleton, StateChip, TeamMark],
  template: `
    <bt-page-head heading="My work" [trail]="trail" [answer]="context()" [busy]="!loaded() && !failure()" [phoneLines]="2" />

    @if (failure() && !loaded()) {
      <bt-banner tone="danger" live="alert" heading="baton could not load your work">
        Nothing changed, and your agents keep working. Your Inbox still shows what waits for you. The page tries again in 10 seconds.
        <button actions type="button" class="btn" (click)="load()">Try again</button>
        <bt-copy-details actions [failure]="failure()" />
      </bt-banner>
    } @else if (!loaded()) {
      <section class="card list mine-list" btSkeleton>
        <header><div class="t"><p class="title">EU fee launch</p><p class="meta">Payments team</p></div><span class="btn quiet open-work">Open Work in a project</span></header>
        <div class="row-head"><span>Work</span><span>State</span><span>Who does it</span><span class="end">Due</span></div>
        <div class="row-list lined">
          @for (row of skeletonRows; track $index) {
            <div class="row-item">
              <span class="cell work"><span class="kind-tile"></span><span class="stack"><span class="row-link trunc">{{ row }}</span><span class="caption trunc">Writing</span></span></span>
              <span class="cell state"><span class="stack"><span class="chip">In progress</span></span></span>
              <span class="cell who"><span class="avatar sm"></span><span class="trunc">Someone on it</span></span>
              <span class="cell end due-cell"><span class="trunc">Jan 9</span></span>
            </div>
          }
        </div>
      </section>
      @if (slow()) {
        <p class="slow" role="status">Still loading. baton answers slowly right now.</p>
      }
    } @else {
      @if (!groups().length) {
        <section class="empty" aria-labelledby="mine-empty">
          <h2 id="mine-empty" tabindex="-1">How work gets here</h2>
          <p>An item or a step is yours when someone gives it to you or your agent, or when you take it. It stays here, from every project, until it closes.</p>
          @if (projects.lastProject(); as last) {
            <p><a class="btn" [routerLink]="workOf(last.key)">Find work in {{ last.name }}</a></p>
          }
        </section>
      } @else {
        <div class="mine-cards" btRows>
          @for (group of groups(); track group.project?.id ?? 'none') {
            @let id = 'mine-' + (group.project?.id ?? 'none');
            <section class="card list mine-list region" [attr.aria-labelledby]="id" [attr.data-card]="group.project?.id ?? 'none'">
              <header>
                @if (group.project; as place) {
                  <div class="t"><h2 class="title" [id]="id" tabindex="-1">{{ place.name }}</h2><p class="meta">{{ teamLine(place.team.name) }}</p></div>
                  <a class="btn quiet open-work" [routerLink]="workOf(place.key)">Open Work in {{ place.name }}</a>
                } @else {
                  <div class="t"><h2 class="title" [id]="id" tabindex="-1">Not in a project</h2></div>
                }
              </header>
              <div class="row-head" aria-hidden="true"><span>Work</span><span>State</span><span>Who does it</span><span class="end">Due</span></div>
              <ul class="row-list lined">
                @for (row of group.rows; track row.unit.unit) {
                  <li class="row-item" [class.is-new]="arrived().has(row.unit.unit)" [attr.data-unit]="row.unit.unit">
                    <span class="cell work">
                      <span class="kind-tile" [class.n]="row.tile.number !== null" aria-hidden="true">
                        @if (row.tile.icon; as icon) {
                          <bt-icon [name]="icon" />
                        } @else {
                          {{ row.tile.number }}
                        }
                      </span>
                      <span class="stack">
                        <a class="row-link trunc" [routerLink]="row.link.commands" [queryParams]="row.link.query" dir="auto">@if (row.tile.number !== null) {<span class="vh">{{ row.tile.number }} </span>}{{ row.unit.title }}</a>
                        @if (row.caption) {
                          <span class="caption trunc" dir="auto">{{ row.caption }}</span>
                        }
                      </span>
                    </span>
                    <span class="cell state">
                      <span class="stack">
                        @if (row.chip; as chip) {
                          <bt-state-chip [group]="chip.group" [state]="chip.state" [label]="chip.label" />
                        }
                        @if (row.under) {
                          <span class="under trunc" dir="auto">{{ row.under }}</span>
                        }
                      </span>
                    </span>
                    <span class="cell who" [class.by-agent]="row.who.mark === 'agent'">
                      @switch (row.who.mark) {
                        @case ('agent') {
                          <bt-agent-mark [person]="row.who.person" [agent]="row.who.agent ?? 'Agent'" />
                        }
                        @case ('team') {
                          <bt-team-mark [name]="row.who.words" />
                        }
                        @default {
                          <bt-avatar size="sm" [name]="row.who.person" />
                        }
                      }
                      <span class="trunc">{{ row.who.words }}</span>
                    </span>
                    <span class="cell end due-cell" [class.warn-text]="row.due.overdue" [class.muted]="row.due.none">
                      @if (row.due.overdue) {
                        <bt-icon name="calendar-clock" [size]="14" />
                      }
                      @if (!row.due.overdue && !row.due.none) {
                        <span class="due-word">Due </span>
                      }
                      <span class="due trunc">{{ row.due.text }}</span>
                    </span>
                  </li>
                }
              </ul>
            </section>
          }
        </div>
      }
      @if (teamWork(); as line) {
        <div class="team-line">
          <span class="icon" aria-hidden="true"><bt-icon name="users" /></span>
          <p><span class="sentence">{{ line }}</span> <a routerLink="/inbox">Open the Inbox</a></p>
        </div>
      }
    }
  `,
  styles: `
    .mine-cards {
      display: grid;
      gap: var(--space-6);
    }
    .mine-cards > .region + .region {
      margin-top: 0;
    }
    .mine-list .row-head,
    .mine-list .row-item {
      /* Due fits its longest phrase beside the calendar icon: Overdue, due Dec 20; Who does it fits a person and their agent. */
      --cols: minmax(14rem, 1.6fr) minmax(11rem, 0.8fr) minmax(12rem, 1.2fr) 10.5rem;
    }
    .mine-list .row-list {
      margin: 0;
      padding: 0;
      list-style: none;
    }
    .mine-list .row-item {
      align-items: start;
      min-block-size: 56px;
    }
    .mine-list .row-item.is-new {
      background: var(--selected);
    }
    .mine-list .cell {
      align-items: flex-start;
    }
    .mine-list .stack {
      display: flex;
      flex-direction: column;
      align-items: flex-start;
      gap: var(--space-1);
      min-width: 0;
    }
    .mine-list .stack > .row-link,
    .mine-list .who,
    .mine-list .due-cell {
      min-block-size: var(--layout-avatar-sm);
      align-items: center;
    }
    .mine-list .stack > .row-link {
      display: block;
      max-width: 100%;
      line-height: var(--layout-avatar-sm);
    }
    .mine-list .caption,
    .mine-list .under {
      max-width: 100%;
      font: var(--type-caption);
      color: var(--muted);
    }
    .mine-list .kind-tile.n {
      font: var(--type-label);
      font-variant-numeric: tabular-nums;
      color: var(--muted);
    }
    .mine-list .due-word {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }
    .mine-list .due-cell.warn-text bt-icon {
      color: inherit;
    }
    .mine-list.skeleton :is(.kind-tile, .row-head > span) {
      color: transparent;
      background: var(--skeleton-tone);
      border-radius: var(--radius-xs);
    }
    .mine-list.skeleton .row-head > span {
      width: fit-content;
    }
    /* A placeholder is not a control: no pointer, even where it borrows a button's shape. */
    .mine-list.skeleton,
    .mine-list.skeleton * {
      cursor: default;
    }
    .mine-list header > .open-work {
      flex: none;
    }
    /* The icon beside one sentence that ends with its link, so the line reads as one statement at every width. */
    .team-line {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      align-items: start;
      column-gap: var(--space-2);
      margin-top: var(--space-4);
      color: var(--text);
    }
    .team-line p {
      margin: 0;
    }
    .team-line .sentence {
      margin-inline-end: var(--space-2);
    }
    /* One line tall, so the icon centers on the sentence's first line however the sentence wraps. */
    .team-line .icon {
      display: flex;
      align-items: center;
      block-size: 1lh;
      color: var(--muted);
    }
    .slow {
      padding: var(--space-4) 0;
      color: var(--muted);
    }
    #mine-empty:focus,
    .mine-list h2:focus {
      outline: none;
    }
    @media (prefers-reduced-motion: reduce) {
      .mine-list .row-item.is-new {
        background: none;
      }
    }
    @media (max-width: 759px) {
      .mine-list > header {
        flex-direction: column;
        align-items: flex-start;
      }
      .mine-list header > .open-work {
        margin-left: calc(-1 * var(--space-3));
      }
      /* A row is the tile beside three to five lines: the title with its chip, the caption, what it waits for, the
         due line, and who, only when an agent holds it. The cells give their parts to the row's grid. */
      .mine-list .row-item {
        grid-template-columns: var(--layout-avatar-sm) minmax(0, 1fr) auto;
        column-gap: var(--space-2);
        row-gap: var(--space-1);
      }
      .mine-list .row-item > .cell,
      .mine-list .row-item .stack {
        display: contents;
      }
      .mine-list .row-item .kind-tile {
        grid-column: 1;
        grid-row: 1;
      }
      .mine-list .row-item .row-link {
        grid-column: 2;
        grid-row: 1;
      }
      .mine-list .row-item :is(bt-state-chip, .stack > .chip) {
        grid-column: 3;
        grid-row: 1;
        align-self: center;
      }
      .mine-list .row-item :is(.caption, .under, .due-word, .due, .who > *, .due-cell > bt-icon) {
        grid-column: 2 / -1;
      }
      .mine-list .row-item .due-cell {
        display: flex;
        grid-column: 2 / -1;
        gap: var(--space-1);
        min-block-size: 0;
      }
      .mine-list .row-item .due-cell > * {
        grid-column: auto;
      }
      .mine-list .row-item .due-word {
        position: static;
        width: auto;
        height: auto;
        overflow: visible;
        clip-path: none;
      }
      .mine-list .row-item .who {
        display: flex;
        grid-column: 2 / -1;
        order: 1;
        min-block-size: 0;
      }
      .mine-list .row-item .who > * {
        grid-column: auto;
      }
      .mine-list .row-item .who:not(.by-agent) {
        display: none;
      }
    }
  `,
})
export class MyWorkPage {
  private readonly api = inject(BatonApi);
  private readonly session = inject(ConsoleSession);
  private readonly directory = inject(Directory);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  protected readonly projects = inject(Projects);
  protected readonly trail: Trail = [{label: 'You', icon: 'user'}];
  protected readonly teamLine = teamLine;
  protected readonly skeletonRows = ['2 Market size', '3 Fees by country', 'Review and approve'];
  private readonly units = signal<readonly WorkUnit[] | null>(null);
  private readonly counts = signal<WorkUnitCounts | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly slow = signal(false);
  /** The rows that arrived with the last read, for two seconds. */
  protected readonly arrived = signal<ReadonlySet<string>>(new Set());
  private retry: ReturnType<typeof setTimeout> | null = null;
  private slowTimer: ReturnType<typeof setTimeout> | null = null;
  private arrivedTimer: ReturnType<typeof setTimeout> | null = null;
  /** What the last spoken summary covered, and when it was spoken. */
  private spoken: {units: readonly WorkUnit[]; at: number} | null = null;
  private latest: readonly WorkUnit[] = [];
  private catchUp: ReturnType<typeof setTimeout> | null = null;

  protected readonly loaded = computed(() => this.units() !== null && this.projects.loaded());
  protected readonly groups = computed(() => myWorkGroups(this.units() ?? [], this.projects.all()));
  protected readonly context = computed(() => {
    if (this.failure() && !this.loaded()) return 'Your work could not load';
    if (!this.loaded()) return 'Loading your work…';
    return myWorkContext(this.groups());
  });
  /** The names of the teams the reader works in (never as a viewer), for the team line. */
  private readonly teamNames = computed(() => {
    const reader = this.session.me()?.member.id;
    return this.directory
      .teams()
      .filter((team) => !team.archived && (team.members ?? []).some((one) => one.member.id === reader && one.role !== 'viewer'))
      .map((team) => team.name);
  });
  protected readonly teamWork = computed(() => {
    const counts = this.counts();
    return counts ? teamWorkLine(counts, this.teamNames()) : null;
  });
  protected readonly workOf = (key: string) => projectLink(key, 'work');

  constructor() {
    void this.directory.load();
    void this.load();
    this.slowTimer = setTimeout(() => this.slow.set(true), SLOW_MS);
    const live = inject(LiveStream)
      .on('item.', 'step.', 'assignment.')
      .pipe(debounceTime(300))
      .subscribe(() => void this.load());
    inject(DestroyRef).onDestroy(() => {
      live.unsubscribe();
      for (const timer of [this.retry, this.slowTimer, this.arrivedTimer, this.catchUp]) if (timer) clearTimeout(timer);
    });
  }

  protected async load(): Promise<void> {
    if (this.retry) clearTimeout(this.retry);
    try {
      const units: WorkUnit[] = [];
      let counts: WorkUnitCounts | null = null;
      let cursor: string | undefined;
      do {
        const page = await firstValueFrom(this.api.get('/v1/assignments', {query: {holder: 'me', role: 'responsible', open: true, limit: 200, cursor}}));
        units.push(...page.items);
        // The counts come on the first page only.
        counts ??= page.counts ?? null;
        cursor = page.next_cursor ?? undefined;
      } while (cursor);
      this.show(units);
      this.counts.set(counts);
      this.failure.set(null);
    } catch (error) {
      this.failure.set(toApiError(error));
      this.retry = setTimeout(() => void this.load(), RETRY_MS);
    } finally {
      if (this.slowTimer) clearTimeout(this.slowTimer);
      this.slow.set(false);
    }
  }

  /** Shows a new read: marks what arrived, keeps the focus when its row leaves, and summarizes the change. */
  private show(units: readonly WorkUnit[]): void {
    const before = this.units();
    const focus = before ? this.focusedRow() : null;
    this.units.set(units);
    if (!before) {
      this.spoken = {units, at: Number.NEGATIVE_INFINITY};
      return;
    }
    const was = new Set(before.map((unit) => unit.unit));
    const added = units.filter((unit) => !was.has(unit.unit)).map((unit) => unit.unit);
    if (added.length) {
      this.arrived.set(new Set(added));
      if (this.arrivedTimer) clearTimeout(this.arrivedTimer);
      this.arrivedTimer = setTimeout(() => this.arrived.set(new Set()), ARRIVED_MS);
    }
    if (focus && !units.some((unit) => unit.unit === focus.unit)) afterNextRender(() => this.refocus(focus), {injector: this.injector});
    this.summarize(units);
  }

  /** One polite summary at most every 10 seconds, counting every change since the last one spoken. */
  private summarize(units: readonly WorkUnit[]): void {
    const spoken = this.spoken;
    if (!spoken) return;
    const words = myWorkChange(spoken.units, units);
    if (!words) return;
    const now = Date.now();
    this.announcer.summarize(words, now);
    const wait = spoken.at + SUMMARY_MS - now;
    if (wait <= 0) {
      this.spoken = {units, at: now};
      return;
    }
    this.latest = units;
    this.catchUp ??= setTimeout(() => {
      this.catchUp = null;
      this.spoken = {units: this.latest, at: Date.now()};
    }, wait);
  }

  private focusedRow(): {unit: string; card: string; index: number} | null {
    const active = this.host.nativeElement.ownerDocument.activeElement;
    const row = active instanceof HTMLElement ? active.closest<HTMLElement>('.mine-list .row-item') : null;
    const card = row?.closest<HTMLElement>('[data-card]');
    if (!row || !card) return null;
    return {unit: row.dataset['unit'] ?? '', card: card.dataset['card'] ?? '', index: [...card.querySelectorAll('.row-item')].indexOf(row)};
  }

  /** The focused row left: the next row of its card, the card's heading when it was the last, or the page's heading. */
  private refocus(focus: {card: string; index: number}): void {
    const root = this.host.nativeElement;
    const card = root.querySelector<HTMLElement>(`[data-card="${focus.card}"]`);
    const rows = card ? [...card.querySelectorAll<HTMLElement>('.row-item .row-link')] : [];
    const next = rows[Math.min(focus.index, rows.length - 1)] ?? card?.querySelector<HTMLElement>('h2') ?? root.querySelector<HTMLElement>('h1');
    next?.focus();
  }
}
