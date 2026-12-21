import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {FileTree, FileTreeNode} from './file-tree';

const tree: FileTreeNode[] = [
  {
    id: 'src',
    name: 'src/',
    kind: 'dir',
    hasChildren: true,
    children: [
      {
        id: 'src/api',
        name: 'api/',
        kind: 'dir',
        hasChildren: true,
        description: 'directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting',
        children: [
          {id: 'src/api/users.py', name: 'users.py', kind: 'file', hasChildren: false},
          {id: 'src/api/refunds.py', name: 'refunds.py', kind: 'file', hasChildren: false},
        ],
      },
      {id: 'src/billing', name: 'billing/', kind: 'dir', hasChildren: true},
    ],
  },
  {id: 'docs', name: 'docs/', kind: 'dir', hasChildren: true, more: 1840, children: [{id: 'docs/architecture.md', name: 'architecture.md', kind: 'file', hasChildren: false}]},
  {id: 'migrations', name: 'migrations/', kind: 'dir', hasChildren: true},
];

@Component({
  imports: [FileTree],
  template: `
    <bt-file-tree
      label="Paths in github.com/acme/payments"
      [nodes]="nodes()"
      [(expanded)]="expanded"
      [(selected)]="selected"
      (loadChildren)="loads.push($event)"
      (showMore)="mores.push($event)"
    >
      <ng-template let-node><span class="extra">{{ node.kind }}</span></ng-template>
    </bt-file-tree>
  `,
})
class Host {
  readonly nodes = signal(tree);
  readonly expanded = signal<ReadonlySet<string>>(new Set(['src', 'src/api']));
  readonly selected = signal<string | null>(null);
  readonly loads: string[] = [];
  readonly mores: string[] = [];
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const items = () => [...fixture.nativeElement.querySelectorAll('[role=treeitem]')] as HTMLElement[];
  const item = (id: string) => items().find((el) => el.dataset['id'] === id)!;
  return {fixture, items, item};
}

describe('FileTree', () => {
  it('renders expanded branches only, with levels, positions and one tab stop', async () => {
    const {fixture, items, item} = await render();
    expect(items().map((el) => el.dataset['id'])).toEqual(['src', 'src/api', 'src/api/users.py', 'src/api/refunds.py', 'src/billing', 'docs', 'migrations']);
    expect(item('src/api').getAttribute('aria-level')).toBe('2');
    expect(item('src/api').getAttribute('aria-expanded')).toBe('true');
    expect(item('docs').getAttribute('aria-expanded')).toBe('false');
    expect(item('src/api/users.py').hasAttribute('aria-expanded')).toBe(false);
    expect(items().filter((el) => el.tabIndex === 0)).toEqual([item('src')]);
    expect(visibleText(item('src/api/users.py').querySelector('.name'))).toBe('users.py');
    expect(visibleText(item('src/api/users.py').querySelector('.extra'))).toBe('file');
    // A tree item is named by its file name; its claims and its open branch are visible text too, so axe's
    // label-in-name heuristic cannot apply to the ARIA tree pattern. The name test below checks the name itself.
    await expectNoAxeViolations(fixture.nativeElement, {skip: ['label-content-name-mismatch']});
  });

  it('names each item by its name and describes its claims', async () => {
    const {item} = await render();
    const api = item('src/api');
    const name = document.getElementById(api.getAttribute('aria-labelledby')!);
    const description = document.getElementById(api.getAttribute('aria-describedby')!);
    expect(name?.textContent).toBe('api/');
    expect(description?.textContent).toBe('directory, 1 claim: exclusive, Ana Ruiz, until 10:52, 1 waiting');
  });

  it('moves with the arrow keys, Home and End, and opens and closes branches', async () => {
    const {fixture, item} = await render();
    item('src').focus();
    await userEvent.keyboard('{ArrowDown}');
    expect(document.activeElement).toBe(item('src/api'));
    await userEvent.keyboard('{ArrowLeft}');
    await fixture.whenStable();
    expect(item('src/api').getAttribute('aria-expanded')).toBe('false');
    expect(item('src/api/users.py')).toBeUndefined();
    await userEvent.keyboard('{ArrowLeft}');
    expect(document.activeElement).toBe(item('src'));
    await userEvent.keyboard('{End}');
    expect(document.activeElement).toBe(item('migrations'));
    await userEvent.keyboard('{Home}');
    expect(document.activeElement).toBe(item('src'));
  });

  it('asks for the children of a branch opened for the first time, and enters a loaded branch with Right', async () => {
    const {fixture, item} = await render();
    item('migrations').focus();
    await userEvent.keyboard('{ArrowRight}');
    await fixture.whenStable();
    expect(fixture.componentInstance.loads).toEqual(['migrations']);
    expect(item('migrations').getAttribute('aria-expanded')).toBe('true');
    item('src').focus();
    await userEvent.keyboard('{ArrowRight}');
    expect(document.activeElement).toBe(item('src/api'));
  });

  it('jumps to the next name that starts with the letter typed', async () => {
    const {item} = await render();
    item('src').focus();
    await userEvent.keyboard('r');
    expect(document.activeElement).toBe(item('src/api/refunds.py'));
    await userEvent.keyboard('d');
    expect(document.activeElement).toBe(item('docs'));
  });

  it('takes focus back to its tab stop, the selected row, from outside', async () => {
    const fixture = TestBed.createComponent(Host);
    fixture.componentInstance.selected.set('src/api');
    await fixture.whenStable();
    (document.activeElement as HTMLElement | null)?.blur();
    fixture.debugElement.query((debug) => debug.componentInstance instanceof FileTree).componentInstance.focusCurrent();
    expect((document.activeElement as HTMLElement).dataset['id']).toBe('src/api');
  });

  it('selects with Enter without moving focus, and offers the rest of a long directory', async () => {
    const {fixture, item} = await render();
    item('src/api').focus();
    await userEvent.keyboard('{Enter}');
    await fixture.whenStable();
    expect(fixture.componentInstance.selected()).toBe('src/api');
    expect(item('src/api').getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(item('src/api'));
    fixture.componentInstance.expanded.set(new Set(['docs']));
    await fixture.whenStable();
    const more = fixture.nativeElement.querySelector('.more') as HTMLElement;
    expect(visibleText(more)).toBe('Show 1,840 more in docs/');
    more.focus();
    await userEvent.keyboard('{Enter}');
    expect(fixture.componentInstance.mores).toEqual(['docs']);
  });
});
