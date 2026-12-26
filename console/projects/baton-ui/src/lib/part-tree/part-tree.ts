import {Component, ElementRef, TemplateRef, afterRenderEffect, computed, contentChild, inject, input, model, output, signal} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import type {IconName} from '../../brand/icons';
import {Icon} from '../icon/icon';
import {count} from '../text/words';

/** One part of a source as the claims map shows it: a document and its sections, a dataset and its tables, a path. */
export interface PartNode {
  /** Unique in the tree. */
  readonly id: string;
  /** As a person names it: "3 Fees by country", "sales.orders", "api/". */
  readonly name: string;
  /** The file a part belongs to, shown before it as "EU fee report.docx ›", on its own line on phones. */
  readonly within?: string | null;
  /** The name screen readers and voice control hear: the visible text, then the kind, "EU fee report.docx › 2 Market size, section". */
  readonly spoken?: string | null;
  /** A key people type or copy (a path, a table, a question), drawn in monospace. */
  readonly key?: boolean;
  /** The part's kind icon, after the twisty. */
  readonly icon?: IconName | null;
  /** A word after the name, such as "pattern". */
  readonly tag?: string | null;
  /** How the part links to its parent, before it: "used", "cites", "made in" (the trace). */
  readonly lead?: string | null;
  /** The kind of record before the name: "Work item", "Commit" (the trace's start). */
  readonly type?: string | null;
  /** The name in body type rather than strong, for long labels such as "DE fees, by Ana Ruiz · Claude". */
  readonly plain?: boolean;
  /** The name in muted text: what stands in for a record the reader cannot see. */
  readonly quiet?: boolean;
  readonly hasChildren: boolean;
  /** Loaded children; undefined while a part's children are not loaded yet. */
  readonly children?: readonly PartNode[];
  /** Children beyond those loaded, offered as "Show N more". */
  readonly more?: number;
  /** What screen readers hear after the name: "section of EU fee report.docx: exclusive, Lea Park". */
  readonly description?: string;
}

interface Visible {
  readonly node: PartNode | null;
  readonly id: string;
  readonly parent: string | null;
  readonly label: string;
}

const MORE_PREFIX = '\u0000more:';

/**
 * The parts of one source as an ARIA tree on the system's tree (DESIGN.md; the claims map): each part one row of
 * three columns, the part (twisty, kind icon, its name), the projected cell and last change. A roving tabindex: Up
 * and Down move, Right opens or enters, Left closes or goes to the parent, Home and End, a letter jumps to the next
 * name with it, Enter and Space activate. A closed part's children are not rendered. The projected template draws
 * the row's `.cell` and `.end`.
 */
