import {Component, computed, inject, input, output, viewChild} from '@angular/core';
import {Sheet, StateChip, resourceWords, type Project} from 'baton-ui';
import {TimeControl} from '../core/time-control';
import {ClaimDetail} from './claim-detail';

/**
 * A claim in a side sheet beside the board or the claims map: the claimed part as a person names it and where it is,
 * its state, and the claim's details with their actions.
 */
@Component({
  selector: 'bt-claim-sheet',
  imports: [ClaimDetail, Sheet, StateChip],
  template: `
    <bt-sheet [open]="open()" [actionsOff]="actionsOff()" (backToNow)="time.backToNow()" (closed)="closed.emit()">
      <span sheet-title>
        @if (words(); as words) {
          <span [class.key]="words.key">{{ words.label }}</span>
        } @else {
          Claim
        }
      </span>
      @if (words(); as words) {
        <p sheet-context class="context">{{ words.where }}</p>
      }
      @if (detail.claim()) {
        <span sheet-chips>
          @if (detail.live()) {
            <bt-state-chip group="claims" [state]="detail.style()" />
          } @else {
            <bt-state-chip group="claims" state="expired" [label]="detail.endedLabel()" />
          }
        </span>
      }
      <bt-claim-detail #detail [claimId]="claimId()" [project]="project()" [mapLink]="mapLink()" (changed)="changed.emit($event)" />
    </bt-sheet>
  `,
})
export class ClaimSheet {
  readonly claimId = input.required<string | null>();
  /** The project the claim belongs to, for its name, its policy and the reader's role. */
  readonly project = input<Project | null>(null);
  /** Shown on the board, where the claims map is one link away. */
  readonly mapLink = input<readonly string[] | null>(null);
  readonly closed = output<void>();
  /** A change the reader made (release, break): the page reloads what it shows. */
  readonly changed = output<{readonly claimId: string; readonly holderNow: string | null}>();
  private readonly detailRef = viewChild.required(ClaimDetail);
  protected readonly open = computed(() => this.claimId() !== null);
  /** The claimed part as a person names it, and where it is: "3 Fees by country", "Section of EU fee report.docx". */
  protected readonly words = computed(() => {
    const claim = this.detailRef().claim();
    return claim ? resourceWords(claim.resource, claim.source) : null;
  });
  protected readonly time = inject(TimeControl);
  /** While a past moment is shown the sheet says why it offers no action. */
  protected readonly actionsOff = computed(() => (this.time.active() ? `No actions while you look at ${this.time.moment()}.` : null));

  /** Reads the claim again, after a live change. */
  refresh(): void {
    this.detailRef().refresh();
  }
}
