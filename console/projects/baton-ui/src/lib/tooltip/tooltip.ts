import {DOCUMENT} from '@angular/common';
import {Component, DestroyRef, Directive, ElementRef, Injectable, inject, input} from '@angular/core';

/** The texts that can be cut with an ellipsis: they show whole in the tooltip when they do not fit. */
const CUT = '.trunc, .row-link, .context, .meta, .lbl, .name, .for, .wtitle, .wlink, .nav-label';
const GAP = 4;
const EDGE = 8;

/** Whether an element's text is cut: wider than its box where it does not wrap, or longer than the lines it is clamped to. */
export function isCut(element: Element): boolean {
  if (!(element instanceof HTMLElement)) return false;
  if (element.scrollWidth > element.clientWidth + 1) return true;
  return getComputedStyle(element).webkitLineClamp !== 'none' && element.scrollHeight > element.clientHeight + 1;
}

/** The popover or menu a control opens: its popovertarget, else the element its aria-controls names. */
function controlled(control: Element): Element | null {
  const button = control.closest('button, [aria-controls]');
  if (!button) return null;
  const target = (button as HTMLButtonElement).popoverTargetElement ?? null;
  if (target) return target;
  const id = button.getAttribute('aria-controls');
  return id ? button.ownerDocument.getElementById(id) : null;
}

