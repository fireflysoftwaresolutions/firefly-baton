import {Component, DestroyRef, ElementRef, computed, inject, input, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Icon, count, type SearchHit} from 'baton-ui/core';
import {BatonApi} from '../core/api';
import {Projects} from '../core/projects';

const GROUPS: {kind: SearchHit['kind']; heading: string}[] = [
  {kind: 'item', heading: 'Work'},
  {kind: 'comment', heading: 'Comments'},
  {kind: 'note_section', heading: 'Handoff notes'},
  {kind: 'plan', heading: 'Plans'},
  {kind: 'lesson', heading: 'Lessons'},
  {kind: 'initiative', heading: 'Initiatives'},
];

/** Where a search hit opens in the console, or null when v1 has no page for it. */
export function hitLink(hit: SearchHit, projectKey: string | null): string | null {
  const [base, anchor] = hit.ref.split('#');
  switch (hit.kind) {
    case 'item':
      return `/items/${encodeURIComponent(base)}`;
    case 'plan':
      return `/plans/${encodeURIComponent(base)}${anchor ? '#' + anchor : ''}`;
    case 'comment':
      return anchor && /^T-/.test(base) ? `/items/${encodeURIComponent(base)}#${anchor}` : null;
    case 'note_section':
      return projectKey ? `/projects/${projectKey}${anchor ? '#' + anchor : ''}` : null;
    default:
      return null;
  }
}

/**
 * Header search (R25.7): items, comments, notes, plans and lessons the reader may see, grouped by kind, each with
 * its project. Opens with `/`. Results update as the reader types; Down moves into them, Esc closes them.
 */
@Component({
  selector: 'bt-search-box',
  imports: [Icon],
  templateUrl: './search-box.html',
  styleUrls: ['./popover.css', './search-box.css'],
})
export class SearchBox {
  private static next = 0;
  /** Inside the phone's search dialog the results show in place, not as a popover. */
  readonly inline = input(false);
  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly router = inject(Router);
  protected readonly id = `bt-search-${SearchBox.next++}`;
  protected readonly query = signal('');
  protected readonly hits = signal<readonly SearchHit[] | null>(null);
  protected readonly searching = signal(false);
  protected readonly failed = signal(false);
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');
  private readonly results = viewChild<ElementRef<HTMLElement>>('results');
  private timer: ReturnType<typeof setTimeout> | null = null;
  private generation = 0;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      if (this.timer) clearTimeout(this.timer);
    });
  }

  protected readonly groups = computed(() => {
    const hits = this.hits() ?? [];
    return GROUPS.map((group) => ({...group, hits: hits.filter((hit) => hit.kind === group.kind)})).filter((group) => group.hits.length);
  });
  protected readonly status = computed(() => {
    const query = this.query().trim();
    if (!query) return '';
    if (this.searching()) return `Searching for “${query}”…`;
    if (this.failed()) return 'baton could not search right now. Try again in a moment.';
    const hits = this.hits();
    if (!hits) return '';
    if (!hits.length) return `Nothing in items, comments, notes, plans or lessons you can see matches “${query}”.`;
    return `${count(hits.length, 'result')} for “${query}”.`;
  });
  protected readonly open = computed(() => this.query().trim().length > 0);

  focus(): void {
    this.field().nativeElement.focus();
    this.field().nativeElement.select();
  }

  protected projectKey(hit: SearchHit): string | null {
    return hit.project ? this.projects.byId(hit.project)?.key ?? null : null;
  }

  protected link(hit: SearchHit): string | null {
    return hitLink(hit, this.projectKey(hit));
  }

  protected onInput(value: string): void {
    this.query.set(value);
    if (this.timer) clearTimeout(this.timer);
    const query = value.trim();
    if (!query) {
      this.hits.set(null);
      this.searching.set(false);
      this.syncPopover();
      return;
    }
    this.searching.set(true);
    this.syncPopover();
    this.timer = setTimeout(() => void this.search(query), 250);
  }

  protected onKeydown(event: KeyboardEvent): void {
    if (event.key === 'Escape' && this.query()) {
      event.preventDefault();
      event.stopPropagation();
      this.onInput('');
      this.field().nativeElement.value = '';
    } else if (event.key === 'ArrowDown') {
      const first = this.results()?.nativeElement.querySelector<HTMLElement>('a');
      if (first) {
        event.preventDefault();
        first.focus();
      }
    }
  }

  protected onResultsKeydown(event: KeyboardEvent): void {
    const links = [...(this.results()?.nativeElement.querySelectorAll<HTMLElement>('a') ?? [])];
    const index = links.indexOf(document.activeElement as HTMLElement);
    if (event.key === 'ArrowDown' && index >= 0 && links[index + 1]) {
      event.preventDefault();
      links[index + 1].focus();
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (index > 0) links[index - 1].focus();
      else this.field().nativeElement.focus();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      this.field().nativeElement.focus();
    }
  }

  protected async go(event: MouseEvent, href: string): Promise<void> {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    event.preventDefault();
    this.onInput('');
    this.field().nativeElement.value = '';
    await this.router.navigateByUrl(href);
  }

  private async search(query: string): Promise<void> {
    const generation = ++this.generation;
    try {
      const page = await firstValueFrom(this.api.get('/v1/search', {query: {q: query, limit: 30}}));
      if (generation !== this.generation) return;
      this.hits.set(page.items);
      this.failed.set(false);
    } catch {
      if (generation !== this.generation) return;
      this.hits.set(null);
      this.failed.set(true);
    } finally {
      if (generation === this.generation) this.searching.set(false);
    }
  }

  private syncPopover(): void {
    if (this.inline()) return;
    const panel = this.results()?.nativeElement;
    if (!panel) return;
    const shouldOpen = this.query().trim().length > 0;
    if (shouldOpen && !panel.matches(':popover-open')) panel.showPopover({source: this.field().nativeElement} as ShowPopoverOptions);
    if (!shouldOpen && panel.matches(':popover-open')) panel.hidePopover();
  }
}

interface ShowPopoverOptions {
  source?: HTMLElement;
}
