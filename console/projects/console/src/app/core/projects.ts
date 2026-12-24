import {DestroyRef, Injectable, computed, effect, inject, signal, untracked} from '@angular/core';
import {NavigationEnd, ResolveEnd, Router} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import type {Project, TrailStep} from 'baton-ui/core';
import {ApiError, BatonApi, toApiError} from './api';
import {PLACE_NAMES, Preferences} from './preferences';
import {projectLink, projectPathOf} from './routes';
import {ConsoleSession} from './session';

const PAGE = 200;
const NAMES = PLACE_NAMES;

/** The names and teams of the projects this browser saw last, so the place block has its name at first paint. */
type KnownNames = Readonly<Record<string, {readonly name: string; readonly team: string}>>;

function readNames(): KnownNames {
  try {
    const value = JSON.parse(localStorage.getItem(NAMES) ?? '{}') as unknown;
    return value && typeof value === 'object' ? (value as KnownNames) : {};
  } catch {
    return {};
  }
}

function writeNames(projects: readonly Project[]): KnownNames {
  const names: Record<string, {name: string; team: string}> = {};
  for (const project of projects.slice(0, 50)) names[project.key] = {name: project.name, team: project.team.name};
  try {
    localStorage.setItem(NAMES, JSON.stringify(names));
  } catch {
    // The names then come with the list, a moment after the first paint.
  }
  return names;
}

/** Projects by the reader's role in them (maintainer, contributor, viewer), then active ones, then by name. */
export function projectOrder(a: Project, b: Project): number {
  const own = (project: Project) => ({maintainer: 0, contributor: 1, viewer: 2})[project.your_role];
  const active = (project: Project) => (project.status === 'active' ? 0 : project.status === 'archived' ? 2 : 1);
  return own(a) - own(b) || active(a) - active(b) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key);
}

/**
 * Where the reader works (console.md, Navigation): one project, All projects (Live and History across the
 * organization), or the organization's own pages. The sidebar's place block shows it, and it is the only scope.
 */
export type Place = {readonly kind: 'project'; readonly key: string} | {readonly kind: 'all'} | {readonly kind: 'org'};

/** What a module may show for its address (Projects.scopeOf). */
export type ProjectScope =
  | {readonly kind: 'all'}
  | {readonly kind: 'project'; readonly project: Project}
  | {readonly kind: 'waiting'}
  | {readonly kind: 'failed'}
  | {readonly kind: 'missing'};

