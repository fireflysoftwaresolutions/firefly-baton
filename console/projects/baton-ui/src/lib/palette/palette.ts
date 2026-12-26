import {ChangeDetectionStrategy, Component, ElementRef, computed, effect, input, output, signal, viewChild} from '@angular/core';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';

/** One thing the palette can open or run. */
export interface PaletteEntry {
  readonly id: string;
  /** Its group: "Go to", "Work", "Documents and data", "People", "Actions". */
  readonly group: string;
  readonly label: string;
  /** A short key after the label, such as the item's id. */
  readonly hint?: string;
  readonly icon: IconName;
  /** Other words it is found by. */
  readonly keywords?: string;
  /** Already matched by the server's search: shown whatever the query. */
  readonly matched?: boolean;
  readonly run: () => void;
}

const GROUPS = ['Go to', 'Work', 'Documents and data', 'People', 'Actions'];
let next = 0;

/**
 * The command palette (DESIGN.md, Overlays): Cmd or Ctrl and K, or `/` outside a field, opens one place to search
 * work, documents, people and places and to run a few actions. A combobox over a grouped listbox: the arrows move,
 * Enter opens, Escape closes and focus goes back to what opened it. 32rem high at most; its key hints stay visible.
 */
@Component({
  selector: 'bt-palette',
  imports: [Icon],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <dialog #dialog class="palette" [attr.aria-label]="label()" (close)="onClose()" closedby="any">
      <div class="pal-field">
        <bt-icon name="search" [size]="20" />
        <input
          #field
          type="text"
          role="combobox"
          autocomplete="off"
          spellcheck="false"
          aria-autocomplete="list"
          [attr.aria-expanded]="groups().length > 0"
          [attr.aria-controls]="listId"
          [attr.aria-activedescendant]="activeId()"
          [attr.aria-label]="label()"
          [placeholder]="label()"
          [value]="query()"
          (input)="onInput($event)"
          (keydown)="onKeydown($event)"
        />
      </div>
      <div class="pal-results" role="listbox" [id]="listId" [attr.aria-label]="'Results'">
        @for (group of groups(); track group.name) {
          <div role="group" [attr.aria-label]="group.name">
            <p class="pal-group" aria-hidden="true">{{ group.name }}</p>
            @for (entry of group.entries; track entry.id) {
              <!-- An option of a combobox's listbox: focus stays in the field (aria-activedescendant), whose keys move and choose. -->
              <!-- eslint-disable-next-line @angular-eslint/template/click-events-have-key-events, @angular-eslint/template/interactive-supports-focus -->
              <div
                role="option"
                [id]="optionId(entry)"
                [attr.aria-selected]="entry.id === activeEntry()?.id"
                (pointermove)="active.set(flat().indexOf(entry))"
                (click)="choose(entry)"
              >
                <bt-icon [name]="entry.icon" />
                <span class="trunc">{{ entry.label }}</span>
                @if (entry.hint) {
                  <span class="hint">{{ entry.hint }}</span>
                }
              </div>
            }
          </div>
        } @empty {
          <p class="pal-empty">{{ query() ? 'Nothing matches “' + query() + '”. Try a name, an id or a place.' : 'Type to search work, documents, people and places.' }}</p>
        }
      </div>
      <p class="pal-foot"><span><kbd>↑</kbd> <kbd>↓</kbd> to move</span><span><kbd>Enter</kbd> to open</span><span><kbd>Esc</kbd> to close</span></p>
    </dialog>
  `,
  host: {'(document:keydown)': 'onDocumentKey($event)'},
})
export class Palette {
  readonly entries = input.required<readonly PaletteEntry[]>();
  readonly label = input('Search or jump to');
  /** Whether `/` opens it: off while the reader turned character shortcuts off (WCAG 2.1.4). */
  readonly slash = input(true);
  /** What the reader typed, for the page to search the server with. */
  readonly queryChange = output<string>();

  protected readonly listId = `bt-palette-${next++}`;
  protected readonly query = signal('');
  protected readonly active = signal(0);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');
  private readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');

  private readonly shown = computed(() => {
    const words = this.query().trim().toLowerCase();
    return this.entries().filter((entry) => entry.matched || !words || `${entry.label} ${entry.hint ?? ''} ${entry.keywords ?? ''}`.toLowerCase().includes(words));
  });
  protected readonly groups = computed(() => {
    const byGroup = new Map<string, PaletteEntry[]>();
    for (const entry of this.shown()) byGroup.set(entry.group, [...(byGroup.get(entry.group) ?? []), entry]);
    return [...byGroup.entries()]
      .sort(([a], [b]) => rank(a) - rank(b))
      .map(([name, entries]) => ({name, entries}));
  });
  protected readonly flat = computed(() => this.groups().flatMap((group) => group.entries));
  protected readonly activeEntry = computed(() => this.flat()[this.active()] ?? null);
  protected readonly activeId = computed(() => {
    const entry = this.activeEntry();
    return entry ? this.optionId(entry) : null;
  });

  constructor() {
    effect(() => {
      this.flat();
      this.active.set(0);
    });
  }

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  open(): void {
    const dialog = this.dialog().nativeElement;
    if (dialog.open) return;
    dialog.showModal();
    this.field().nativeElement.focus();
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  protected optionId(entry: PaletteEntry): string {
    return `${this.listId}-${entry.id}`;
  }

  protected onInput(event: Event): void {
    const value = (event.target as HTMLInputElement).value;
    this.query.set(value);
    this.queryChange.emit(value);
  }

  protected onKeydown(event: KeyboardEvent): void {
    const count = this.flat().length;
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        if (count) this.active.set((this.active() + 1) % count);
        break;
      case 'ArrowUp':
        event.preventDefault();
        if (count) this.active.set((this.active() - 1 + count) % count);
        break;
      case 'Enter': {
        event.preventDefault();
        const entry = this.activeEntry();
        if (entry) this.choose(entry);
        break;
      }
    }
    queueMicrotask(() => this.dialog().nativeElement.querySelector(`[aria-selected="true"]`)?.scrollIntoView({block: 'nearest'}));
  }

  protected choose(entry: PaletteEntry): void {
    this.close();
    entry.run();
  }

  protected onClose(): void {
    this.query.set('');
    this.queryChange.emit('');
  }

  protected onDocumentKey(event: KeyboardEvent): void {
    const typing = isTyping(event.target);
    const combo = (event.metaKey || event.ctrlKey) && !event.altKey && !event.shiftKey && event.key.toLowerCase() === 'k';
    const slash = this.slash() && event.key === '/' && !typing && !event.metaKey && !event.ctrlKey && !event.altKey;
    if (!combo && !slash) return;
    if (this.isOpen) {
      if (combo) {
        event.preventDefault();
        this.close();
      }
      return;
    }
    if (document.querySelector('dialog:modal')) return;
    event.preventDefault();
    this.open();
  }
}

function rank(group: string): number {
  const at = GROUPS.indexOf(group);
  return at < 0 ? GROUPS.length : at;
}

function isTyping(target: EventTarget | null): boolean {
  return target instanceof HTMLElement && (target.isContentEditable || target.matches('input, textarea, select'));
}
