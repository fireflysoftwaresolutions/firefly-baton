import {DestroyRef, Injectable, Injector, computed, effect, inject, signal} from '@angular/core';
import {Title} from '@angular/platform-browser';
import {TitleStrategy, type RouterStateSnapshot} from '@angular/router';
import {Projects, placeOf} from './projects';
import {ConsoleSession} from './session';

const SUFFIX = ' · baton';

/**
 * Names every browser tab "<screen> · <project or place> · baton" (WCAG 2.4.2; console.md, The modules): Live · EU
 * fee launch · baton, People · Acme · baton, History · All projects · baton. The reader's own pages and the gates
 * name no place (My agents · baton). An object page names its record once it loads (3 Fees by country · EU fee
 * launch · baton); until then the route's own title stands.
 */
@Injectable({providedIn: 'root'})
export class ConsoleTitles extends TitleStrategy {
  private readonly title = inject(Title);
  /**
   * The Router builds its title strategy while it is being constructed, and the projects and the session need the
   * Router: they are read at the first title, once the Router exists, never at construction (NG0200).
   */
  private readonly injector = inject(Injector);
  private readonly sources = signal<{readonly projects: Projects; readonly session: ConsoleSession} | null>(null);
  private readonly screen = signal<string | null>(null);
  private readonly inPlace = signal(false);
  /** The record an object page shows, set by pageTitle(). */
  readonly record = signal<string | null>(null);

  private readonly composed = computed(() => {
    const screen = this.record() ?? this.screen();
    if (!screen) return null;
    const sources = this.sources();
    if (!this.inPlace() || !sources) return screen + SUFFIX;
    const {projects, session} = sources;
    const place = projects.place();
    const name =
      place.kind === 'project' ? projects.knownName(place.key) : place.kind === 'all' ? 'All projects' : (session.me()?.organization.name ?? 'Organization');
    // A project whose name is still loading is left out of the title rather than named by its address word.
    return name ? `${screen} · ${name}${SUFFIX}` : screen + SUFFIX;
  });

  constructor() {
    super();
    effect(() => {
      const title = this.composed();
      if (title) this.title.setTitle(title);
    });
  }

  override updateTitle(snapshot: RouterStateSnapshot): void {
    if (!this.sources()) this.sources.set({projects: this.injector.get(Projects), session: this.injector.get(ConsoleSession)});
    const built = this.buildTitle(snapshot) ?? 'baton';
    const url = snapshot.url;
    this.record.set(null);
    this.screen.set(built.endsWith(SUFFIX) ? built.slice(0, -SUFFIX.length) : built);
    // A place's pages, and the object pages of a project, name the place; the reader's own pages and gates do not.
    this.inPlace.set(!!placeOf(url) || /^\/(items|plans)\//.test(url));
  }
}

/**
 * Names the browser tab after the record a page shows ("Refunds API · Payments · baton") once it has loaded; until
 * then the route's own title stands. Call it from a component's constructor.
 */
export function pageTitle(name: () => string | null | undefined): void {
  const titles = inject(TitleStrategy);
  const set = (value: string | null) => {
    if (titles instanceof ConsoleTitles) titles.record.set(value);
  };
  effect(() => set(name() ?? null));
  inject(DestroyRef).onDestroy(() => set(null));
}