@Component({
  selector: 'bt-part-tree',
  imports: [Icon, NgTemplateOutlet],
  template: `
    <ul role="tree" class="tree" [attr.aria-label]="label()" [style.--cols]="cols()">
      <ng-container *ngTemplateOutlet="level; context: {$implicit: nodes(), depth: 1}" />
    </ul>

    <ng-template #level let-nodes let-depth="depth">
      @for (node of nodes; track node.id; let i = $index; let total = $count) {
        <li
          role="treeitem"
          [attr.data-id]="node.id"
          [style.--depth]="depth - 1"
          [attr.aria-level]="depth"
          [attr.aria-setsize]="total"
          [attr.aria-posinset]="i + 1"
          [attr.aria-expanded]="node.hasChildren ? isExpanded(node) : null"
          [attr.aria-selected]="selected() === node.id"
          [attr.aria-labelledby]="node.spoken ? null : domId(node.id) + '-n'"
          [attr.aria-label]="node.spoken ?? null"
          [attr.aria-describedby]="node.description ? domId(node.id) + '-d' : null"
          [tabindex]="tabStop() === node.id ? 0 : -1"
          (focus)="focusedId.set(node.id)"
          (click)="onRowClick($event, node.id, node)"
          (keydown)="onKeydown($event)"
        >
          <div class="node">
            <span class="name">
              @if (node.hasChildren) {
                <bt-icon class="twisty" name="chevron-down" [size]="16" />
              } @else {
                <span class="leaf" aria-hidden="true"></span>
              }
              @if (node.lead) {
                <span class="rel">{{ node.lead }}</span>
              }
              @if (node.icon) {
                <bt-icon [name]="node.icon" />
              }
              @if (node.type) {
                <span class="type">{{ node.type }}</span>
              }
              <!-- A part's document is cut first, never the part: "EU fee re… › 3 Fees by country". -->
              <span class="trunc" [class.split]="!!node.within" [class.key]="node.key" [class.plain]="node.plain" [class.quiet]="node.quiet" [id]="domId(node.id) + '-n'" dir="auto"
                >@if (node.within) {<span class="within"><span class="doc trunc">{{ node.within }}</span><span class="sep" aria-hidden="true"> › </span></span><span class="part trunc">{{ node.name }}</span>} @else {{{ node.name }}}</span
              >
              @if (node.tag) {
                <span class="chip neutral">{{ node.tag }}</span>
              }
            </span>
            @if (rowTemplate(); as row) {
              <ng-container *ngTemplateOutlet="row; context: {$implicit: node}" />
            }
            @if (node.description) {
              <span class="vh" [id]="domId(node.id) + '-d'">{{ node.description }}</span>
            }
          </div>
          @if (node.hasChildren && isExpanded(node)) {
            <ul role="group">
              @if (node.children) {
                <ng-container *ngTemplateOutlet="level; context: {$implicit: node.children, depth: depth + 1}" />
                @if (node.more) {
                  <li
                    role="treeitem"
                    [attr.data-id]="morePrefix + node.id"
                    [style.--depth]="depth"
                    [attr.aria-level]="depth + 1"
                    aria-selected="false"
                    [tabindex]="tabStop() === morePrefix + node.id ? 0 : -1"
                    (focus)="focusedId.set(morePrefix + node.id)"
                    (click)="onRowClick($event, morePrefix + node.id, null)"
                    (keydown)="onKeydown($event)"
                  >
                    <div class="node"><span class="name"><span class="leaf" aria-hidden="true"></span><span class="trunc more">{{ moreLabel(node) }}</span></span></div>
                  </li>
                }
              } @else {
                <li role="treeitem" aria-disabled="true" aria-selected="false" [style.--depth]="depth" [attr.aria-level]="depth + 1" tabindex="-1">
                  <div class="node"><span class="name"><span class="leaf" aria-hidden="true"></span><span class="trunc quiet">Loading…</span></span></div>
                </li>
              }
            </ul>
          }
        </li>
      }
    </ng-template>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }
    .tree .name > .trunc.key {
      font: var(--type-code);
    }
    .tree .name > .trunc.plain {
      font: var(--type-body);
    }
    .tree .rel {
      flex: none;
      min-width: 5.5rem;
      font: var(--type-caption);
      color: var(--muted);
    }
    .tree .type {
      flex: none;
      font: var(--type-label);
      color: var(--muted);
    }
    @media (max-width: 759px) {
      .tree .rel {
        min-width: 0;
      }
    }
    @media (min-width: 760px) {
      .tree .name > .trunc.split {
        display: flex;
        min-width: 0;
      }
      /* The document shrinks long before the part does, so the part stays whole while it fits; each is a cut text (.trunc),
         which the console's tooltip shows whole on hover and when the row has focus. */
      .tree .trunc.split > .within {
        display: flex;
        flex: 0 1000 auto;
        min-width: 0;
      }
      .tree .trunc.split .doc,
      .tree .trunc.split > .part {
        min-width: 0;
        overflow: hidden;
        text-overflow: ellipsis;
        white-space: nowrap;
      }
      .tree .trunc.split .sep {
        flex: none;
        white-space: pre;
      }
      .tree .trunc.split > .part {
        flex: 0 1 auto;
      }
    }
    .tree .name > .trunc.more {
      color: var(--link);
      text-decoration: underline;
      text-underline-offset: 3px;
    }
    .tree .name > .trunc.quiet {
      font: var(--type-body);
      color: var(--muted);
    }
  `,
})
export class PartTree {
  readonly nodes = input.required<readonly PartNode[]>();
  /** The tree's name, the source it shows: "Pricing". */
  readonly label = input.required<string>();
  /** The three columns' template, when a screen needs other widths than the system's tree. */
  readonly cols = input<string | null>(null);
  readonly expanded = model<ReadonlySet<string>>(new Set());
  readonly selected = model<string | null>(null);
  readonly loadChildren = output<string>();
  readonly showMore = output<string>();
  readonly activate = output<string>();

  protected readonly rowTemplate = contentChild(TemplateRef<{$implicit: PartNode}>);
  protected readonly focusedId = signal<string | null>(null);
  protected readonly morePrefix = MORE_PREFIX;
  private static instances = 0;
  private readonly instance = PartTree.instances++;
  private readonly domIds = new Map<string, string>();
  private readonly element: HTMLElement = inject<ElementRef<HTMLElement>>(ElementRef).nativeElement;
  private pendingFocus = false;

  constructor() {
    afterRenderEffect(() => {
      const id = this.focusedId();
      if (!this.pendingFocus || !id) return;
      this.pendingFocus = false;
      this.itemElement(id)?.focus();
    });
  }

  /** Every row a reader can reach now, in reading order. */
  protected readonly visible = computed<readonly Visible[]>(() => {
    const rows: Visible[] = [];
    const expanded = this.expanded();
    const walk = (nodes: readonly PartNode[], parent: string | null) => {
      for (const node of nodes) {
        rows.push({node, id: node.id, parent, label: node.name});
        if (node.hasChildren && expanded.has(node.id) && node.children) {
          walk(node.children, node.id);
          if (node.more) rows.push({node: null, id: MORE_PREFIX + node.id, parent: node.id, label: this.moreLabel(node)});
        }
      }
    };
    walk(this.nodes(), null);
    return rows;
  });

