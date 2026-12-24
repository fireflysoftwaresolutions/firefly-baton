import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Tips} from '../tooltip/tooltip';
import {PartTree, type PartNode} from './part-tree';

const parts: PartNode[] = [
  {
    id: 'src_pricing:EU fee report.docx',
    name: 'EU fee report.docx',
    icon: 'file-type',
    hasChildren: true,
    children: [
      {id: 'src_pricing:EU fee report.docx#2 Market size', name: '2 Market size', hasChildren: false, description: '2 Market size, section of EU fee report.docx: exclusive, Lea Park'},
      {id: 'src_pricing:EU fee report.docx#3 Fees by country', name: '3 Fees by country', hasChildren: false},
    ],
  },
  {id: 'src_pricing:Pricing deck.pptx', name: 'Pricing deck.pptx', icon: 'presentation', hasChildren: true},
  {id: 'src_orders:sales.orders', name: 'sales.orders', key: true, icon: 'sheet', hasChildren: true, more: 1840, children: [{id: 'src_orders:sales.orders#region=EU', name: 'region=EU', key: true, hasChildren: false}]},
];

@Component({
  imports: [PartTree],
  template: `
    <bt-part-tree label="Pricing" [nodes]="nodes()" [(expanded)]="expanded" [(selected)]="selected" (activate)="activated.push($event)" (loadChildren)="loads.push($event)" (showMore)="mores.push($event)">
      <ng-template let-node><span class="cell extra">{{ node.name.length }} letters</span><span class="end">10:41</span></ng-template>
    </bt-part-tree>
  `,
})
class Host {
  readonly nodes = signal(parts);
  readonly expanded = signal<ReadonlySet<string>>(new Set(['src_pricing:EU fee report.docx', 'src_orders:sales.orders']));
  readonly selected = signal<string | null>(null);
  readonly activated: string[] = [];
  readonly loads: string[] = [];
  readonly mores: string[] = [];
}

async function render() {
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const items = () => [...fixture.nativeElement.querySelectorAll('[role=treeitem]')] as HTMLElement[];
  const item = (id: string) => items().find((element) => element.dataset['id'] === id)!;
  const press = async (key: string) => {
    document.activeElement!.dispatchEvent(new KeyboardEvent('keydown', {key, bubbles: true, cancelable: true}));
    await fixture.whenStable();
  };
  return {fixture, items, item, press, host: fixture.componentInstance};
}

@Component({
  imports: [PartTree],
  template: `<bt-part-tree label="EU fee report and what it is built on" [nodes]="nodes" [expanded]="open" />`,
})
class TraceHost {
  readonly nodes: PartNode[] = [
    {
      id: 't0',
      name: 'EU fee report',
      type: 'Work item',
      icon: 'list-checks',
      hasChildren: true,
      children: [
        {id: 't1', name: 'DE fees, by Ana Ruiz · Claude', lead: 'used', icon: 'text-quote', plain: true, hasChildren: false},
        {id: 't2', name: '1 record in a project you cannot see', lead: 'used', quiet: true, hasChildren: false},
      ],
    },
  ];
  readonly open = new Set(['t0']);
}

@Component({
  imports: [PartTree],
  template: `<div style="width: 640px"><bt-part-tree label="In use" [nodes]="nodes"><ng-template let-node><span class="cell">Lea Park</span><span class="end">10:41</span></ng-template></bt-part-tree></div>`,
})
class NarrowHost {
  readonly nodes: PartNode[] = [
    {id: 'a', name: '2 Market size', within: 'EU fee report.docx', hasChildren: false},
    {id: 'b', name: '3 Fees by country', within: 'EU fee report.docx', hasChildren: false},
  ];
}

