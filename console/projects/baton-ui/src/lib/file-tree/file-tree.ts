import {Component, ElementRef, TemplateRef, afterRenderEffect, computed, contentChild, inject, input, model, output, signal} from '@angular/core';
import {NgTemplateOutlet} from '@angular/common';
import {Icon} from '../icon/icon';
import {count} from '../text/words';

export interface FileTreeNode {
  /** The node's repository path, unique in the tree. */
  readonly id: string;
  /** What the row shows: "api/", "users.py", "src/**\/*.sql". */
  readonly name: string;
  readonly kind: 'dir' | 'file' | 'pattern';
  /** Loaded children; undefined when the node has children that are not loaded yet. */
  readonly children?: readonly FileTreeNode[];
  readonly hasChildren: boolean;
  /** Children beyond those loaded, offered as "Show N more". */
  readonly more?: number;
  /** What screen readers hear after the name: "directory, 1 claim: exclusive, Ana Ruiz, until 10:52". */
  readonly description?: string;
}

interface Visible {
  readonly node: FileTreeNode | null;
  readonly id: string;
  readonly parent: string | null;
  readonly label: string;
  /** For the "Show N more" row: the directory it extends. */
  readonly moreOf?: string;
}

const MORE_PREFIX = '\u0000more:';

/**
 * A file tree in the ARIA tree pattern with a roving tabindex: Up and Down move, Right opens or enters, Left
 * closes or goes to the parent, Home and End, a letter jumps to the next name with it, Enter selects. A collapsed
 * node's children are not rendered. The row content after the name comes from the projected template.
 */
@Component({
  selector: 'bt-file-tree',
  imports: [Icon, NgTemplateOutlet],
  templateUrl: './file-tree.html',
  styleUrl: './file-tree.css',
})
export class FileTree {
  readonly nodes = input.required<readonly FileTreeNode[]>();
  readonly label = input.required<string>();
  readonly expanded = model<ReadonlySet<string>>(new Set());
  readonly selected = model<string | null>(null);
  readonly loadChildren = output<string>();
  readonly showMore = output<string>();
  readonly activate = output<string>();

  protected readonly rowTemplate = contentChild(TemplateRef<{$implicit: FileTreeNode}>);
  protected readonly focusedId = signal<string | null>(null);
  protected readonly morePrefix = MORE_PREFIX;
  private static instances = 0;
  private readonly instance = FileTree.instances++;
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
    const walk = (nodes: readonly FileTreeNode[], parent: string | null) => {
      for (const node of nodes) {
        rows.push({node, id: node.id, parent, label: node.name});
        if (node.hasChildren && expanded.has(node.id) && node.children) {
          walk(node.children, node.id);
          if (node.more) rows.push({node: null, id: MORE_PREFIX + node.id, parent: node.id, label: this.moreLabel(node), moreOf: node.id});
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

  /** A DOM id for a node: paths may hold spaces, which id references cannot. */
  protected domId(id: string): string {
    let found = this.domIds.get(id);
    if (!found) {
      found = `bt-tree-${this.instance}-${this.domIds.size}`;
      this.domIds.set(id, found);
    }
    return found;
  }

  protected moreLabel(node: FileTreeNode): string {
    return `Show ${count(node.more ?? 0, 'more', 'more')} in ${node.id.endsWith('/') ? node.id : node.id + '/'}`;
  }

  protected isExpanded(node: FileTreeNode): boolean {
    return this.expanded().has(node.id);
  }

  protected toggle(node: FileTreeNode): void {
    if (!node.hasChildren) return;
    const next = new Set(this.expanded());
    if (next.has(node.id)) next.delete(node.id);
    else {
      next.add(node.id);
      if (!node.children) this.loadChildren.emit(node.id);
    }
    this.expanded.set(next);
  }

  protected select(id: string): void {
    if (id.startsWith(MORE_PREFIX)) {
      this.showMore.emit(id.slice(MORE_PREFIX.length));
      return;
    }
    this.selected.set(id);
    this.activate.emit(id);
  }

  protected onRowClick(event: MouseEvent, row: {id: string; node: FileTreeNode | null}): void {
    event.stopPropagation();
    this.focusedId.set(row.id);
    if (row.node && (event.target as Element).closest('.twisty')) {
      this.toggle(row.node);
      return;
    }
    this.select(row.id);
  }

  protected onKeydown(event: KeyboardEvent): void {
    const target = (event.target as Element).closest<HTMLElement>('[role=treeitem]');
    // Each tree item handles its own keys; a parent item must not handle them again.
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

  /** Moves focus into the tree, to its tab stop (F6 from a pane beside it). */
  focusCurrent(): void {
    const id = this.tabStop();
    if (id) this.focusRow(id);
  }

  /** Moves focus to a row, as a keyboard reader does; the selection stays where it is. */
  focusRow(id: string): void {
    this.moveTo(this.visible().find((row) => row.id === id));
  }

  private moveTo(row: Visible | undefined): void {
    if (!row) return;
    this.focusedId.set(row.id);
    this.pendingFocus = true;
    // Focus at once when the row is already rendered; afterRenderEffect covers rows that render next.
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
