import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  BusyButton,
  CopyDetails,
  AgentMark,
  Avatar,
  Banner,
  Clock,
  Empty,
  FailureLine,
  READER_TIME_ZONE,
  ReasonDialog,
  Toasts,
  absoluteTime,
  count,
  possessive,
  saidFor,
  problemSlug,
  type Lesson,
  type Member,
  type Project,
  type Trail,
  type Said,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {PageHead} from '../../ui/page-head';
import {SettingsTabs} from '../project/settings-tabs';
import {anchorSegments, calendarDay, confirmedToast, consequenceSegments, dateIn, importLine, isImported, lessonsAnswer, type LessonCounts, type Segment} from './lessons-model';

const PAGE = 50;
/** Agents is every waiting lesson but the imported ones, which the API cannot leave out: read at most this many pages. */
const MAX_PAGES_FOR_AGENTS = 10;
const RETRY_MS = 10_000;

export type LessonsView = 'all' | 'agents' | 'imported';

interface Author {
  readonly name: string;
  readonly placeholder: boolean;
  /** When the devkit import made this placeholder, which is when its lessons were imported. */
  readonly importedAt?: string;
}

interface Row {
  readonly lesson: Lesson;
  /** Who wrote it, as the byline's mark names them. */
  readonly author: Author;
  /** An agent wrote it (not an import): the byline's mark is the person's agent mark. */
  readonly agent: boolean;
  /** Its author is a placeholder from the devkit import, so it reaches no one yet. */
  readonly placeholder: boolean;
  readonly byLine: string;
  readonly anchors: Segment[];
  readonly reach: Segment[];
}

function authorFrom(member: Member): Author {
  const placeholder = member.kind === 'placeholder';
  return {name: member.display_name, placeholder, ...(placeholder && member.created_at ? {importedAt: member.created_at} : {})};
}

/**
 * Lessons to confirm (console.md, D47, ADR 0026): the lessons that reach only their authors until a contributor or
 * maintainer of the project confirms them, each with what confirming does, one at a time or as a filtered set.
 */