/** Whether a control's menu or popover is open now: its tip would cover what it opened. */
function opened(control: Element): boolean {
  if (control.closest('[aria-expanded="true"]')) return true;
  return !!controlled(control)?.matches(':popover-open');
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
  /** Whether focus on the owner asked for the tip: the pointer moving elsewhere then leaves it, focus leaving hides it. */
  private byFocus = false;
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
    // Focus moves inside the browser's popover steps (an auto popover gives focus back to its opener as it closes, and
    // focuses its autofocus control as it opens), and a popover may not open during another one's show or hide. When
    // a person's click runs those steps no script is on the stack, so a microtask would still run inside them: a tip
    // asked for by focus waits one task, which starts only after they end.
    doc.addEventListener('focusin', (event) => setTimeout(() => this.document.activeElement === event.target && this.interest(event.target, 'focus')), {signal});
    doc.addEventListener('focusout', () => this.hide(), {signal});
    // A control's menu opening hides that control's tip, which would sit on the menu's first item.
    doc.addEventListener(
      'beforetoggle',
      (event) => {
        if ((event as ToggleEvent).newState === 'open' && event.target !== this.tip && this.owner && controlled(this.owner) === event.target) this.hide();
      },
      {capture: true, signal},
    );
    doc.addEventListener(
      'keydown',
      (event) => {
        if (event.key === 'Escape' && this.isOpen()) this.hide();
      },
      {signal},
    );
  }

  /**
   * Shows a text beside an element: a cut value or the name of an icon-only control, below it; a term's hint above it
   * when the viewport has room (`prefer`), so the value under or beside the term stays in view.
   */
  show(anchor: Element, text: string, how: 'pointer' | 'focus' = 'pointer', prefer: 'below' | 'above' = 'below'): void {
    const value = text.replace(/\s+/g, ' ').trim();
    if (!value) return;
    const tip = this.element();
    tip.textContent = value;
    this.byFocus = how === 'focus' || (this.byFocus && this.owner === anchor && this.isOpen());
    this.owner = anchor;
    if (!this.isOpen()) tip.showPopover();
    this.place(anchor, tip, prefer);
  }

  hide(): void {
    this.owner = null;
    this.byFocus = false;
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
      if (opened(explicit)) this.hide();
      else this.show(explicit, explicit.getAttribute('data-tip') ?? '', how, explicit.getAttribute('data-tip-place') === 'above' ? 'above' : 'below');
      return;
    }
    // On focus, a part's tip never opens over an alert the focused element shows, such as a card's refused move.
    const parts = target.querySelector('[role="alert"]') ? [] : [...target.querySelectorAll(CUT)];
    const cut = how === 'focus' ? [target, ...parts].find((one) => one.matches(CUT) && isCut(one)) : target.closest(CUT);
    if (cut && isCut(cut)) this.show(cut, cut.textContent ?? '', how);
    else if (how === 'pointer' && this.owner && !this.byFocus && !this.owner.contains(target)) this.hide();
  }

  private lose(event: PointerEvent): void {
    if (!this.owner || this.byFocus) return;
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
      if (!this.byFocus && !(next instanceof Node && this.owner?.contains(next))) this.hide();
    });
    this.document.body.append(tip);
    this.tip = tip;
    return tip;
  }

  /** On the side asked for when it has room, else on the other; kept inside the viewport's width. */
  private place(anchor: Element, tip: HTMLElement, prefer: 'below' | 'above'): void {
    const box = anchor.getBoundingClientRect();
    const view = this.document.documentElement;
    const width = tip.offsetWidth;
    const height = tip.offsetHeight;
    const roomBelow = box.bottom + GAP + height <= view.clientHeight - EDGE;
    const roomAbove = box.top - GAP - height >= EDGE;
    const above = prefer === 'above' ? roomAbove || !roomBelow : !roomBelow;
    const top = above ? Math.max(EDGE, box.top - GAP - height) : box.bottom + GAP;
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

let nextTerm = 0;

/**
 * A term whose hint says what it means, such as Spent on an item's Details or a column head:
 * `<bt-term [hint]="…">Spent</bt-term>`. The term is a native button, so the keyboard reaches it and draws its focus
 * ring (WCAG 2.1.1), and a dotted underline says a hint is there. The page's one tip shows the hint on hover, on focus
 * and on press, since a tap may give no focus; Escape hides it and the pointer can move onto it (WCAG 1.4.13). The tip
 * is visual only: a screen reader hears the hint as the term's description, from the words the page already has when
 * `describedBy` names them, otherwise from the term's own copy right after it, which reading in order reaches once.
 */
@Component({
  selector: 'bt-term',
  template: `<button type="button" class="term" [attr.data-tip]="hint()" data-tip-place="above" [attr.aria-describedby]="describedBy() ?? id" (click)="show($event)"><ng-content /></button>@if (!describedBy()) {<span class="vh" [id]="id">{{ hint() }}</span>}`,
  styles: `
    /* Text where it stands, in the line's own type and color; the padding gives the press its 24 px target and the
       negative margin gives the line its height back, so a term never moves the rows around it. */
    .term {
      padding: calc((var(--layout-target-min) - 1lh) / 2) 0;
      margin: calc((1lh - var(--layout-target-min)) / 2) 0;
      border: 0;
      background: none;
      color: inherit;
      font: inherit;
      text-align: inherit;
      text-decoration: underline dotted;
      text-underline-offset: 3px;
      cursor: help;
    }
    /* On a phone and a touch screen, the touch target (console.md, Responsive rules) is a hit area around the word:
       the button's own box and its focus ring hug the word, so they cover no value beside or under it. */
    @media (max-width: 759.98px), (pointer: coarse) {
      .term {
        position: relative;
        padding-block: 0;
        margin-block: 0;
      }
      .term::before {
        content: '';
        position: absolute;
        inset-block: calc((1lh - var(--layout-target-touch)) / 2);
        inset-inline: min(0px, calc((100% - var(--layout-target-touch)) / 2));
      }
    }
  `,
})
export class Term {
  readonly hint = input.required<string>();
  /** The id of the page's own words for the hint, when it has them: the term then adds no copy of its own. */
  readonly describedBy = input<string | null>(null);
  protected readonly id = `bt-term-${nextTerm++}`;
  private readonly tips = inject(Tips);

  constructor() {
    this.tips.watch();
  }

  /** A press shows the hint too: Enter after Escape, or a tap that gives no focus. A focused term keeps it while focused. */
  protected show(event: MouseEvent): void {
    const term = event.currentTarget as Element;
    this.tips.show(term, this.hint(), term.ownerDocument.activeElement === term ? 'focus' : 'pointer', 'above');
  }
}
