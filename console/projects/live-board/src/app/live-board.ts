import {ChangeDetectionStrategy, Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, inject} from '@angular/core';
import {Banner, Icon, LiveRegion} from 'baton-ui';
import {freshness} from './board-model';
import {BoardStore} from './board-store';
import {NeedsYou, type Answered} from './needs-you';
import {WhoWorksHere} from './who-works-here';

type View = 'no-host' | 'refused' | 'failed' | 'no-project' | 'loading' | 'board';

/**
 * The baton board inside a chat (`ui://baton/board`, docs/design/mcp-app.md): the header line, one context line,
 * Needs you and Who works here. No chrome of its own: the host draws the frame. It fits its content's height and
 * tells the host its size.
 */
@Component({
  selector: 'bt-live-board',
  imports: [Banner, Icon, LiveRegion, NeedsYou, WhoWorksHere],
  templateUrl: './live-board.html',
  styleUrl: './live-board.css',
  changeDetection: ChangeDetectionStrategy.OnPush,
  providers: [BoardStore],
})
export class LiveBoardApp {
  protected readonly store = inject(BoardStore);
  private readonly injector = inject(Injector);
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly view = computed<View>(() => {
    const phase = this.store.phase();
    if (phase === 'no-host') return 'no-host';
    if (phase === 'refused') return 'refused';
    const snapshot = this.store.snapshot();
    if (!snapshot) return phase === 'failed' ? 'failed' : 'loading';
    return snapshot.project ? 'board' : 'no-project';
  });
  /** The project's name as baton gives it; "baton" until then, and without a project. */
  protected readonly title = computed(() => (this.view() === 'board' ? (this.store.projectName() ?? 'baton') : 'baton'));
  protected readonly projectLabel = computed(() => this.store.projectName() ?? 'this project');
  protected readonly fresh = computed(() => freshness(this.store.freshness(), this.store.zone()));
  /** A refusal or a first load that failed says so in its banner; the header says nothing about time then. */
  protected readonly showFreshness = computed(() => this.view() !== 'no-host' && this.view() !== 'refused' && this.view() !== 'failed');

  constructor() {
    void this.store.start();
    // The host sizes the frame to the board: tell it every time the content's height changes.
    const observer = new ResizeObserver(() => {
      const root = document.documentElement;
      this.store.sizeChanged(root.scrollWidth, this.host.nativeElement.getBoundingClientRect().height);
    });
    observer.observe(this.host.nativeElement);
    inject(DestroyRef).onDestroy(() => observer.disconnect());
  }

  /**
   * After an action: say what it did, and keep focus where the change is: on the next open card's first action
   * (a card folded to one line is passed over), or on the section heading when no open card is left
   * (docs/design/mcp-app.md, Actions).
   */
  protected answered(event: Answered): void {
    const index = [...document.querySelectorAll<HTMLElement>('[data-card]')].findIndex((element) => element.dataset['card'] === event.key);
    this.store.notice.set(event.said);
    afterNextRender(
      () => {
        const cards = [...document.querySelectorAll<HTMLElement>('[data-card]')];
        const still = cards.findIndex((element) => element.dataset['card'] === event.key);
        const from = still >= 0 ? still + 1 : Math.max(0, index);
        const open = (element: HTMLElement) => element.dataset['card'] !== event.key && !element.hasAttribute('data-folded');
        const next = index < 0 ? null : (cards.slice(from).find(open) ?? cards.slice(0, from).reverse().find(open) ?? null);
        const target = next?.querySelector<HTMLElement>('[data-first]') ?? document.getElementById(index >= 0 && cards.length ? 'needs-title' : 'who-title');
        target?.focus();
      },
      {injector: this.injector},
    );
  }
}
