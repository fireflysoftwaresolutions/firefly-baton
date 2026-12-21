import {DOCUMENT} from '@angular/common';
import {Component, DestroyRef, ElementRef, Injectable, inject, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {SheetHost} from 'baton-ui/core';
import {Preferences} from '../core/preferences';
import {Projects} from '../core/projects';

export interface ShortcutHandlers {
  focusSearch(): void;
  showList(): void;
}

/** A page's own keys while it is open, such as j and k in the inbox. */
export type PageKeys = Partial<Record<string, () => void>>;

function inField(target: EventTarget | null): boolean {
  return target instanceof Element && !!target.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
}

/**
 * The console's keyboard shortcuts (console.md, the shell): / search, g b board, g i inbox, g c claims map, g w work
 * items, g t trace, ? the list, Esc closes the top sheet. Character keys work only outside fields and only while
 * shortcuts are on in the person menu (WCAG 2.1.4).
 */
@Injectable({providedIn: 'root'})
export class Shortcuts {
  private readonly router = inject(Router);
  private readonly projects = inject(Projects);
  private readonly preferences = inject(Preferences);
  private readonly sheets = inject(SheetHost);
  private readonly document = inject(DOCUMENT);
  private handlers: ShortcutHandlers | null = null;
  private page: PageKeys = {};
  private pendingG = false;
  private gTimer: ReturnType<typeof setTimeout> | null = null;

  constructor() {
    const listener = (event: KeyboardEvent) => this.onKeydown(event);
    this.document.addEventListener('keydown', listener);
    inject(DestroyRef).onDestroy(() => this.document.removeEventListener('keydown', listener));
  }

  attach(handlers: ShortcutHandlers): void {
    this.handlers = handlers;
  }

  /** A page registers its keys while open; returns the function that removes them. */
  usePageKeys(keys: PageKeys): () => void {
    this.page = keys;
    return () => {
      if (this.page === keys) this.page = {};
    };
  }

  private onKeydown(event: KeyboardEvent): void {
    if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
    if (event.key === 'Escape') {
      if (this.document.querySelector('dialog:modal')) return;
      if (this.sheets.closeTop()) event.preventDefault();
      return;
    }
    if (!this.preferences.shortcuts() || inField(event.target)) return;
    if (this.pendingG) {
      this.pendingG = false;
      const project = this.projects.current();
      const base = project ? ['/p', ...project.key.split('/')] : null;
      const targets: Record<string, unknown[] | null> = {
        b: ['/board'],
        i: ['/inbox'],
        c: base ? [...base, 'claims'] : null,
        w: base ? [...base, 'items'] : null,
        t: ['/trace'],
      };
      const target = targets[event.key];
      if (target) {
        event.preventDefault();
        void this.router.navigate(target);
      }
      return;
    }
    if (event.key === '/') {
      event.preventDefault();
      this.handlers?.focusSearch();
    } else if (event.key === '?') {
      event.preventDefault();
      this.handlers?.showList();
    } else if (event.key === 'g') {
      this.pendingG = true;
      if (this.gTimer) clearTimeout(this.gTimer);
      this.gTimer = setTimeout(() => (this.pendingG = false), 1200);
    } else {
      const action = this.page[event.key];
      if (action) {
        event.preventDefault();
        action();
      }
    }
  }
}

/** The list of keyboard shortcuts, opened with ? or from the person menu. */
@Component({
  selector: 'bt-shortcut-list',
  template: `
    <dialog #dialog aria-labelledby="shortcuts-title" closedby="any">
      <div class="dlg">
        <h1 id="shortcuts-title">Keyboard shortcuts</h1>
        <p class="lead">They work when the cursor is not in a field. Turn them off in the person menu.</p>
        <dl class="keys">
          @for (key of keys; track key.keys) {
            <dt><kbd>{{ key.keys }}</kbd></dt>
            <dd>{{ key.does }}</dd>
          }
        </dl>
        <div class="actions"><button type="button" class="btn" autofocus (click)="close()">Close</button></div>
      </div>
    </dialog>
  `,
  styles: `
    .dlg {
      display: grid;
      gap: var(--space-4);
      padding: var(--space-6);
    }
    h1 {
      font: var(--type-title-md);
    }
    .lead {
      color: var(--muted);
    }
    .keys {
      display: grid;
      grid-template-columns: max-content minmax(0, 1fr);
      gap: var(--space-2) var(--space-4);
      align-items: center;
    }
    kbd {
      font: var(--type-code);
      border: 1px solid var(--border);
      border-bottom-width: 2px;
      border-radius: var(--radius-xs);
      padding: 1px 6px;
      background: var(--canvas);
    }
  `,
})
export class ShortcutList {
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  protected readonly keys = [
    {keys: '/', does: 'Search items, plans and notes'},
    {keys: 'g b', does: 'Go to the board'},
    {keys: 'g i', does: 'Go to the inbox'},
    {keys: 'g c', does: 'Go to the claims map'},
    {keys: 'g w', does: 'Go to work items'},
    {keys: 'g t', does: 'Go to the trace explorer'},
    {keys: 'j k', does: 'Next and previous item in the inbox'},
    {keys: '?', does: 'Show this list'},
    {keys: 'Esc', does: 'Close the sheet or dialog on top'},
  ];
  readonly isOpen = signal(false);

  open(): void {
    if (!this.dialog().nativeElement.open) this.dialog().nativeElement.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close();
  }
}
