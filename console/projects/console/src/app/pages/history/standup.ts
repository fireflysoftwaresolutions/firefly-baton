import {HttpClient, HttpParams} from '@angular/common/http';
import {Component, DestroyRef, ElementRef, afterRenderEffect, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Avatar, Banner, Clock, Icon, READER_TIME_ZONE, Skeleton, StateChip, Toasts, type StandupReport, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {historyLink} from '../../core/routes';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {PageHead} from '../../ui/page-head';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {personMeta} from '../live/live-model';
import {HistoryTabs} from './history-tabs';
import {
  dayLabel,
  dayName,
  dayOf,
  dayWithYear,
  defaultDay,
  filteredOutLine,
  isDay,
  moreLabel,
  previousWeekday,
  shiftDay,
  standupCards,
  standupContext,
  standupWindow,
  type NoteRow,
  type StandupCard,
  type StandupGroup,
  type WorkRow,
} from './standup-model';

/** A group shows this many entries, then "Show 14 more closed". */
const SHOWN = 8;

interface TeamOption {
  readonly id: string;
  readonly name: string;
  readonly members: readonly {readonly id: string; readonly lead: boolean}[];
}

/**
 * History's Standup view (console.md, History: Standup; D930): what each person, with their agents, got done, started
 * and got stuck on that day. One card per person in name order; a day control in place of the time control; no
 * primary action, since it only reads. Copy as Markdown copies the text `baton standup --markdown` writes.
 */
@Component({
  selector: 'bt-standup-page',
  imports: [CopyDetails, Avatar, Banner, HistoryTabs, Icon, PageHead, ProjectUnavailable, RouterLink, Skeleton, StateChip],
  templateUrl: './standup.html',
  styleUrl: './standup.css',
})
export class StandupPage {
  /** The project in the address; none with All projects. */
  readonly org = input<string | undefined>(undefined);
  readonly project = input<string | undefined>(undefined);
  /** Query parameters (router input binding): the day, and the Person and Team filters. */
  readonly day = input<string | undefined>(undefined);
  readonly person = input<string | undefined>(undefined);
  readonly team = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly http = inject(HttpClient);
  private readonly router = inject(Router);
  private readonly reader = inject(ConsoleSession);
  private readonly toasts = inject(Toasts);
  private readonly clock = inject(Clock);
  private readonly readerZone = inject(READER_TIME_ZONE);
  private readonly host: ElementRef<HTMLElement> = inject(ElementRef);
  protected readonly time = inject(TimeControl);
  protected readonly projects = inject(Projects);

  protected readonly projectKey = computed(() => (this.org() && this.project() ? `${this.org()}/${this.project()}` : null));
  private readonly scope = computed(() => this.projects.scopeOf(this.projectKey()));
  protected readonly unavailable = computed(() => {
    const kind = this.scope().kind;
    return kind === 'missing' || kind === 'failed' ? kind : null;
  });
  private readonly readable = computed(() => this.scope().kind === 'all' || this.scope().kind === 'project');
  protected readonly across = computed(() => !this.projectKey());
  protected readonly scopeName = computed(() => {
    const key = this.projectKey();
    return key ? (this.projects.knownName(key) ?? 'this project') : (this.reader.me()?.organization.name ?? 'your projects');
  });
  protected readonly trail = computed<Trail>(() => {
    const key = this.projectKey();
    return key ? [this.projects.trailStep(key)] : [{label: 'All projects', icon: 'layers'}];
  });
  /** The day's time zone: the project's, or the reader's with All projects. */
  protected readonly zone = computed(() => {
    const scope = this.scope();
    return (scope.kind === 'project' && scope.project.time_zone) || this.readerZone;
  });
  protected readonly zoneName = computed(() => new Intl.DateTimeFormat('en-US', {timeZone: this.zone(), timeZoneName: 'short'}).formatToParts(this.clock.now()).find((part) => part.type === 'timeZoneName')?.value ?? this.zone());

  /** Advances every minute while the view is shown, so today stays today and today's report reads again. */
  private readonly tick = signal(0);
  protected readonly today = computed(() => {
    this.tick();
    return dayOf(this.clock.now(), this.zone());
  });
  /** A past moment the address carries (`as_of`, from Live or Results): that moment's day, up to that moment. */
  private readonly momentAt = computed(() => {
    const asOf = this.time.asOf();
    return asOf?.kind === 'time' ? asOf.at : null;
  });
  protected readonly shownDay = computed(() => {
    const asked = this.day();
    const today = this.today();
    if (isDay(asked)) return asked > today ? today : asked;
    const at = this.momentAt();
    return at ? dayOf(at, this.zone()) : defaultDay(this.clock.now(), this.zone());
  });
  protected readonly isToday = computed(() => this.shownDay() === this.today() && !this.momentAt());
  private readonly year = computed(() => Number(this.today().slice(0, 4)));
  /** "Fri, Dec 18", or "Sun, Dec 20, until 17:00" for a past moment. */
  protected readonly label = computed(() => {
    const at = this.momentAt();
    const day = dayLabel(this.shownDay(), this.year());
    if (!at) return day;
    const until = new Intl.DateTimeFormat('en-GB', {timeZone: this.zone(), hour: '2-digit', minute: '2-digit', hourCycle: 'h23'}).format(at);
    return `${day}, until ${until}`;
  });
  /** The whole day, the day button's description: "Friday, December 18, 2026". */
  protected readonly dayAccessibleName = computed(() => dayName(this.shownDay()));
  protected readonly weekdayBefore = computed(() => previousWeekday(this.shownDay()));
  protected readonly weekdayBeforeLabel = computed(() => dayLabel(this.weekdayBefore(), this.year()));
  protected readonly lastWeekday = computed(() => defaultDay(this.clock.now(), this.zone()));
  protected readonly lastWeekdayLabel = computed(() => dayLabel(this.lastWeekday(), this.year()));
  /** The oldest day baton keeps (GET /v1/meta's journal.oldest_as_of), as the day input's minimum. */
  protected readonly oldestDay = computed(() => {
    const oldest = this.reader.meta()?.journal?.oldest_as_of;
    return oldest ? dayOf(new Date(oldest), this.zone()) : null;
  });
  protected readonly tooOld = computed(() => {
    const oldest = this.oldestDay();
    return !!oldest && this.shownDay() < oldest;
  });
  protected readonly keeps = computed(() => {
    const months = this.reader.meta()?.journal?.retention_months ?? this.reader.me()?.organization.retention_months ?? 13;
    const oldest = this.oldestDay();
    return oldest ? `baton keeps ${months} months: the oldest day is ${dayWithYear(oldest)}.` : '';
  });

  protected readonly report = signal<StandupReport | null>(null);
  protected readonly loading = signal(false);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly denied = computed(() => this.failure()?.status === 403);
  /** baton answers 422 to a person or team the address names in a form it does not read: reading again cannot help. */
  protected readonly unreadable = computed(() => this.failure()?.status === 422);
  /** The organization's item types by key: undefined while they load, null when they could not. */
  private readonly typeNames = signal<ReadonlyMap<string, string> | null | undefined>(undefined);
  protected readonly teams = signal<readonly TeamOption[]>([]);
  protected readonly people = signal<readonly {readonly id: string; readonly name: string; readonly capabilities: readonly string[]}[]>([]);
  /** Groups the reader opened past their first eight entries, by card and group. */
  protected readonly opened = signal<ReadonlySet<string>>(new Set());
  /** Notes taller than three lines, which fold behind Show all; and those the reader unfolded. */
  protected readonly foldable = signal<ReadonlySet<string>>(new Set());
  protected readonly unfolded = signal<ReadonlySet<string>>(new Set());
  /** The context line once a new day loaded: the view's one polite announcement. */
  protected readonly announcement = signal('');
  protected readonly markdown = signal('');
  private readonly markdownDialog = viewChild<ElementRef<HTMLDialogElement>>('markdownDialog');
  private generation = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  private readonly readerId = computed(() => this.reader.me()?.member.id ?? null);
  private readonly memberParam = computed(() => {
    const person = this.person();
    return person === 'me' ? (this.readerId() ?? undefined) : person || undefined;
  });
  protected readonly filtered = computed(() => !!this.person() || !!this.team());
  private readonly teamFilter = computed(() => this.teams().find((team) => team.id === this.team()) ?? null);

  protected readonly cards = computed<StandupCard[]>(() => {
    const report = this.report();
    if (!report) return [];
    const types = this.typeNames();
    return standupCards(report, {
      reader: this.readerId(),
      zone: this.zone(),
      typeName: types === undefined ? undefined : types === null ? null : (key) => types.get(key) ?? null,
      projectName: this.across() ? (id) => this.projects.byId(id)?.name ?? null : null,
      history: historyLink(this.projectKey()),
    });
  });
  protected readonly answer = computed(() => {
    if (this.unavailable() === 'missing') return `No project ${this.projectKey()} that you can see`;
    if (this.unavailable() === 'failed') return 'baton could not load your projects';
    if (this.tooOld()) return `baton keeps no standup for ${this.label()}`;
    if (this.denied()) return `${this.scopeName()} is visible to its team only`;
    if (!this.report()) return this.failure() ? `The standup for ${this.label()} could not load` : `Loading the standup for ${this.label()}…`;
    return standupContext(this.cards(), {scope: this.scopeName(), across: this.across(), day: this.label(), today: this.isToday(), filtered: this.filtered()});
  });
  protected readonly filteredOut = computed(() => {
    const person = this.person();
    const name = person === 'me' ? (this.reader.me()?.member.display_name ?? null) : person ? (this.people().find((one) => one.id === person)?.name ?? null) : null;
    return filteredOutLine(name, this.teamFilter()?.name ?? null, this.scopeName());
  });
  protected readonly filterChips = computed(() => {
    const chips: {readonly param: 'person' | 'team'; readonly label: string}[] = [];
    const person = this.person();
    if (person) chips.push({param: 'person', label: person === 'me' ? 'Only me' : (this.people().find((one) => one.id === person)?.name ?? 'One person')});
    const team = this.teamFilter();
    if (team) chips.push({param: 'team', label: `${team.name} team`});
    return chips;
  });
  protected readonly filterCount = computed(() => this.filterChips().length);

  constructor() {
    effect(() => {
      this.projectKey();
      this.shownDay();
      this.zone();
      this.memberParam();
      this.team();
      this.time.param();
      const ready = this.readable() && !this.tooOld();
      untracked(() => {
        if (ready) void this.load(false);
        else this.report.set(null);
      });
    });
    void this.loadTypes();
    void this.loadPeople();
    void this.loadTeams();
    // Today reads again every minute and when the page regains focus, quietly; any day keeps "today" true.
    const minute = setInterval(() => {
      this.tick.update((value) => value + 1);
      if (this.isToday() && this.readable()) void this.load(true);
    }, 60_000);
    const focused = () => {
      if (this.isToday() && this.readable()) void this.load(true);
    };
    window.addEventListener('focus', focused);
    afterRenderEffect(() => {
      this.cards();
      this.unfolded();
      const tall = new Set<string>();
      for (const text of this.host.nativeElement.querySelectorAll<HTMLElement>('.standup-note-text[data-note]')) {
        if (text.classList.contains('folded') ? text.scrollHeight > text.clientHeight + 1 : this.unfolded().has(text.dataset['note']!)) tall.add(text.dataset['note']!);
      }
      const known = this.foldable();
      if (tall.size !== known.size || [...tall].some((id) => !known.has(id))) this.foldable.set(tall);
    });
    inject(DestroyRef).onDestroy(() => {
      this.generation++;
      clearInterval(minute);
      if (this.retryTimer) clearTimeout(this.retryTimer);
      window.removeEventListener('focus', focused);
    });
  }

  /** The read's parameters: the day's window, the place, the zone, the Person and Team filters, and a past moment. */
  private query(): Record<string, string> {
    const window = standupWindow(this.shownDay(), this.zone(), this.today());
    const scope = this.scope();
    const asOf = this.time.param() ?? window.asOf;
    const member = this.memberParam();
    const team = this.team();
    return {
      since: window.since,
      ...(asOf ? {as_of: asOf} : {}),
      ...(scope.kind === 'project' ? {project: scope.project.id} : {}),
      tz: this.zone(),
      ...(member ? {member} : {}),
      ...(team ? {team} : {}),
    };
  }

  /** Reads the day; a quiet read (today's minute, the page's focus) keeps the cards and announces nothing. */
  protected async load(quiet: boolean): Promise<void> {
    if (this.retryTimer) clearTimeout(this.retryTimer);
    const generation = ++this.generation;
    if (!quiet) {
      this.report.set(null);
      this.opened.set(new Set());
      this.unfolded.set(new Set());
    }
    this.loading.set(true);
    try {
      const report = await firstValueFrom(this.api.get('/v1/reports/standup', {query: this.query() as {since: string}}));
      if (generation !== this.generation) return;
      this.report.set(report);
      this.failure.set(null);
      if (!quiet) this.announcement.set(this.answer());
    } catch (error) {
      if (generation !== this.generation) return;
      const failure = toApiError(error);
      this.failure.set(failure);
      if (failure.status !== 403 && failure.status !== 422 && !quiet) this.retryTimer = setTimeout(() => void this.load(false), 10_000);
    } finally {
      if (generation === this.generation) this.loading.set(false);
    }
  }

  private async loadTypes(): Promise<void> {
    try {
      const types = await firstValueFrom(this.api.get('/v1/item-types', {query: {hidden: true}}));
      this.typeNames.set(new Map(types.map((type) => [type.key, type.name])));
    } catch {
      this.typeNames.set(null);
    }
  }

  private async loadPeople(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/members', {query: {limit: 200}}));
      this.people.set(
        page.items
          .map((member) => ({id: member.id, name: member.display_name, capabilities: member.capabilities ?? []}))
          .sort((a, b) => a.name.localeCompare(b.name, 'en-US')),
      );
    } catch {
      this.people.set([]);
    }
  }

  private async loadTeams(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}}));
      this.teams.set(
        page.items
          .filter((team) => !team.archived)
          .map((team) => ({id: team.id, name: team.name, members: (team.members ?? []).map((one) => ({id: one.member.id, lead: one.role === 'lead'}))}))
          .sort((a, b) => a.name.localeCompare(b.name, 'en-US')),
      );
    } catch {
      this.teams.set([]);
    }
  }

  /** "Payments team, research": the person's first team and the first thing they do, as on Live's cards. */
  protected metaOf(card: StandupCard): string | null {
    if (!card.memberId) return 'Recorded by an import or a service account that names no member.';
    const team = this.teams().find((one) => one.members.some((member) => member.id === card.memberId));
    const lead = !!team?.members.find((member) => member.id === card.memberId)?.lead;
    return personMeta(team ? {name: team.name, lead} : null, this.people().find((one) => one.id === card.memberId)?.capabilities);
  }

  // ------------------------------------------------------------------------------------------------ the day control

  protected showDay(day: string): void {
    void this.router.navigate([], {queryParams: {day, as_of: null}, queryParamsHandling: 'merge'});
  }

  protected previous(): void {
    this.showDay(shiftDay(this.shownDay(), -1));
  }

  protected next(): void {
    this.showDay(shiftDay(this.shownDay(), 1));
  }

  protected pick(event: Event, form: HTMLFormElement, popover: HTMLElement): void {
    event.preventDefault();
    const value = String(new FormData(form).get('day') ?? '');
    if (!isDay(value)) return;
    popover.hidePopover();
    this.showDay(value);
  }

  protected quick(day: string, popover: HTMLElement): void {
    popover.hidePopover();
    this.showDay(day);
  }

  // ------------------------------------------------------------------------------------------------ filters

  protected setParam(param: 'person' | 'team', value: string | null): void {
    void this.router.navigate([], {queryParams: {[param]: value || null}, queryParamsHandling: 'merge'});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {person: null, team: null}, queryParamsHandling: 'merge'});
  }

  // ------------------------------------------------------------------------------------------------ long groups and notes

  protected shownRows(card: StandupCard, group: StandupGroup): readonly WorkRow[] {
    return this.opened().has(`${card.key}/${group.key}`) ? group.rows : group.rows.slice(0, SHOWN);
  }

  protected shownNotes(card: StandupCard, group: StandupGroup): readonly NoteRow[] {
    return this.opened().has(`${card.key}/${group.key}`) ? group.notes : group.notes.slice(0, SHOWN);
  }

  protected readonly oldestDayLabel = dayWithYear;

  protected hidden(card: StandupCard, group: StandupGroup): number {
    const all = group.key === 'notes' ? group.notes.length : group.rows.length;
    return this.opened().has(`${card.key}/${group.key}`) ? 0 : Math.max(0, all - SHOWN);
  }

  protected moreText(group: StandupGroup, hidden: number): string {
    return moreLabel(group.word, hidden);
  }

  /** Opens the rest of a group in place, focus on its first new entry. */
  protected showMore(card: StandupCard, group: StandupGroup): void {
    this.opened.set(new Set(this.opened()).add(`${card.key}/${group.key}`));
    setTimeout(() => {
      const entries = this.host.nativeElement.querySelectorAll<HTMLElement>(`[data-group="${card.key}/${group.key}"]`);
      const first = entries[SHOWN];
      (first?.querySelector<HTMLElement>('a, [tabindex]') ?? first)?.focus();
    });
  }

  protected toggleNote(id: string): void {
    const unfolded = new Set(this.unfolded());
    if (unfolded.has(id)) unfolded.delete(id);
    else unfolded.add(id);
    this.unfolded.set(unfolded);
  }

  // ------------------------------------------------------------------------------------------------ Copy as Markdown

  /** Copies the server's Markdown of the same day, place and filters; a refused clipboard shows it in a dialog. */
  protected async copy(): Promise<void> {
    const label = this.label();
    let text: string;
    try {
      text = await firstValueFrom(this.http.get('/v1/reports/standup', {params: new HttpParams({fromObject: {...this.query(), format: 'markdown'}}), responseType: 'text'}));
    } catch {
      this.toasts.show('baton could not make the Markdown. Try again.');
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      this.toasts.show(`Copied the standup for ${label} as Markdown.`);
    } catch {
      this.markdown.set(text);
      const dialog = this.markdownDialog()?.nativeElement;
      if (!dialog) return;
      dialog.showModal();
      setTimeout(() => dialog.querySelector('textarea')?.select());
    }
  }

  protected closeMarkdown(): void {
    this.markdownDialog()?.nativeElement.close();
  }
}
