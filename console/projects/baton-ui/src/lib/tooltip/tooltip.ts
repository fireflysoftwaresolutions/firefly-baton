import {DOCUMENT} from '@angular/common';
import {DestroyRef, Directive, ElementRef, Injectable, inject, input} from '@angular/core';

/** The texts that can be cut with an ellipsis: they show whole in the tooltip when they do not fit. */
const CUT = '.trunc, .row-link, .context, .meta, .lbl, .name, .for, .wtitle, .nav-label';
const GAP = 4;
const EDGE = 8;

/** Whether an element's text is cut: it is wider than its box and does not wrap. */
export function isCut(element: Element): boolean {
  return element instanceof HTMLElement && element.scrollWidth > element.clientWidth + 1;
}

/**
 * One shared tooltip for the whole page (DESIGN.md, Overlays): the full value of a cut text and the name of an
 * icon-only control, on hover and on focus. It is dismissed by Escape, the pointer can move onto it without it
 * closing, and it stays until hover or focus leaves (WCAG 1.4.13). It never carries meaning the page lacks: a cut
 * text is whole in the accessible name, and an icon-only control has its aria-label, so the tip is visual only.
 */
@Injectable({providedIn: 'root'})
export class Tips {
  private readonly document = inject(DOCUMENT);
  private tip: HTMLElement | null = null;
  private owner: Element | null = null;
  private watching: AbortController | null = null;

  constructor() {
    inject(DestroyRef).onDestroy(() => {
      this.watching?.abort();
      this.tip?.remove();
    });
  }

  /** Starts showing cut texts whole on hover and focus anywhere in the page. */
  watch(): void {
    if (this.watching) return;
    this.watching = new AbortController();
    const signal = this.watching.signal;
    const doc = this.document;
    doc.addEventListener('pointerover', (event) => this.interest(event.target, 'pointer'), {passive: true, signal});
    doc.addEventListener('pointerout', (event) => this.lose(event as PointerEvent), {signal});
    // Focus moves inside the browser's popover steps (an auto popover gives focus back to its opener as it closes),
    // and a popover may not open during another one's show or hide, so a tip asked for by focus waits for them to end.
    doc.addEventListener('focusin', (event) => queueMicrotask(() => this.document.activeElement === event.target && this.interest(event.target, 'focus')), {signal});
    doc.addEventListener('focusout', () => this.hide(), {signal});
    doc.addEventListener(
      'keydown',
      (event) => {
        if (event.key === 'Escape' && this.isOpen()) this.hide();
      },
      {signal},
    );
  }

  /** Shows a text beside an element: a cut value or the name of an icon-only control. */
  show(anchor: Element, text: string): void {
    const value = text.replace(/\s+/g, ' ').trim();
    if (!value) return;
    const tip = this.element();
    tip.textContent = value;
    this.owner = anchor;
    if (!this.isOpen()) tip.showPopover();
    this.place(anchor, tip);
  }

  hide(): void {
    this.owner = null;
    if (this.tip && this.isOpen()) this.tip.hidePopover();
  }

  /** The text the tip shows now, or null when it is closed (for tests and live checks). */
  current(): string | null {
    return this.isOpen() ? (this.tip?.textContent ?? null) : null;
  }

  private interest(target: EventTarget | null, how: 'pointer' | 'focus'): void {
    if (!(target instanceof Element)) return;
    if (this.tip?.contains(target)) return;
    const explicit = target.closest('[data-tip]');
    if (explicit) {
      this.show(explicit, explicit.getAttribute('data-tip') ?? '');
      return;
    }
    const cut = how === 'focus' ? [target, ...target.querySelectorAll(CUT)].find((one) => one.matches(CUT) && isCut(one)) : target.closest(CUT);
    if (cut && isCut(cut)) this.show(cut, cut.textContent ?? '');
    else if (how === 'pointer' && this.owner && !this.owner.contains(target)) this.hide();
  }

  private lose(event: PointerEvent): void {
    if (!this.owner) return;
    const next = event.relatedTarget;
    if (next instanceof Node && (this.owner.contains(next) || this.tip?.contains(next))) return;
    if (event.target instanceof Node && (this.owner.contains(event.target) || this.tip?.contains(event.target))) this.hide();
  }

  private isOpen(): boolean {
    return !!this.tip?.matches(':popover-open');
  }

  private element(): HTMLElement {
    if (this.tip) return this.tip;
    const tip = this.document.createElement('div');
    tip.className = 'tip';
    tip.setAttribute('popover', supportsHint(this.document) ? 'hint' : 'manual');
    tip.setAttribute('aria-hidden', 'true');
    tip.addEventListener('pointerleave', (event) => {
      const next = event.relatedTarget;
      if (!(next instanceof Node && this.owner?.contains(next))) this.hide();
    });
    this.document.body.append(tip);
    this.tip = tip;
    return tip;
  }

  /** Below the element, or above it when the viewport has no room below; kept inside the viewport's width. */
  private place(anchor: Element, tip: HTMLElement): void {
    const box = anchor.getBoundingClientRect();
    const view = this.document.documentElement;
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const below = box.bottom + GAP + height <= view.clientHeight - EDGE;
    const top = below ? box.bottom + GAP : Math.max(EDGE, box.top - GAP - height);
    const left = Math.min(Math.max(EDGE, box.left), Math.max(EDGE, view.clientWidth - EDGE - width));
    tip.style.top = `${Math.round(top)}px`;
    tip.style.left = `${Math.round(left)}px`;
  }
}

function supportsHint(doc: Document): boolean {
  const probe = doc.createElement('div');
  probe.setAttribute('popover', 'hint');
  return (probe as HTMLElement & {popover?: string}).popover === 'hint';
}

/**
 * A tooltip with its own text on an element, usually an icon-only control whose aria-label says the same:
 * `<button btTip="Copy the address" aria-label="Copy the address">`. Cut texts need nothing: Tips shows them.
 */
@Directive({selector: '[btTip]', host: {'[attr.data-tip]': 'btTip() || null'}})
export class Tip {
  readonly btTip = input.required<string>();

  constructor() {
    const tips = inject(Tips);
    tips.watch();
    const element = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
    inject(DestroyRef).onDestroy(() => {
      if (element.contains(document.activeElement)) tips.hide();
    });
  }
}
