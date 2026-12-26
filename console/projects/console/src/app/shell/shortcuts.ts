import {DOCUMENT} from '@angular/common';
import {Component, DestroyRef, ElementRef, Injectable, inject, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {SheetHost} from 'baton-ui/core';
import {Preferences} from '../core/preferences';
import {Projects} from '../core/projects';
import {historyLink, liveLink, projectLink} from '../core/routes';

export interface ShortcutHandlers {
  focusSearch(): void;
  showList(): void;
  /** Opens the menu sheet on a phone, where the place switcher lives; resolves once it is open. */
  openMenu(): Promise<void>;
}

/** A page's own keys while it is open, such as j and k in the inbox. */
export type PageKeys = Partial<Record<string, () => void>>;

function inField(target: EventTarget | null): boolean {
  return target instanceof Element && !!target.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
}

/**
 * The console's keyboard shortcuts (console.md, the shell): / search, g i Inbox, g m My work, g o Overview, g w
 * Work, g l Live, g h History, g s Project settings, p the place menu, ? the list, Esc closes the top sheet.
 * Character keys work only outside fields and only while shortcuts are on in the person menu (WCAG 2.1.4).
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
      // Work, Overview and Project settings need one project: from All projects or the organization, the last one.
      const key = this.projects.placeKey();
      const last = key ?? this.projects.lastProjectKey();
      const targets: Record<string, unknown[] | null> = {
        i: ['/inbox'],
        m: ['/my-work'],
        o: last ? projectLink(last) : null,
        w: last ? projectLink(last, 'work') : null,
        l: liveLink(key),
        h: historyLink(key),
        s: last ? projectLink(last, 'settings') : null,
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
    } else if (event.key === 'p') {
      // The place menu: the switcher of the sidebar the reader can see (the menu sheet's on a phone).
      const visible = () => [...this.document.querySelectorAll<HTMLButtonElement>('.place-switch')].find((one) => one.checkVisibility());
      const shown = visible();
      event.preventDefault();
      if (shown) shown.click();
      // On a phone the only switcher is in the closed menu sheet: open the sheet, then its place menu.
      else void this.handlers?.openMenu().then(() => visible()?.click());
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
      font: var(--type-title);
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
    {keys: '/ or Ctrl K', does: 'Search or jump to'},
    {keys: 'g i', does: 'Go to your Inbox'},
    {keys: 'g m', does: 'Go to My work'},
    {keys: 'g o', does: 'Go to the project’s Overview'},
    {keys: 'g w', does: 'Go to Work'},
    {keys: 'g l', does: 'Go to Live'},
    {keys: 'g h', does: 'Go to History'},
    {keys: 'g s', does: 'Go to Project settings'},
    {keys: 'p', does: 'Change where you work'},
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
