import {Injectable, computed, signal} from '@angular/core';

/** Which side sheets are open beside the content, so the shell gives up their width (WCAG 2.4.11). */
@Injectable({providedIn: 'root'})
export class SheetHost {
  private readonly beside = signal<ReadonlySet<object>>(new Set());
  private readonly stack = signal<readonly {close(): void}[]>([]);
  /** True while a non-modal sheet sits beside the content. */
  readonly besideContent = computed(() => this.beside().size > 0);

  opened(sheet: {close(): void}, besideContent: boolean): void {
    this.stack.update((open) => [...open.filter((s) => s !== sheet), sheet]);
    this.beside.update((open) => {
      const next = new Set(open);
      if (besideContent) next.add(sheet);
      else next.delete(sheet);
      return next;
    });
  }

  closed(sheet: {close(): void}): void {
    this.stack.update((open) => open.filter((s) => s !== sheet));
    this.beside.update((open) => {
      const next = new Set(open);
      next.delete(sheet);
      return next;
    });
  }

  /** Closes the sheet opened last (Esc from anywhere on the page). Returns false when none is open. */
  closeTop(): boolean {
    const top = this.stack().at(-1);
    if (!top) return false;
    top.close();
    return true;
  }
}
