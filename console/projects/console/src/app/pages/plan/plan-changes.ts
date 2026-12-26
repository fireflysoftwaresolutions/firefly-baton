import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {Avatar, Rows, Skeleton, Time, type ChangelogEntry, type PlanWork} from 'baton-ui';
import {BatonApi} from '../../core/api';
import {changeSentence} from './plan-model';

const ASSIGNMENT_TYPES = new Set(['item.assigned', 'item.delegated', 'item.roles_changed']);

interface Change {
  readonly entry: ChangelogEntry;
  readonly sentence: string;
}

/**
 * Changes (console.md, Plans): every change of who does what in the plan's items, newest first, each with who made
 * it and their reason, as they wrote it.
 */
@Component({
  selector: 'bt-plan-changes',
  imports: [Avatar, Rows, Skeleton, Time],
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
  template: `
    <section class="card list history" aria-labelledby="pc-title" [attr.aria-busy]="changes() ? null : 'true'">
      <header><div class="t"><h2 class="title" id="pc-title">Changes to who does what</h2><p class="meta">Newest first, each with its reason</p></div></header>
      @if (changes(); as changes) {
        <div class="row-list lined" btRows>
          @for (change of changes; track change.entry.entry) {
            <div class="row-item">
              <span class="cell"><bt-avatar size="sm" [name]="change.entry.attribution.member?.display_name ?? 'Someone outside baton'" /><span class="trunc">{{ change.sentence }}</span></span>
              <span class="cell quiet" data-label="Why">
                @if (change.entry.reason?.text; as reason) {
                  <span class="trunc" dir="auto">“{{ reason }}”</span>
                } @else {
                  <span class="trunc">No reason needed</span>
                }
              </span>
              <span class="cell end" data-label="When"><bt-time [at]="change.entry.at" /></span>
            </div>
          } @empty {
            <div class="row-item"><span class="cell quiet"><span class="trunc">Nobody has changed who does what in this plan yet</span></span></div>
          }
        </div>
      } @else {
        <div class="row-list lined" btSkeleton>
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="avatar sm"></span><span class="trunc">A person gave a part of the work to someone</span></span><span class="cell"><span class="trunc">Their reason</span></span><span class="cell"><span class="trunc">09:40</span></span></div>
          }
        </div>
      }
    </section>
  `,
})
export class PlanChanges {
  readonly work = input.required<PlanWork>();
  private readonly api = inject(BatonApi);
  private readonly loaded = signal<readonly Change[] | null>(null);
  protected readonly changes = computed(() => this.loaded());
  private generation = 0;

  constructor() {
    effect(() => {
      const work = this.work();
      untracked(() => void this.load(work));
    });
  }

  private async load(work: PlanWork): Promise<void> {
    const generation = ++this.generation;
    const items = work.units.filter((unit) => unit.kind === 'item');
    const pages = await Promise.all(
      items.map((unit) =>
        firstValueFrom(this.api.get('/v1/items/{itemId}/changelog', {path: {itemId: unit.id}, query: {limit: 50}}))
          .then((page) => page.items.filter((entry) => ASSIGNMENT_TYPES.has(entry.type)).map((entry) => ({entry, sentence: changeSentence(entry, unit.title)})))
          .catch(() => [] as Change[]),
      ),
    );
    if (generation !== this.generation) return;
    this.loaded.set(pages.flat().sort((a, b) => b.entry.at.localeCompare(a.entry.at) || b.entry.entry.localeCompare(a.entry.entry)));
  }
}
