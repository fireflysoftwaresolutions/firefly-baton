import {Directive, ElementRef, inject} from '@angular/core';

/** The control that opens a row: its stretched link or button. */
const ROW_TARGET = '.row-link, .tree [role="treeitem"] > .node .row-link';

/**
 * Arrow keys move between the rows of a list (DESIGN.md, Rows): Down and Up to the next and previous row's main
 * link, Home and End to the first and last. Enter opens the row (the link or button does that itself). The rows may
 * sit in several cards under one container, as the board's people do, so they move across cards in reading order.
 */
@Directive({
  selector: '[btRows]',
  host: {'(keydown)': 'onKeydown($event)', 'data-rows': ''},
})
export class Rows {
  private readonly element = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;

  protected onKeydown(event: KeyboardEvent): void {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    const target = event.target;
    if (!(target instanceof HTMLElement) || !target.matches(ROW_TARGET)) return;
    const rows = [...this.element.querySelectorAll<HTMLElement>(ROW_TARGET)].filter((row) => row.offsetParent !== null || row === target);
    const at = rows.indexOf(target);
    if (at < 0) return;
    const to = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 : at + (event.key === 'ArrowDown' ? 1 : -1);
    const next = rows[Math.min(Math.max(to, 0), rows.length - 1)];
    event.preventDefault();
    if (next !== target) next.focus();
  }
}
