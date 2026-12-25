import {Component, DestroyRef, computed, effect, inject, output, signal, untracked, viewChild} from '@angular/core';
import {PALETTE_REQUESTS} from '../shell/palette-requests';
import {Router} from '@angular/router';
import {Subject, debounceTime, firstValueFrom} from 'rxjs';
// The shell loads the palette when it is idle (@defer), not with the first screen, so it may use the full library.
import {Palette, type IconName, type PaletteEntry, type SearchHit} from 'baton-ui';
import {BatonApi} from '../core/api';
import {Projects} from '../core/projects';
import {liveLink, projectLink} from '../core/routes';
import {ConsoleNav} from '../shell/nav';

/** A work item's id, whatever its type's prefix: T-…, DOC-…, RS-… (WorkItem.id). */
const ITEM_ID = /^[A-Z]{1,3}-[0-9a-z]+$/;

/** Where a search hit opens in the console, or null when v1 has no page for it. */
function hitLink(hit: SearchHit, projectKey: string | null): string | null {
  const [base, anchor] = hit.ref.split('#');
  switch (hit.kind) {
    case 'item':
      return `/items/${encodeURIComponent(base)}`;
    case 'plan':
      // A requirement is in the plan's text; the plan's own page shows Who does what when it holds work.
      return anchor ? `/plans/${encodeURIComponent(base)}/text#${anchor}` : `/plans/${encodeURIComponent(base)}`;
    case 'comment':
      // A comment's ref is its item's id, # and the comment's id (SearchHit.ref): the item opens at the comment.
      return anchor && ITEM_ID.test(base) ? `/items/${encodeURIComponent(base)}#${anchor}` : null;
    case 'note_section':
      return projectKey ? `/projects/${projectKey}${anchor ? '#' + anchor : ''}` : null;
    default:
      return null;
  }
}

const HIT_GROUP: Partial<Record<SearchHit['kind'], {readonly group: string; readonly word: string; readonly icon: IconName}>> = {
  item: {group: 'Work', word: 'work item', icon: 'list-checks'},
  plan: {group: 'Work', word: 'plan', icon: 'file-text'},
  comment: {group: 'Work', word: 'comment', icon: 'message-square'},
  note_section: {group: 'Documents and data', word: 'handoff note', icon: 'text-quote'},
  lesson: {group: 'Work', word: 'lesson', icon: 'lightbulb'},
};

/**
 * The console's command palette (DESIGN.md, Overlays): the places of the sidebar and the projects to go to, the
 * work, notes, plans and lessons the reader may see from GET /v1/search, and a few actions.
 */
@Component({
  selector: 'bt-command-palette',
  imports: [Palette],
  template: `<bt-palette [entries]="entries()" [slash]="false" (queryChange)="queries.next($event)" />`,
})
export class CommandPalette {
  /** The reader asked for the list of keyboard shortcuts. */
  readonly shortcutsRequested = output<void>();

  private readonly palette = viewChild.required(Palette);
  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly nav = inject(ConsoleNav);
  private readonly projects = inject(Projects);
  protected readonly queries = new Subject<string>();
  private readonly hits = signal<readonly SearchHit[]>([]);
  private generation = 0;

  protected readonly entries = computed<PaletteEntry[]>(() => {
    const go = (link: string | readonly string[], query?: Readonly<Record<string, string>> | null) => () =>
      void this.router.navigate(typeof link === 'string' ? [link] : [...link], {queryParams: query ?? undefined});
    const places: PaletteEntry[] = this.nav.all().map(({item, where}) => ({
      id: `go-${where ?? 'you'}-${item.label}`,
      group: 'Go to',
      label: where ? `${item.label}, ${where}` : item.label,
      icon: item.icon,
      run: go(item.link, item.queryParams),
    }));
    const projects: PaletteEntry[] = this.projects.all().map((project) => ({
      id: `project-${project.id}`,
      group: 'Go to',
      label: `${project.name} · project`,
      hint: project.key,
      icon: 'folder-kanban',
      run: go(projectLink(project.key)),
    }));
    const key = this.projects.current()?.key ?? null;
    const found: PaletteEntry[] = this.hits().flatMap((hit) => {
      const kind = HIT_GROUP[hit.kind];
      const href = hitLink(hit, key);
      if (!kind || !href) return [];
      return [{id: `hit-${hit.kind}-${hit.ref}`, group: kind.group, label: `${hit.title} · ${kind.word}`, hint: hit.ref.split('#')[0], icon: kind.icon, matched: true, run: () => void this.router.navigateByUrl(href)}];
    });
    const actions: PaletteEntry[] = [
      {id: 'act-connect', group: 'Actions', label: 'Connect an agent', icon: 'plug', keywords: 'connector chat cowork claude computer login', run: go('/my-agents')},
      {id: 'act-past', group: 'Actions', label: 'Show a past moment', icon: 'history', keywords: 'as of time history', run: go(liveLink(this.projects.placeKey()), {tc: 'open'})},
      {id: 'act-keys', group: 'Actions', label: 'Keyboard shortcuts', icon: 'keyboard', run: () => this.shortcutsRequested.emit()},
    ];
    return [...places, ...projects, ...found, ...actions];
  });

  constructor() {
    const requests = inject(PALETTE_REQUESTS);
    let seen = requests();
    effect(() => {
      const count = requests();
      if (count === seen) return;
      seen = count;
      untracked(() => this.open());
    });
    const subscription = this.queries.pipe(debounceTime(200)).subscribe((query) => void this.search(query));
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  open(): void {
    this.palette().open();
  }

  private async search(query: string): Promise<void> {
    const generation = ++this.generation;
    if (query.trim().length < 2) {
      this.hits.set([]);
      return;
    }
    try {
      const page = await firstValueFrom(this.api.get('/v1/search', {query: {q: query, limit: 20}}));
      if (generation === this.generation) this.hits.set(page.items);
    } catch {
      if (generation === this.generation) this.hits.set([]);
    }
  }
}