@Component({
  selector: 'bt-lessons-page',
  imports: [BusyButton, CopyDetails, AgentMark, Avatar, Banner, Empty, FailureLine, PageHead, ReasonDialog, RouterLink, SettingsTabs],
  templateUrl: './lessons.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/lessons.css',
})
export class LessonsPage {
  readonly org = input.required<string>();
  readonly project = input.required<string>();
  /** Query parameters: which lessons (`agents`, `imported`) and whose (a member or placeholder id). */
  readonly view = input<string | undefined>(undefined);
  readonly author = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly reader = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly router = inject(Router);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);
  private readonly injector = inject(Injector);
  private readonly setDialog = viewChild<ReasonDialog>('setDialog');

  protected readonly lessons = signal<readonly Lesson[] | null>(null);
  private readonly cursor = signal<string | null>(null);
  /** The server's count of the current filter. */
  protected readonly matching = signal<number | null>(null);
  protected readonly counts = signal<LessonCounts | null>(null);
  /** Who recorded the imported lessons (the import's placeholder, when one holds them all): See all filters on it. */
  private readonly importAuthor = signal<string | null>(null);
  private readonly authors = signal<ReadonlyMap<string, Author>>(new Map());
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly moreFailed = signal(false);
  protected readonly busy = signal<string | null>(null);
  protected readonly rowError = signal<{id: string; said: string | Said} | null>(null);
  protected readonly setNotice = signal<string | null>(null);
  protected readonly setError = signal<string | Said | null>(null);
  /** The count the open dialog confirms; the server refuses when the filter no longer matches it. */
  protected readonly setCount = signal(0);
  protected readonly teamSize = signal<number | null>(null);
  private setKey = newIdempotencyKey();
  private retryTimer: ReturnType<typeof setTimeout> | null = null;

  protected readonly key = computed(() => `${this.org()}/${this.project()}`);
  protected readonly record = computed<Project | undefined>(() => this.projects.byKey(this.key()));
  protected readonly trail = computed<Trail>(() => [this.projects.trailStep(this.key())]);
  /** The lessons its agents follow: the confirmed ones, after what waits (console.md, Agent lessons). */
  protected readonly followed = signal<readonly Lesson[] | null>(null);
  protected readonly followedMeta = computed(() => {
    const followed = this.followed() ?? [];
    return followed.length ? `${followed.length} ${followed.length === 1 ? 'lesson' : 'lessons'} confirmed for the team; agents get them when they work here` : 'None confirmed yet';
  });
  protected readonly projectName = computed(() => this.record()?.name ?? this.project());
  protected readonly current = computed<LessonsView>(() => {
    const view = this.view();
    return view === 'agents' || view === 'imported' ? view : 'all';
  });
  /** Contributors and maintainers confirm (R29.10); viewers and auditors read. */
  protected readonly readOnlyRole = computed(() => (this.reader.isAuditor() ? 'an auditor' : this.record()?.your_role === 'viewer' ? 'a viewer' : null));
  protected readonly canConfirm = computed(() => !!this.record() && !this.readOnlyRole());
  protected readonly filteredAuthor = computed(() => {
    const id = this.author();
    return id ? (this.authors().get(id) ?? null) : null;
  });
  protected readonly filtered = computed(() => this.current() !== 'all' || !!this.author());
  /** The author of the whole set, when one author holds it: the filter's, or the import's one placeholder. */
  private readonly setAuthor = computed<Author | null>(() => {
    const importedFor = this.counts()?.importedFor;
    const placeholder = importedFor ? [...this.authors().values()].find((one) => one.placeholder && one.name === importedFor) : undefined;
    return this.filteredAuthor() ?? (this.current() === 'imported' && importedFor ? (placeholder ?? {name: importedFor, placeholder: true}) : null);
  });

  protected readonly answer = computed(() => {
    if (this.failure() && !this.lessons()) return 'Lessons could not load.';
    const counts = this.counts();
    const total = this.matching();
    if (!counts || total === null) return 'Loading lessons…';
    if (this.filtered() && counts.total) {
      const what =
        this.current() === 'imported'
          ? count(total, 'imported lesson')
          : this.current() === 'agents'
            ? count(total, 'lesson written by an agent', 'lessons written by agents')
            : count(total, 'lesson');
      const by = this.setAuthor()?.name;
      return `${total ? what : what.replace(/^0 /, 'No ')}${by ? ` by ${by}` : ''} ${total === 1 ? 'matches' : 'match'} these filters.`;
    }
    return lessonsAnswer(counts, this.projectName());
  });

  /** The project list loaded and has no project with this key. */
  protected readonly missing = computed(() => this.projects.loaded() && !this.record());
  protected readonly loading = computed(() => !this.missing() && !this.lessons() && !this.failure());
  protected readonly headAnswer = computed(() => (this.missing() ? `No project you can see has the key ${this.key()}.` : this.answer()));
  protected readonly count = count;

  /**
   * The one line above the list while a placeholder holds the import's lessons back, with See all and, for admins,
   * Merge in People; none once the list shows just the import.
   */
  protected readonly importNote = computed(() => {
    const counts = this.counts();
    const text = counts ? importLine(counts) : null;
    if (!counts || !text || this.current() === 'imported') return null;
    return {text, see: counts.imported > 1 ? `See all ${counts.imported.toLocaleString('en-US')}` : 'See it', merge: this.reader.isAdmin()};
  });

  protected readonly rows = computed<Row[]>(() => {
    return (this.lessons() ?? []).map((lesson) => {
      const author = this.authorOf(lesson);
      return {
        lesson,
        author,
        agent: !isImported(lesson),
        placeholder: author.placeholder,
        byLine: this.byLine(lesson, author),
        anchors: anchorSegments(lesson.anchors),
        reach: consequenceSegments(lesson, this.projectName(), author.name, author.placeholder),
      };
    });
  });
  protected readonly left = computed(() => {
    const total = this.matching();
    return total !== null ? Math.max(0, total - this.rows().length) : 0;
  });
  /** The authors of waiting lessons this visit has read, so the Author filter can switch between them. */
  private readonly seenAuthors = signal<ReadonlySet<string>>(new Set());
  protected readonly authorOptions = computed(() => {
    const ids = new Set([...this.seenAuthors(), this.author()].filter((id): id is string => !!id));
    return [...ids]
      .map((id) => ({id, name: this.authors().get(id)?.name ?? id}))
      .sort((a, b) => a.name.localeCompare(b.name) || a.id.localeCompare(b.id));
  });

  /**
   * The set bar above a filtered list: "2,400 lessons imported on Dec 21, all by ana@old-mac, a placeholder from the
   * devkit import." Agents can only be confirmed as a set once every lesson of the filter is on the page, because the
   * API confirms them by id.
   */
  protected readonly setLine = computed(() => {
    const total = this.matching();
    if (!this.canConfirm() || !this.filtered() || !total || total < 2) return null;
    if (this.current() === 'agents' && this.left() > 0) return null;
    const by = this.setAuthor();
    const whose = by ? `, all by ${by.name}${by.placeholder ? ', a placeholder from the devkit import' : ''}` : '';
    if (this.current() === 'imported') {
      const day = by?.importedAt ? this.importDay(by.importedAt) : null;
      const on = day ? (day === 'today' ? ' today' : ` on ${day}`) : '';
      return {count: count(total, 'lesson'), rest: ` imported${on}${whose}.`};
    }
    return {count: count(total, 'lesson'), rest: `${this.current() === 'agents' ? ' written by agents' : ''} match these filters${whose}.`};
  });
  protected readonly setHeading = computed(() => {
    const by = this.setAuthor()?.name;
    return `Confirm ${count(this.setCount(), this.current() === 'imported' ? 'imported lesson' : 'lesson')}${by ? ` by ${by}` : ''}?`;
  });
  protected readonly setPlaceholder = computed(() => {
    const by = this.setAuthor();
    return by?.placeholder ? by.name : null;
  });

  constructor() {
    effect(() => {
      const project = this.record();
      this.view();
      this.author();
      if (!project) return;
      untracked(() => void this.load());
    });
    const live = inject(LiveStream)
      .on('lesson.recorded', 'lesson.confirmed', 'lesson.status_changed', 'lesson.superseded', 'lesson.merged')
      .subscribe((event) => {
        // The stream names its subject as "lesson:L-…".
        const subject = event.event.subject?.replace(/^lesson:/, '');
        if (event.type !== 'lesson.recorded' && subject && this.lessons()) {
          this.lessons.set(this.lessons()!.filter((lesson) => lesson.uuid !== subject && lesson.id !== subject));
        }
        void this.load(true);
      });
    inject(DestroyRef).onDestroy(() => {
      live.unsubscribe();
      if (this.retryTimer) clearTimeout(this.retryTimer);
    });
  }

  private filter(project: Project): {project: string; shared: false; recorded_trust?: 'imported'; recorded_by?: string} {
    return {
      project: project.id,
      shared: false,
      ...(this.current() === 'imported' ? {recorded_trust: 'imported' as const} : {}),
      ...(this.author() ? {recorded_by: this.author()} : {}),
    };
  }

  /** The counts, the filter's count and its first page; `quiet` keeps what is shown when more pages were read. */
  protected async load(quiet = false): Promise<void> {
    const project = this.record();
    if (!project) return;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (!quiet) {
      this.lessons.set(null);
      this.matching.set(null);
      this.failure.set(null);
      this.moreFailed.set(false);
    }
    try {
      const authorId = this.author();
      const [all, imported, authorImported] = await Promise.all([
        firstValueFrom(this.api.get('/v1/lessons', {query: {project: project.id, shared: false, limit: 1}})),
        firstValueFrom(this.api.get('/v1/lessons', {query: {project: project.id, shared: false, recorded_trust: 'imported', limit: 1}})),
        authorId && this.current() === 'agents'
          ? firstValueFrom(this.api.get('/v1/lessons', {query: {project: project.id, shared: false, recorded_trust: 'imported', recorded_by: authorId, limit: 1}}))
          : Promise.resolve(null),
      ]);
      void firstValueFrom(this.api.get('/v1/lessons', {query: {project: project.id, shared: true, limit: 50}}))
        .then((answer) => this.followed.set(answer.items))
        .catch(() => this.followed.set(null));
      const keepPages = quiet && (this.lessons()?.length ?? 0) > PAGE;
      const page = keepPages ? null : await this.page(project, null);
      await this.learnAuthors([...imported.items, ...(page?.items ?? []), ...(authorId ? [{recorded_by: authorId} as Lesson] : [])]);
      const importAuthor = imported.items[0]?.recorded_by ?? null;
      this.importAuthor.set(importAuthor);
      this.noteAuthors([...imported.items, ...(page?.items ?? [])]);
      const placeholder = importAuthor ? this.authors().get(importAuthor) : null;
      const counts: LessonCounts = {
        total: all.total ?? all.items.length,
        imported: imported.total ?? imported.items.length,
        importedFor: placeholder?.placeholder ? placeholder.name : null,
      };
      this.counts.set(counts);
      if (page) {
        this.lessons.set(page.items);
        this.cursor.set(page.cursor);
      }
      if (this.current() !== 'agents') this.matching.set(page?.total ?? this.matching());
      else if (!authorId) this.matching.set(Math.max(0, counts.total - counts.imported));
      else this.matching.set(Math.max(0, (page?.total ?? 0) - (authorImported?.total ?? 0)));
      this.failure.set(null);
      if (this.teamSize() === null) void this.loadTeamSize(project);
    } catch (error) {
      if (quiet && this.lessons()) return;
      this.failure.set(toApiError(error));
      this.retryTimer = setTimeout(() => void this.load(), RETRY_MS);
    }
  }

  /** One page of the current filter; Agents skips imported lessons, which the server cannot leave out by itself. */
  private async page(project: Project, cursor: string | null): Promise<{items: Lesson[]; cursor: string | null; total: number | null}> {
    const items: Lesson[] = [];
    let next = cursor;
    let total: number | null = null;
    let pages = 0;
    do {
      const answer = await firstValueFrom(this.api.get('/v1/lessons', {query: {...this.filter(project), limit: PAGE, ...(next ? {cursor: next} : {})}}));
      total ??= answer.total ?? null;
      items.push(...(this.current() === 'agents' ? answer.items.filter((lesson) => !isImported(lesson)) : answer.items));
      next = answer.next_cursor;
      pages++;
    } while (this.current() === 'agents' && items.length < PAGE && next && pages < MAX_PAGES_FOR_AGENTS);
    return {items, cursor: next, total};
  }

  protected async more(): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.busy.set('more');
    this.moreFailed.set(false);
    try {
      const page = await this.page(project, this.cursor());
      await this.learnAuthors(page.items);
      this.noteAuthors(page.items);
      const shown = new Set((this.lessons() ?? []).map((lesson) => lesson.id));
      this.lessons.set([...(this.lessons() ?? []), ...page.items.filter((lesson) => !shown.has(lesson.id))]);
      this.cursor.set(page.cursor);
    } catch {
      this.moreFailed.set(true);
    } finally {
      this.busy.set(null);
    }
  }

  private noteAuthors(lessons: readonly Lesson[]): void {
    const ids = lessons.map((lesson) => lesson.recorded_by).filter((id): id is string => !!id);
    if (ids.some((id) => !this.seenAuthors().has(id))) this.seenAuthors.set(new Set([...this.seenAuthors(), ...ids]));
  }

  /** Names of the members and import placeholders who recorded the lessons. */
  private async learnAuthors(lessons: readonly Pick<Lesson, 'recorded_by' | 'author_label'>[]): Promise<void> {
    const known = new Map(this.authors());
    if (!known.size) {
      try {
        const members = await firstValueFrom(this.api.get('/v1/members', {query: {limit: 200}}));
        for (const member of members.items) known.set(member.id, authorFrom(member));
      } catch {
        // Each lesson's own author label names it below.
      }
    }
    const missing = [...new Set(lessons.map((lesson) => lesson.recorded_by).filter((id): id is string => !!id && !known.has(id)))];
    await Promise.all(
      missing.map(async (id) => {
        try {
          const member = await firstValueFrom(this.api.get('/v1/members/{memberId}', {path: {memberId: id}}));
          known.set(id, authorFrom(member));
        } catch {
          const label = lessons.find((lesson) => lesson.recorded_by === id)?.author_label;
          if (label) known.set(id, {name: label, placeholder: false});
        }
      }),
    );
    this.authors.set(known);
  }

  private async loadTeamSize(project: Project): Promise<void> {
    try {
      const team = await firstValueFrom(this.api.get('/v1/teams/{teamId}', {path: {teamId: project.team.id}}));
      this.teamSize.set(team.members?.length ?? null);
    } catch {
      this.teamSize.set(null);
    }
  }

  private authorOf(lesson: Lesson): Author {
    const known = lesson.recorded_by ? this.authors().get(lesson.recorded_by) : null;
    return known ?? {name: lesson.author_label ?? 'Someone outside baton', placeholder: false};
  }

  /** "today", "Dec 21": the reader's day of a moment. */
  private importDay(at: string): string {
    const now = this.clock.now();
    return calendarDay(dateIn(new Date(at), this.zone), now, this.zone);
  }

  /**
   * "Ben Okafor’s agent wrote · Dec 20", or "ana@old-mac wrote, imported today". A lesson carries the day it was
   * first seen; an imported one shows the day of its import when its placeholder says it.
   */
  private byLine(lesson: Lesson, author: Author): string {
    if (isImported(lesson)) {
      const label = lesson.author_label ?? author.name;
      return author.importedAt ? `${label} wrote, imported ${this.importDay(author.importedAt)}` : `${label} wrote, imported from devkit`;
    }
    return `${possessive(author.name)} agent wrote · ${calendarDay(lesson.first_seen, this.clock.now(), this.zone)}`;
  }

  protected setView(view: LessonsView): void {
    void this.router.navigate([], {queryParams: {view: view === 'all' ? null : view}, queryParamsHandling: 'merge'});
  }

  protected chooseAuthor(id: string): void {
    void this.router.navigate([], {queryParams: {author: id || null}, queryParamsHandling: 'merge'});
  }

  protected clearFilters(): void {
    void this.router.navigate([], {queryParams: {view: null, author: null}, queryParamsHandling: 'merge'});
  }

  protected seeImport(): void {
    void this.router.navigate([], {queryParams: {view: 'imported', author: this.importAuthor()}, queryParamsHandling: 'merge'});
  }

  protected async confirmOne(lesson: Lesson): Promise<void> {
    // The button stays focusable while busy (aria-disabled), so a second press while it works sends nothing.
    if (this.busy() === lesson.id) return;
    this.busy.set(lesson.id);
    this.rowError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/lessons/{lessonId}:confirm', {path: {lessonId: lesson.id}, body: {base_version: lesson.version}, idempotencyKey: newIdempotencyKey()}),
      );
      this.toasts.show(confirmedToast(lesson, this.projectName()));
      this.leave(lesson);
    } catch (error) {
      const failure = toApiError(error);
      const already = failure.status === 412 || failure.status === 409 ? await this.confirmedMeanwhile(lesson) : null;
      if (already) {
        this.toasts.show(already);
        this.leave(lesson);
      } else {
        this.rowError.set({
          id: lesson.id,
          said: saidFor(failure, 'baton did not answer, so the lesson still waits. Try again in a moment.', {project: this.projectName()}),
        });
      }
    } finally {
      this.busy.set(null);
    }
  }

  /** "Ben Okafor confirmed this at 10:40." when someone confirmed the lesson first. */
  private async confirmedMeanwhile(lesson: Lesson): Promise<string | null> {
    try {
      const now = await firstValueFrom(this.api.get('/v1/lessons/{lessonId}', {path: {lessonId: lesson.id}}));
      if (!now.confirmed_by) return null;
      await this.learnAuthors([{recorded_by: now.confirmed_by}]);
      const who = this.authors().get(now.confirmed_by)?.name ?? 'Someone';
      const at = now.confirmed_at ? ` at ${absoluteTime(new Date(now.confirmed_at), this.clock.now(), this.zone)}` : '';
      return `${who} confirmed this${at}.`;
    } catch {
      return null;
    }
  }

  /**
   * A confirmed lesson's row leaves the list. When focus was in it, focus moves to the next row's Confirm, to the row
   * before it when it was the last, or to the page's heading when none is left (console.md, a row that disappears
   * while focused moves focus to the next row), so a keyboard user keeps their place.
   */
  private leave(lesson: Lesson): void {
    const rows = () => [...this.host.nativeElement.querySelectorAll<HTMLElement>('article[data-lesson]')];
    const active = this.host.nativeElement.ownerDocument.activeElement;
    const focused = active instanceof HTMLElement ? active.closest<HTMLElement>('article[data-lesson]') : null;
    const index = focused?.dataset['lesson'] === lesson.id ? rows().indexOf(focused) : -1;
    this.drop(lesson);
    if (index < 0) return;
    afterNextRender(
      () => {
        const confirms = rows().map((row) => row.querySelector<HTMLElement>('.actions button'));
        (confirms[Math.min(index, confirms.length - 1)] ?? this.host.nativeElement.querySelector<HTMLElement>('h1'))?.focus();
      },
      {injector: this.injector},
    );
  }

  private drop(lesson: Lesson): void {
    this.lessons.set((this.lessons() ?? []).filter((one) => one.id !== lesson.id));
    const counts = this.counts();
    if (counts) {
      this.counts.set({...counts, total: Math.max(0, counts.total - 1), imported: isImported(lesson) ? Math.max(0, counts.imported - 1) : counts.imported});
    }
    const matching = this.matching();
    if (matching !== null) this.matching.set(Math.max(0, matching - 1));
  }

  protected openSet(): void {
    this.setCount.set(this.matching() ?? 0);
    this.setNotice.set(null);
    this.setError.set(null);
    this.setKey = newIdempotencyKey();
    this.setDialog()?.open();
  }

  protected async confirmSet(): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.busy.set('set');
    this.setError.set(null);
    const expected = this.setCount();
    try {
      const answer = await firstValueFrom(
        this.api.post('/v1/lessons:confirm', {
          body: {
            project: project.id,
            ...(this.current() === 'imported' ? {recorded_trust: 'imported' as const} : {}),
            ...(this.author() ? {recorded_by: this.author()} : {}),
            ...(this.current() === 'agents' ? {lessons: (this.lessons() ?? []).map((lesson) => lesson.id)} : {}),
            expected_count: expected,
          },
          idempotencyKey: this.setKey,
        }),
      );
      this.setDialog()?.close();
      this.toasts.show(`Confirmed ${count(answer.confirmed, 'lesson')}. The agents in ${this.projectName()} get them from their next call.`);
      await this.load();
    } catch (error) {
      const failure = toApiError(error);
      const now = failure.problem && problemSlug(failure.problem) === 'selection-changed' ? failure.problem.current_count : undefined;
      if (typeof now === 'number') {
        const difference = now - expected;
        const moved = difference > 0 ? `${difference.toLocaleString('en-US')} more arrived` : `${(-difference).toLocaleString('en-US')} fewer now`;
        this.setNotice.set(`${count(now, 'lesson')} ${now === 1 ? 'matches' : 'match'} now (${moved}). Confirm all ${now.toLocaleString('en-US')}?`);
        this.setCount.set(now);
        this.matching.set(now);
        this.setKey = newIdempotencyKey();
      } else {
        this.setError.set(saidFor(failure, 'baton did not answer, so nothing was confirmed. Try again in a moment.', {project: this.projectName()}));
      }
    } finally {
      this.busy.set(null);
    }
  }
}