/** The place an address names, or null for the reader's own pages and the object pages, which keep the last one. */
export function placeOf(url: string): Place | null {
  const path = url.split(/[?#]/)[0];
  const project = projectPathOf(path);
  if (project) return {kind: 'project', key: project.key};
  if (/^\/org(\/|$)/.test(path)) return {kind: 'org'};
  if (/^\/(live|history)(\/|$)/.test(path)) return {kind: 'all'};
  return null;
}

function stored(value: string | null): Place | null {
  if (value === 'all' || value === 'org') return {kind: value};
  return value && value.includes('/') ? {kind: 'project', key: value} : null;
}

const word = (place: Place) => (place.kind === 'project' ? place.key : place.kind);

/** A project's team as the place block names it: "Payments team", never "Payments team team". */
export function teamLine(team: string): string {
  return /team$/i.test(team) ? team : `${team} team`;
}

/**
 * The tile of a project in the place block: an acronym as it is written ("EU fee launch" → EU), else the first
 * letters of its first two words ("Fee pricing study" → FP), else its first two letters ("Payments" → PA).
 */
export function projectTile(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  const first = words[0] ?? '';
  if (/^[A-Z0-9]{2,3}$/.test(first)) return first.slice(0, 2);
  if (words.length > 1) return (first[0] + words[1][0]).toUpperCase();
  return first.slice(0, 2).toUpperCase();
}

/**
 * The projects the reader can see, and the place the console shows. The place follows the address
 * (`/projects/acme/payments/…`, `/org/…`, `/live` and `/history` for All projects); the reader's own pages and the
 * object pages keep the last place, which this browser remembers. On a first visit a lead or member starts in their
 * first active project; an auditor, and an admin with no project of their own, in All projects.
 */
@Injectable({providedIn: 'root'})
export class Projects {
  private readonly api = inject(BatonApi);
  private readonly preferences = inject(Preferences);
  private readonly session = inject(ConsoleSession);
  private readonly list = signal<readonly Project[] | null>(null);
  private readonly failure = signal<ApiError | null>(null);
  /** The place the address names. */
  private readonly routed = signal<Place | null>(null);
  /** The project an object page shows (a work item, a plan), until the next navigation. */
  private readonly followed = signal<string | null>(null);
  private readonly names = signal<KnownNames>(readNames());
  private loading: Promise<void> | null = null;

  readonly all = computed(() => [...(this.list() ?? [])].sort(projectOrder));
  readonly loaded = computed(() => this.list() !== null);
  readonly error = this.failure.asReadonly();

  /** The project a first visit starts in. */
  private readonly firstProject = computed<Project | null>(() => {
    const projects = this.all();
    return (
      projects.find((project) => project.your_role !== 'viewer' && project.status === 'active') ??
      projects.find((project) => project.status === 'active') ??
      projects[0] ??
      null
    );
  });

  /** Where the reader works now. */
  readonly place = computed<Place>(() => {
    const routed = this.routed();
    if (routed) return routed;
    const followed = this.followed();
    if (followed) return {kind: 'project', key: followed};
    const last = stored(this.preferences.lastPlace());
    if (last) return last;
    const lastProject = this.preferences.lastProject();
    if (lastProject) return {kind: 'project', key: lastProject};
    // A lead or member starts in their team's first active project; an auditor, and an admin with no project of
    // their own, in All projects (console.md, What each role sees first).
    if (this.session.isAuditor()) return {kind: 'all'};
    const own = this.all().find((project) => project.your_role !== 'viewer' && project.status === 'active');
    if (own) return {kind: 'project', key: own.key};
    if (this.session.isAdmin()) return {kind: 'all'};
    const first = this.firstProject();
    return first ? {kind: 'project', key: first.key} : {kind: 'all'};
  });

  /**
   * Whether the place is known: the address names it, an object page follows a project, this browser remembers one,
   * or the projects have loaded. Until then the place block draws a skeleton rather than guess All projects.
   */
  readonly placeKnown = computed(
    () => !!(this.routed() || this.followed() || stored(this.preferences.lastPlace()) || this.preferences.lastProject() || this.loaded()),
  );

  /** The key of the place's project, or null in All projects and the organization. */
  readonly placeKey = computed(() => {
    const place = this.place();
    return place.kind === 'project' ? place.key : null;
  });

  /** The project of the place, once the list has loaded. */
  readonly current = computed<Project | null>(() => {
    const key = this.placeKey();
    return key ? (this.byKey(key) ?? null) : null;
  });

  /** The last project the reader was in: the organization's foot leads back to it, and Work from All projects opens it. */
  readonly lastProject = computed<Project | null>(() => {
    const key = this.placeKey() ?? this.preferences.lastProject();
    return (key ? this.byKey(key) : undefined) ?? this.firstProject();
  });

  /** The last project's key, known before the list loads. */
  readonly lastProjectKey = computed(() => this.placeKey() ?? this.preferences.lastProject() ?? this.firstProject()?.key ?? null);

  constructor() {
    // A place another reader of this browser left (or the same person in another organization) is not this one's.
    effect(() => {
      const me = this.session.me();
      if (!me) return;
      untracked(() => {
        if (this.preferences.claimPlace(`${me.organization.id}/${me.member.id}`)) {
          this.names.set({});
          this.remember(this.routed());
        }
      });
    });
    const router = inject(Router);
    this.routed.set(placeOf(router.url));
    this.remember(this.routed());
    // Before the page renders, so the place block and the page agree from the first paint.
    const subscription = router.events.subscribe((event) => {
      if (event instanceof ResolveEnd || event instanceof NavigationEnd) {
        const place = placeOf(event.urlAfterRedirects);
        untracked(() => {
          if (event instanceof ResolveEnd) this.followed.set(null);
          this.routed.set(place);
          this.remember(place);
        });
      }
    });
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  /** The browser remembers the last place, and the last project apart from it, as soon as the reader is there. */
  private remember(place: Place | null): void {
    if (!place) return;
    this.preferences.lastPlace.set(word(place));
    if (place.kind === 'project') this.preferences.lastProject.set(place.key);
  }

  load(force = false): Promise<void> {
    if (this.loading && !force) return this.loading;
    this.loading = (async () => {
      try {
        const projects: Project[] = [];
        let cursor: string | undefined;
        do {
          const page = await firstValueFrom(this.api.get('/v1/projects', {query: {limit: PAGE, cursor}}));
          projects.push(...page.items);
          cursor = page.next_cursor ?? undefined;
        } while (cursor);
        // A remembered project the reader can no longer see (renamed, removed, team-only now) is forgotten.
        const known = new Set(projects.map((project) => project.key));
        const lastProject = this.preferences.lastProject();
        if (lastProject && !known.has(lastProject)) this.preferences.lastProject.set(null);
        const lastPlace = stored(this.preferences.lastPlace());
        if (lastPlace?.kind === 'project' && !known.has(lastPlace.key)) this.preferences.lastPlace.set(null);
        const guessed = !this.routed() && !this.followed() && !stored(this.preferences.lastPlace()) && !this.preferences.lastProject();
        this.list.set(projects);
        this.names.set(writeNames(projects));
        this.failure.set(null);
        // The first place the rules chose is remembered, so the next visit paints it at once.
        if (guessed) this.remember(untracked(() => this.place()));
      } catch (error) {
        this.failure.set(toApiError(error));
        this.loading = null;
      }
    })();
    return this.loading;
  }

  /** An object page (a work item, a plan) shows a project's record: the place follows it until the next navigation. */
  follow(key: string | null): void {
    if (this.routed()?.kind === 'project') return;
    this.followed.set(key);
    this.remember(key ? {kind: 'project', key} : null);
  }

  /**
   * A project's name: the list's, else the one this browser saw last. Null until either is known: the address word
   * (eu-fee-launch) is never shown as if it were the name.
   */
  knownName(key: string): string | null {
    return this.byKey(key)?.name ?? this.names()[key]?.name ?? null;
  }

  /**
   * The trail's step for a project: its name, linking to its Overview; while the list loads and the name is unknown, a
   * bar in the skeleton tone; once the list has loaded (or failed) without it, the address it was given, unlinked.
   */
  trailStep(key: string): TrailStep {
    const name = this.knownName(key);
    if (name) return {label: name, link: projectLink(key)};
    return this.loaded() || this.failure() ? {label: key} : {label: '', pending: true};
  }

  /** The team that owns a project, as this browser saw it last. */
  knownTeam(key: string): string | null {
    return this.byKey(key)?.team.name ?? this.names()[key]?.team ?? null;
  }

  byKey(key: string): Project | undefined {
    return this.all().find((project) => project.key === key);
  }

  /**
   * Whether a module may read for a project address: All projects without a key; otherwise its project once the
   * list has it, waiting while the list loads, failed when it did not load, missing when it loaded without the key.
   * A module reads nothing unless this is `all` or `project`, so an unknown key never shows the organization's data.
   */
  scopeOf(key: string | null): ProjectScope {
    if (!key) return {kind: 'all'};
    const project = this.byKey(key);
    if (project) return {kind: 'project', project};
    if (!this.loaded()) return this.failure() ? {kind: 'failed'} : {kind: 'waiting'};
    return {kind: 'missing'};
  }

  byId(id: string): Project | undefined {
    return this.all().find((project) => project.id === id);
  }
}
