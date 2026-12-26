import {DestroyRef, Injectable, computed, inject, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import type {InboxItem} from 'baton-ui/core';
import {BatonApi} from './api';
import {LiveStream} from './live-stream';

/** Kinds that wait for the reader to act; the rest are for their information (console.md, Inbox). */
export const WAITING_KINDS: ReadonlySet<InboxItem['kind']> = new Set(['handoff', 'request', 'decision', 'approval', 'team_assignment', 'delegated_item', 'lock_expiring']);

/**
 * What asks the reader for an action: the kinds above, the lessons a project's agents wait to have confirmed (D69),
 * and an import placeholder that waits for an admin to merge it (ref placeholder:<member>).
 */
export function asksReader(item: Pick<InboxItem, 'kind' | 'ref'>): boolean {
  return WAITING_KINDS.has(item.kind) || (item.kind === 'notice' && (item.ref.startsWith('lessons') || item.ref.startsWith('placeholder:')));
}

const LIMIT = 500;

/** How many inbox items wait for the reader, for the header and sidebar; kept current by the live stream. */
@Injectable({providedIn: 'root'})
export class InboxCount {
  private readonly api = inject(BatonApi);
  private readonly items = signal<readonly InboxItem[] | null>(null);
  private readonly full = signal(false);
  readonly waiting = computed(() => (this.items() ?? []).filter((item) => asksReader(item)).length);
  readonly known = computed(() => this.items() !== null);
  /** "3", or "500+" when there are more than one page holds. */
  readonly label = computed(() => (this.full() ? `${LIMIT}+` : String(this.waiting())));

  constructor() {
    const live = inject(LiveStream);
    const subscription = live.on('inbox.', 'handoff.', 'request.', 'decision.', 'result.', 'approval.').subscribe(() => void this.refresh());
    const reload = live.reloads.subscribe(() => void this.refresh());
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      reload.unsubscribe();
    });
  }

  async refresh(): Promise<void> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/inbox', {query: {done: false, limit: LIMIT}}));
      this.items.set(page.items);
      this.full.set(page.next_cursor !== null);
    } catch {
      // The count stays as it was; the inbox page itself says when it cannot load.
    }
  }
}
