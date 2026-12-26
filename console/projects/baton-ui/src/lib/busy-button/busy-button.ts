import {DestroyRef, Directive, ElementRef, afterEveryRender, computed, inject, input, signal} from '@angular/core';

/**
 * A button that works while its request runs. A disabled button drops keyboard focus to the page, so the person
 * loses her place, during the request and after a failure that leaves the button where it was. While `btBusy` is
 * true the button is aria-disabled and aria-busy instead: it keeps focus and looks disabled (system.css), and a press
 * sends nothing, whether by Enter, Space or the pointer, or by Enter in a field of its form for a submit button.
 *
 * Its template turns the label into the working label ("Archive the project" becomes "Archiving…"), and the button
 * keeps its width while it works, so nothing beside it moves. A working label shorter than the label needs nothing
 * more; a longer one is named in `btWorking`, so the button makes room for it before the first press. A button wider
 * than its label, one that fills its column, keeps its width whatever the label says and needs no room; one whose row
 * cuts its label keeps the width its row gives it.
 */
@Directive({
  selector: 'button[btBusy]',
  host: {
    '[attr.aria-disabled]': 'busy() ? "true" : null',
    '[attr.aria-busy]': 'busy() ? "true" : null',
    '[style.min-inline-size]': 'room()',
  },
})
export class BusyButton {
  readonly busy = input(false, {alias: 'btBusy'});
  /** The working label, when it is longer than the button's label: "Approving…" for Approve. */
  readonly btWorking = input<string | null>(null);

  /** The width, in CSS pixels, of the button with its label, plus what a longer working label needs. */
  private readonly reserve = signal<number | null>(null);
  protected readonly room = computed(() => {
    const reserve = this.reserve();
    return reserve !== null && (this.busy() || this.btWorking()) ? `${reserve}px` : null;
  });

  private readonly button = inject<ElementRef<HTMLButtonElement>>(ElementRef).nativeElement;
  /** The label and working label last measured: a new render measures again only when one of them changed. */
  private measured: string | null = null;

  constructor() {
    const button = this.button;
    // A capturing listener on the button runs before the page's own click listeners on it; canceling the click also
    // cancels the form submission a submit button's press, or Enter in one of the form's fields, would start.
    const ignore = (event: Event) => {
      if (!this.busy()) return;
      event.preventDefault();
      event.stopImmediatePropagation();
    };
    button.addEventListener('click', ignore, {capture: true});
    // The label's own width changes when the page's font arrives or its container resizes a full-width button.
    const resized = new ResizeObserver(() => this.measure(true));
    resized.observe(button);
    document.fonts?.ready.then(() => this.measure(true));
    // Measuring writes the button's styles for a moment to read its width: the read phase allows no writes.
    afterEveryRender({mixedReadWrite: () => this.measure(false)});
    inject(DestroyRef).onDestroy(() => {
      button.removeEventListener('click', ignore, {capture: true});
      resized.disconnect();
    });
  }

  /** Measures the button with its label, never with the working label, which shows only while it works. */
  private measure(again: boolean): void {
    if (this.busy()) return;
    const button = this.button;
    const label = labelText(button);
    const working = this.btWorking();
    const key = `${label}\u0000${working ?? ''}`;
    if (!again && key === this.measured) return;
    const style = button.style;
    const [room, size, flex] = [style.minInlineSize, style.inlineSize, style.flex];
    style.minInlineSize = '';
    const width = button.getBoundingClientRect().width;
    // The width its label gives it, whatever its column or row would stretch it to.
    style.inlineSize = 'max-content';
    style.flex = 'none';
    const content = button.getBoundingClientRect().width;
    const longer = working ? Math.max(0, textWidth(button, working) - textWidth(button, label)) : 0;
    [style.minInlineSize, style.inlineSize, style.flex] = [room, size, flex];
    this.measured = key;
    // A button that is not shown (in a closed dialog) has no width yet, and one wider than its label needs no room.
    // One whose row cuts its label keeps the width its row gives it: its label is cut already, whatever it says.
    const reserve = !width || width > content + longer + 0.5 ? null : content > width + 0.5 ? width : content + longer;
    if (reserve !== this.reserve()) this.reserve.set(reserve);
  }
}

/** The label a sighted reader sees on the button: its text outside icons and visually hidden parts. */
function labelText(button: HTMLElement): string {
  let text = '';
  const walk = (node: Node) => {
    if (node instanceof Element) {
      if (node.matches('.vh, [aria-hidden="true"], bt-icon, svg')) return;
      node.childNodes.forEach(walk);
    } else if (node.nodeType === Node.TEXT_NODE) {
      text += node.textContent ?? '';
    }
  };
  walk(button);
  return text.replace(/\s+/g, ' ').trim();
}

/** The width of a text in the button's own type, measured in a hidden probe that leaves before the page paints. */
function textWidth(button: HTMLElement, text: string): number {
  const probe = document.createElement('span');
  probe.textContent = text;
  probe.style.cssText = 'position:absolute;visibility:hidden;white-space:pre';
  button.append(probe);
  const width = probe.getBoundingClientRect().width;
  probe.remove();
  return width;
}