describe('PartTree', () => {
  it('cuts the document a part belongs to, never the part, when a row is narrow', async () => {
    const fixture = TestBed.createComponent(NarrowHost);
    await fixture.whenStable();
    const rows = [...fixture.nativeElement.querySelectorAll('[role=treeitem] .name > .trunc')] as HTMLElement[];
    expect(rows.map((row) => visibleText(row))).toEqual(['EU fee report.docx › 2 Market size', 'EU fee report.docx › 3 Fees by country']);
    for (const row of rows) {
      const part = row.querySelector('.part') as HTMLElement;
      const document = row.querySelector('.within .doc') as HTMLElement;
      // The part shows whole; the document's name gives way first.
      expect(part.scrollWidth).toBeLessThanOrEqual(part.clientWidth);
      expect(document.scrollWidth).toBeGreaterThan(document.clientWidth);
      expect(getComputedStyle(document).textOverflow).toBe('ellipsis');
    }
  });

  it('shows a cut document name whole in the tooltip on hover and when its row has focus', async () => {
    const fixture = TestBed.createComponent(NarrowHost);
    await fixture.whenStable();
    const tips = TestBed.inject(Tips);
    tips.watch();
    const row = fixture.nativeElement.querySelector('[role=treeitem]') as HTMLElement;
    const document = row.querySelector('.within .doc') as HTMLElement;
    expect(document.scrollWidth).toBeGreaterThan(document.clientWidth);
    document.dispatchEvent(new PointerEvent('pointerover', {bubbles: true}));
    expect(tips.current()).toBe('EU fee report.docx');
    tips.hide();
    row.focus();
    await new Promise((resolve) => setTimeout(resolve));
    expect(tips.current()).toBe('EU fee report.docx');
    tips.hide();
  });

  it('puts the link before a part, the kind of record before the start, and quiets what the reader cannot see', async () => {
    const fixture = TestBed.createComponent(TraceHost);
    await fixture.whenStable();
    const item = (id: string) => fixture.nativeElement.querySelector(`[data-id="${id}"]`) as HTMLElement;
    expect(visibleText(item('t0').querySelector(':scope > .node .type'))).toBe('Work item');
    expect(item('t0').querySelector(':scope > .node .rel')).toBeNull();
    expect(visibleText(item('t1').querySelector('.rel'))).toBe('used');
    const finding = item('t1').querySelector('.name > .trunc') as HTMLElement;
    expect(getComputedStyle(finding).fontWeight).toBe('400');
    expect(getComputedStyle(item('t0').querySelector(':scope > .node .name > .trunc')!).fontWeight).toBe('600');
    expect(item('t2').querySelector('.name > .trunc')!.classList.contains('quiet')).toBe(true);
    await expectNoAxeViolations(fixture.nativeElement, {skip: ['label-content-name-mismatch']});
  });

  it('draws open parts only, a row of three columns each, with its level, depth and one tab stop', async () => {
    const {fixture, items, item} = await render();
    expect(items().map((element) => element.dataset['id'])).toEqual([
      'src_pricing:EU fee report.docx',
      'src_pricing:EU fee report.docx#2 Market size',
      'src_pricing:EU fee report.docx#3 Fees by country',
      'src_pricing:Pricing deck.pptx',
      'src_orders:sales.orders',
      'src_orders:sales.orders#region=EU',
      '\u0000more:src_orders:sales.orders',
    ]);
    const section = item('src_pricing:EU fee report.docx#2 Market size');
    expect(section.getAttribute('aria-level')).toBe('2');
    expect(section.style.getPropertyValue('--depth')).toBe('1');
    // The node is the system's three columns: the part, the projected cell, and its last change.
    expect([...section.querySelector('.node')!.children].filter((child) => !child.classList.contains('vh')).map((child) => child.className.split(' ')[0])).toEqual(['name', 'cell', 'end']);
    expect(visibleText(section.querySelector('.extra'))).toBe('13 letters');
    expect(item('src_pricing:EU fee report.docx').getAttribute('aria-expanded')).toBe('true');
    expect(item('src_pricing:Pricing deck.pptx').getAttribute('aria-expanded')).toBe('false');
    expect(section.hasAttribute('aria-expanded')).toBe(false);
    expect(items().filter((element) => element.tabIndex === 0)).toEqual([item('src_pricing:EU fee report.docx')]);
    await expectNoAxeViolations(fixture.nativeElement, {skip: ['label-content-name-mismatch']});
  });

  it('names a part as a person names it and draws only keys in monospace', async () => {
    const {item} = await render();
    const report = item('src_pricing:EU fee report.docx');
    const table = item('src_orders:sales.orders');
    expect(report.querySelector('.name .trunc')!.classList.contains('key')).toBe(false);
    expect(table.querySelector('.name .trunc')!.classList.contains('key')).toBe(true);
    expect(getComputedStyle(report.querySelector('.name .trunc')!).fontFamily).not.toMatch(/mono/i);
    expect(getComputedStyle(table.querySelector('.name .trunc')!).fontFamily).toMatch(/mono/i);
    const section = item('src_pricing:EU fee report.docx#2 Market size');
    expect(document.getElementById(section.getAttribute('aria-labelledby')!)!.textContent).toBe('2 Market size');
    expect(document.getElementById(section.getAttribute('aria-describedby')!)!.textContent).toBe('2 Market size, section of EU fee report.docx: exclusive, Lea Park');
  });

  it('moves with the arrows, opens and closes with Right and Left, jumps by letter, and activates with Enter', async () => {
    const {item, press, host} = await render();
    item('src_pricing:EU fee report.docx').focus();
    await press('ArrowDown');
    expect(document.activeElement).toBe(item('src_pricing:EU fee report.docx#2 Market size'));
    await press('ArrowLeft');
    expect(document.activeElement).toBe(item('src_pricing:EU fee report.docx'));
    await press('ArrowLeft');
    expect(host.expanded().has('src_pricing:EU fee report.docx')).toBe(false);
    await press('s');
    expect(document.activeElement).toBe(item('src_orders:sales.orders'));
    await press('Enter');
    expect(host.activated).toEqual(['src_orders:sales.orders']);
    expect(host.selected()).toBe('src_orders:sales.orders');
    expect(item('src_orders:sales.orders').getAttribute('aria-selected')).toBe('true');
  });

  it('asks for the children it has not got yet, and for more of a long part', async () => {
    const {item, press, host} = await render();
    item('src_pricing:Pricing deck.pptx').focus();
    await press('ArrowRight');
    expect(host.loads).toEqual(['src_pricing:Pricing deck.pptx']);
    expect(visibleText(item('src_pricing:Pricing deck.pptx').querySelector('[role=group]'))).toBe('Loading…');
    const more = item('\u0000more:src_orders:sales.orders');
    expect(visibleText(more)).toBe('Show 1,840 more in sales.orders');
    more.focus();
    await press('Enter');
    expect(host.mores).toEqual(['src_orders:sales.orders']);
    expect(host.activated).toEqual([]);
  });
});
