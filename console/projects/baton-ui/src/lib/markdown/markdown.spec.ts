import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {expectNoAxeViolations, visibleText} from '../../../testing';
import {Markdown} from './markdown';
import {parseMarkdown} from './markdown-ast';

@Component({imports: [Markdown], template: `<bt-markdown [source]="source()" [traceHref]="href" />`})
class Host {
  readonly source = signal('');
  readonly href = (anchor: string) => `/trace?from=plan:P-ii8hmdz02jjq%23${anchor}`;
}

async function render(source: string) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.source.set(source);
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('Markdown', () => {
  it('maps the document headings under the page title and gives them ids', () => {
    const blocks = parseMarkdown('# Refunds\n\n## Requirements');
    expect(blocks.map((b) => (b.kind === 'heading' ? [b.level, b.id] : b.kind))).toEqual([[2, 'refunds'], [3, 'requirements']]);
  });

  it('renders raw HTML, scripts and unsafe links as text, never as elements', async () => {
    const element = await render('Hello <img src=x onerror="alert(1)"> and <script>alert(2)</script>\n\n[click](javascript:alert(3)) [mail](mailto:a@b.example) [ok](https://docs.example/a)');
    expect(element.querySelector('img, script')).toBeNull();
    expect(visibleText(element)).toContain('<img src=x onerror="alert(1)">');
    const links = [...element.querySelectorAll('a')];
    expect(links.map((a) => a.getAttribute('href'))).toEqual(['https://docs.example/a']);
    expect(visibleText(element)).toContain('click (javascript:alert(3))');
    expect(visibleText(element)).toContain('mail (mailto:a@b.example)');
    expect(links[0].rel).toBe('noopener noreferrer');
    expect(visibleText(links[0])).toBe('ok (https://docs.example/a)');
  });

  it('never lets an event handler or an active element from the text reach the DOM', async () => {
    const element = await render(
      '<a href="#" onclick="alert(4)">x</a> <svg onload="alert(5)"></svg> <iframe src="https://evil.example"></iframe> <style>*{}</style>\n\n' +
        '[t](https://docs.example/b "x\\" onmouseover=\\"alert(6)") ![p](https://evil.example/p.png)\n\n```html\n<script>alert(7)</script>\n```',
    );
    const elements = [...element.querySelectorAll('*')];
    expect(elements.filter((one) => /^(script|svg|iframe|style|object|embed|img)$/i.test(one.tagName) && !one.closest('bt-icon'))).toEqual([]);
    expect(elements.flatMap((one) => [...one.attributes].map((attribute) => attribute.name)).filter((name) => name.startsWith('on'))).toEqual([]);
    expect(element.querySelector('a[href="#"]')).toBeNull();
    expect(visibleText(element)).toContain('<script>alert(7)</script>');
  });

  it('anchors requirement ids and links them to the trace', async () => {
    const element = await render('## Requirements\n\n- R4.3 Refunds keep the original currency\n- AC-12 Retries are idempotent');
    const item = element.querySelector('li#R4\\.3')!;
    expect(item).not.toBeNull();
    const trace = item.querySelector('a.trace') as HTMLAnchorElement;
    expect(trace.textContent).toBe('Trace R4.3');
    expect(trace.getAttribute('href')).toBe('/trace?from=plan:P-ii8hmdz02jjq%23R4.3');
    expect(element.querySelector('li#AC-12')).not.toBeNull();
    expect(item.querySelectorAll('a.trace').length).toBe(1);
  });

  it('anchors a table row whose first cell is exactly a requirement id, plain or bold, and links it to the trace (AC-103)', async () => {
    const element = await render(
      [
        '## Requirements',
        '',
        '| R0 | Requirement | Priority |',
        '| --- | --- | --- |',
        '| R1 | Two current sources per country | Must |',
        '| **AC-12** | Retries are idempotent | Must |',
        '| R2.1 | | One fee per country |',
        '| `R3` | An id in backticks | Could |',
        '| *R4* | An id in italics | Could |',
        '| R5 and R6 | More than the id | Could |',
        '| R12345 | Five digits | Could |',
        '| Note | R7 in another cell | Could |',
        '',
        '> | Id | Quoted |',
        '> | --- | --- |',
        '> | R8 | A table in a quote |',
      ].join('\n'),
    );
    expect(element.querySelector('thead [id]')).toBeNull();
    expect([...element.querySelectorAll('tbody tr')].map((row) => row.id)).toEqual(['R1', 'AC-12', 'R2.1', '', '', '', '', '', '']);
    const trace = element.querySelector('tr#R1 > td:first-child a.trace') as HTMLAnchorElement;
    expect(trace.textContent).toBe('Trace R1');
    expect(trace.getAttribute('href')).toBe('/trace?from=plan:P-ii8hmdz02jjq%23R1');
    expect(element.querySelectorAll('tr a.trace').length).toBe(3);
  });

  it('anchors a row of a table inside a list item when the table sits under four columns and outside a quote, as the server reads it', async () => {
    // The same text as the server's plan anchors test.
    const element = await render(
      [
        '- Requirements',
        '  | ID | Requirement |',
        '  | --- | --- |',
        '  | R4 | Refund in the original currency |',
        '    | R7 | Four columns in: the table ends |',
        '  | R8 | After its end |',
        '- Fees',
        '  - Per country',
        '    | ID | Fee |',
        '    | --- | --- |',
        '    | R5 | Four columns in |',
        '- Notes',
        '  > | ID | Note |',
        '  > | --- | --- |',
        '  > | R6 | A table in a quote |',
        '- Shifted',
        '    | ID | Note |',
        '    | --- | --- |',
        '  | R10 | Under a header four columns in |',
        '-\tTabbed',
        '    | ID | Step |',
        '    | --- | --- |',
        '    | R9 | A tab after the bullet |',
      ].join('\n'),
    );
    expect([...element.querySelectorAll('tbody tr')].map((row) => row.id)).toEqual(['R4', '', '', '', '', '', '']);
    const trace = element.querySelector('tr#R4 > td:first-child a.trace') as HTMLAnchorElement;
    expect(trace.getAttribute('href')).toBe('/trace?from=plan:P-ii8hmdz02jjq%23R4');
  });

  it('names a table region by the heading above it and lets long cells wrap', async () => {
    const element = await render('## Currencies\n\n| Currency | Rounding |\n|---|---|\n| JPY | half up, in the original currency, never converted for display, whatever the merchant settles in |');
    const box = element.querySelector('.wide') as HTMLElement;
    expect(box.getAttribute('aria-label')).toBe('Currencies table');
    expect(element.querySelector('caption')?.textContent).toBe('Currencies table');
    const cell = element.querySelectorAll('td .cell')[1] as HTMLElement;
    expect(cell.getBoundingClientRect().width).toBeLessThanOrEqual(18 * 16 + 1);
    expect(cell.getBoundingClientRect().height).toBeGreaterThan(30);
  });

  it('shows task lists as done and not done, with the words for screen readers', async () => {
    const element = await render('- [x] Refund amounts keep the original currency\n- [ ] Webhook retries are idempotent');
    const items = [...element.querySelectorAll('li')];
    expect(items.map((li) => li.querySelector('.vh')?.textContent)).toEqual(['Done:', 'Not done:']);
    expect(element.querySelector('input')).toBeNull();
  });

  it('lets tables and code run wider than the reading measure in their own scrolling box', async () => {
    const element = await render('Intro\n\n| A | B | C | D | E | F | G |\n|---|---|---|---|---|---|---|\n| 1 | 2 | 3 | 4 | 5 | 6 | 7 |\n\n```ts\nconst x = 1;\n```');
    const boxes = [...element.querySelectorAll('.wide')] as HTMLElement[];
    expect(boxes.length).toBe(2);
    expect(boxes.every((box) => box.tabIndex === 0 && getComputedStyle(box).overflowX === 'auto')).toBe(true);
    const readingMax = getComputedStyle(document.documentElement).getPropertyValue('--layout-reading-max').trim();
    expect(readingMax).toMatch(/^\d+px$/);
    expect(getComputedStyle(element.querySelector('p')!).maxWidth).toBe(readingMax);
    expect(element.querySelector('pre code')?.textContent).toBe('const x = 1;');
    expect(boxes.map((box) => box.getAttribute('aria-label'))).toEqual(['Table', 'Code block, ts']);
    await expectNoAxeViolations(element);
  });

  it('keeps table words whole and lets a wide table scroll in its box instead of squeezing it', async () => {
    const element = await render(
      '| Currency | Refund window | Payments | Rounding | Minor units | Settles in | Owner |\n|---|---|---|---|---|---|---|\n| EUR | 180 days | Card, SEPA | Half even | 2 | T+1 | Payments team |',
    );
    element.style.display = 'block';
    element.style.width = '320px';
    await new Promise((resolve) => requestAnimationFrame(resolve));
    const box = element.querySelector<HTMLElement>('.wide')!;
    expect(box.scrollWidth).toBeGreaterThan(box.clientWidth);
    const lineHeight = (cell: Element) => parseFloat(getComputedStyle(cell).lineHeight);
    for (const cell of element.querySelectorAll('th .cell, td .cell')) expect(cell.getBoundingClientRect().height).toBeLessThanOrEqual(lineHeight(cell) + 1);
  });
});