  /** The row that takes Tab: the focused one, the selected one, or the first. */
  protected readonly tabStop = computed(() => {
    const ids = new Set(this.visible().map((row) => row.id));
    const focused = this.focusedId();
    if (focused && ids.has(focused)) return focused;
    const selected = this.selected();
    if (selected && ids.has(selected)) return selected;
    return this.visible()[0]?.id ?? null;
  });

  /** A DOM id for a part: names hold spaces, which id references cannot. */
  protected domId(id: string): string {
    let found = this.domIds.get(id);
    if (!found) {
      found = `bt-part-${this.instance}-${this.domIds.size}`;
      this.domIds.set(id, found);
    }
    return found;
  }

  protected moreLabel(node: PartNode): string {
    return `Show ${count(node.more ?? 0, 'more', 'more')} in ${node.name}`;
  }

  protected isExpanded(node: PartNode): boolean {
    return this.expanded().has(node.id);
  }

  protected toggle(node: PartNode): void {
    if (!node.hasChildren) return;
    const next = new Set(this.expanded());
    if (next.has(node.id)) next.delete(node.id);
    else {
      next.add(node.id);
      if (!node.children) this.loadChildren.emit(node.id);
    }
    this.expanded.set(next);
  }

  private select(id: string): void {
    if (id.startsWith(MORE_PREFIX)) {
      this.showMore.emit(id.slice(MORE_PREFIX.length));
      return;
    }
    this.selected.set(id);
    this.activate.emit(id);
  }

  protected onRowClick(event: MouseEvent, id: string, node: PartNode | null): void {
    event.stopPropagation();
    this.focusedId.set(id);
    if (node && (event.target as Element).closest('.twisty')) {
      this.toggle(node);
      return;
    }
    this.select(id);
  }

  protected onKeydown(event: KeyboardEvent): void {
    const target = (event.target as Element).closest<HTMLElement>('[role=treeitem]');
    // Each part handles its own keys; its parent must not handle them again.
    if (target !== event.currentTarget) return;
    if (!target || event.altKey || event.ctrlKey || event.metaKey) return;
    const rows = this.visible();
    const index = rows.findIndex((row) => row.id === target.dataset['id']);
    if (index < 0) return;
    const row = rows[index];
    const node = row.node;
    switch (event.key) {
      case 'ArrowDown':
        this.moveTo(rows[index + 1]);
        break;
      case 'ArrowUp':
        this.moveTo(rows[index - 1]);
        break;
      case 'Home':
        this.moveTo(rows[0]);
        break;
      case 'End':
        this.moveTo(rows[rows.length - 1]);
        break;
      case 'ArrowRight':
        if (node?.hasChildren && !this.isExpanded(node)) this.toggle(node);
        else if (node?.hasChildren) this.moveTo(rows[index + 1]?.parent === node.id ? rows[index + 1] : undefined);
        break;
      case 'ArrowLeft':
        if (node?.hasChildren && this.isExpanded(node)) this.toggle(node);
        else this.moveTo(rows.find((candidate) => candidate.id === row.parent));
        break;
      case 'Enter':
      case ' ':
        this.select(row.id);
        break;
      default:
        if (event.key.length === 1 && /\S/.test(event.key)) {
          const letter = event.key.toLowerCase();
          const after = [...rows.slice(index + 1), ...rows.slice(0, index)];
          this.moveTo(after.find((candidate) => candidate.node && candidate.label.toLowerCase().startsWith(letter)));
          break;
        }
        return;
    }
    event.preventDefault();
  }

  /** Moves focus into the tree, to its tab stop (F6 from the sheet beside it). */
  focusCurrent(): boolean {
    const id = this.tabStop();
    if (!id) return false;
    this.focusRow(id);
    return true;
  }

  /** Whether focus is inside this tree. */
  hasFocus(): boolean {
    return this.element.contains(document.activeElement);
  }

  /** Whether a part is in this tree's open rows. */
  shows(id: string): boolean {
    return this.visible().some((row) => row.id === id);
  }

  /** Moves focus to a part, as a keyboard reader does; the selection stays where it is. */
  focusRow(id: string): void {
    this.moveTo(this.visible().find((row) => row.id === id));
  }

  private moveTo(row: Visible | undefined): void {
    if (!row) return;
    this.focusedId.set(row.id);
    this.pendingFocus = true;
    // Focus at once when the row is rendered already; afterRenderEffect covers rows that render next.
    const element = this.itemElement(row.id);
    if (element) {
      this.pendingFocus = false;
      element.focus();
    }
  }

  private itemElement(id: string): HTMLElement | null {
    for (const element of this.element.querySelectorAll<HTMLElement>('[role=treeitem]')) {
      if (element.dataset['id'] === id) return element;
    }
    return null;
  }
}
