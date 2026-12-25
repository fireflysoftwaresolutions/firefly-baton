import {Component, DestroyRef, ElementRef, booleanAttribute, effect, inject, input, output, untracked, viewChild} from '@angular/core';
import {Icon} from '../icon/icon';
import {SheetHost} from './sheet-host';

/** Wide enough for a 440 px sheet beside the content. */
export const SHEET_BESIDE_QUERY = '(min-width: 1100px)';

/**
 * Details in a side sheet on the right, 440 px (full screen on phones). From 1100 px it is a non-modal dialog
 * beside the content, which gives up the sheet's width; below, a modal one with the page inert. Either way: a
 * visible close button, Esc, focus on the heading when it opens and back to the opener when it closes.
 */
@Component({
  selector: 'bt-sheet',
  imports: [Icon],
  template: `
    <dialog #dialog class="sheet" tabindex="-1" [attr.aria-labelledby]="headingId" (cancel)="onCancel($event)" (keydown.escape)="onEscape($event)">
      <div class="sheet-head">
        <ng-content select="[sheet-mark]" />
        <div class="t">
          <h2 #heading [id]="headingId" tabindex="-1"><ng-content select="[sheet-title]" /></h2>
          <ng-content select="[sheet-context]" />
        </div>
        <ng-content select="[sheet-chips]" />
        <button type="button" class="btn quiet icon close" aria-label="Close" data-tip="Close" (click)="close()"><bt-icon name="x" /></button>
      </div>
      <div class="sheet-body" [class.fill]="fill()"><ng-content /></div>
      @if (actionsOff(); as note) {
        <div class="sheet-foot off">
          <p>{{ note }}</p>
          <button type="button" class="btn" (click)="backToNow.emit()">Back to now</button>
        </div>
      } @else {
        <div class="sheet-foot"><ng-content select="[sheet-actions]" /></div>
      }
    </dialog>
  `,
  styleUrl: './sheet.css',
})
export class Sheet {
  private static next = 0;
  readonly open = input.required<boolean>();
  /** While the page shows a past moment: the one line that replaces the actions ("No actions while you look at …"). */
  readonly actionsOff = input<string | null>(null);
  /** The body's one item takes the sheet's whole height, for content that ends in its own action row. */
  readonly fill = input(false, {transform: booleanAttribute});
  readonly closed = output<void>();
  readonly backToNow = output<void>();

  protected readonly headingId = `bt-sheet-${Sheet.next++}`;
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly heading = viewChild.required<ElementRef<HTMLElement>>('heading');
  private readonly host = inject(SheetHost);
  private readonly media = matchMedia(SHEET_BESIDE_QUERY);
  private opener: HTMLElement | null = null;

  constructor() {
    effect(() => {
      const open = this.open();
      untracked(() => (open ? this.show() : this.hide(false)));
    });
    const relayout = () => {
      if (this.dialog().nativeElement.open) this.show(true);
    };
    this.media.addEventListener('change', relayout);
    inject(DestroyRef).onDestroy(() => {
      this.media.removeEventListener('change', relayout);
      this.host.closed(this);
    });
  }

  /** Closes the sheet as the reader asked (button, Esc): the parent clears the record from the URL. */
  close(): void {
    this.hide(true);
  }

  private show(relayout = false): void {
    const dialog = this.dialog().nativeElement;
    const beside = this.media.matches;
    if (!relayout && dialog.open) return;
    if (!relayout) {
      const active = document.activeElement;
      this.opener = active instanceof HTMLElement && !dialog.contains(active) ? active : null;
    }
    if (dialog.open) dialog.close();
    if (beside) dialog.show();
    else dialog.showModal();
    this.host.opened(this, beside);
    this.heading().nativeElement.focus();
  }

  private hide(emit: boolean): void {
    const dialog = this.dialog().nativeElement;
    if (!dialog.open) return;
    dialog.close();
    this.host.closed(this);
    const opener = this.opener;
    this.opener = null;
    if (opener?.isConnected) opener.focus();
    if (emit) this.closed.emit();
  }

  protected onCancel(event: Event): void {
    event.preventDefault();
    this.close();
  }

  protected onEscape(event: Event): void {
    const dialog = this.dialog().nativeElement;
    if (dialog.matches(':modal')) return;
    // A menu opened from the sheet sits on top of it: Esc closes the menu first, by its own light dismiss, which
    // preventDefault here would cancel (WCAG 2.1.2).
    if (dialog.ownerDocument.querySelector(':popover-open')) return;
    event.preventDefault();
    this.close();
  }
}
