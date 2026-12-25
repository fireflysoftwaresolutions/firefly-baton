import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {ben, claim, expectNoAxeViolations, holder, lea, visibleText} from '../../../testing';
import type {Claim} from '../api';
import {provideFixedClock} from '../time/clock';
import {ClaimPill} from './claim-pill';
import {resourceWords} from './claim-words';

const pricing = 'https://acme.sharepoint.com/sites/pricing';
const section: Claim = claim({
  id: 'clm_lea_3',
  resource: {kind: 'doc_part', uri: `${pricing}/EU%20fee%20report.docx`, part: {scheme: 'heading', path: ['3 Fees by country'], label: '3 Fees by country'}, branches: '**'},
  holder: holder(lea, {agent: {id: 'agt_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: {id: 'dev_cowork', name: 'Claude Cowork', kind: 'connector', platform: 'claude.ai'}}),
  lease_end: {at: '2026-12-21T10:41:05Z', seconds_remaining: 3540},
  queue_length: 1,
  enforcement: 'advisory',
});

@Component({
  imports: [ClaimPill],
  template: `
    <div class="chips">
      <bt-claim-pill [claim]="record()" reader="mem_lea" [waiting]="waiting()" [past]="past()"><a pill-action class="btn" href="#map">Open in the claims map</a></bt-claim-pill>
    </div>
  `,
})
class Host {
  readonly record = signal<Claim>(section);
  readonly waiting = signal<string | null>('Ben Okafor, 1st, since 10:31');
  readonly past = signal(false);
}

async function render() {
  TestBed.configureTestingModule({providers: [provideFixedClock(new Date('2026-12-21T09:42:05Z'))]});
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  const pill = fixture.nativeElement.querySelector('button.pill') as HTMLButtonElement;
  const pop = fixture.nativeElement.querySelector('.pop') as HTMLElement;
  return {fixture, pill, pop};
}

describe('resourceWords', () => {
  it('names each kind of resource the way a person does', () => {
    expect(resourceWords(section.resource)).toMatchObject({label: '3 Fees by country', key: false, where: 'Section of EU fee report.docx'});
    expect(resourceWords({kind: 'dataset', dataset: {namespace: 'sales', name: 'orders', partition: [{key: 'region', value: 'EU'}]}, branches: '**'})).toMatchObject({
      // Plain words, the kind first; code type only for git paths and commits (D266).
      label: 'Dataset: sales.orders',
      key: false,
      where: 'Dataset, partition region=EU',
    });
    expect(resourceWords({kind: 'named', named: 'question:eu-fees-de', branches: '**'})).toMatchObject({label: 'Question: eu-fees-de', key: false, where: 'Question', icon: 'circle-question-mark'});
    expect(resourceWords({kind: 'named', named: 'topic:interchange-caps', branches: '**'})).toMatchObject({label: 'Topic: interchange-caps', where: 'Topic', icon: 'hash'});
    expect(resourceWords({kind: 'path', patterns: ['src/fees/caps/**'], source: 'github.com/acme/fee-engine', branches: '**'})).toMatchObject({
      label: 'src/fees/caps/**',
      key: true,
      where: 'Path in the repository acme/fee-engine',
    });
    expect(resourceWords({kind: 'doc', uri: `${pricing}/Pricing%20deck.pptx`, branches: '**'})).toMatchObject({label: 'Pricing deck.pptx', where: 'Presentation'});
  });

  it('names a path in a watched folder as files in that folder, never as a repository', () => {
    const share = {id: 'src_share', kind: 'folder', name: 'Pricing share'} as const;
    expect(resourceWords({kind: 'path', patterns: ['drafts/**'], source: 'src_share', branches: '**'}, share)).toEqual({
      label: 'drafts/**',
      key: true,
      where: 'Files in the folder Pricing share',
      phrase: 'in the folder Pricing share',
      icon: 'folder-sync',
    });
    // Words, not a pattern: the body font, never code type.
    expect(resourceWords({kind: 'path', patterns: [], source: 'src_share', branches: '**'}, share)).toMatchObject({label: 'the whole folder', key: false});
  });

  it('keeps the repository words for a path in a git source, named by the claim’s source', () => {
    const engine = {id: 'src_engine', kind: 'git', name: 'github.com/acme/fee-engine'} as const;
    expect(resourceWords({kind: 'path', patterns: ['src/fees/caps/**'], source: 'src_engine', branches: '**'}, engine)).toEqual({
      label: 'src/fees/caps/**',
      key: true,
      where: 'Path in the repository acme/fee-engine',
      phrase: 'in acme/fee-engine',
      icon: 'folder-git-2',
    });
    expect(resourceWords({kind: 'path', patterns: [], source: 'src_engine', branches: '**'}, engine)).toMatchObject({label: 'the whole repository', key: false});
  });
});

describe('ClaimPill', () => {
  it('draws the holder in amber with the mode icon and the section name, and says everything in its name', async () => {
    const {fixture, pill} = await render();
    expect(pill.classList).toContain('m-exclusive');
    expect(visibleText(pill)).toBe('3 Fees by country');
    expect(pill.getAttribute('aria-label')).toBe('3 Fees by country, section of EU fee report.docx, exclusive, advisory, held by you, until 11:41, 1 waiting');
    expect(getComputedStyle(pill).backgroundColor).toBe('rgb(255, 179, 74)');
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('opens a popover with the resource, the claim, the holder and their agent, the lease and who waits', async () => {
    const {fixture, pill, pop} = await render();
    pill.click();
    await fixture.whenStable();
    expect(pop.matches(':popover-open')).toBe(true);
    expect(pop.getAttribute('role')).toBe('dialog');
    expect(pop.querySelector('h3')?.id).toBe(pop.getAttribute('aria-labelledby'));
    const facts = [...pop.querySelectorAll('dt')].map((term) => `${term.textContent}: ${visibleText(term.nextElementSibling)}`);
    expect(facts).toEqual([
      'Claim: Exclusive advisory',
      'Held by: You, with Claude Cowork',
      'Until: 11:41 (in 59 min)',
      'Waiting: Ben Okafor, 1st, since 10:31',
    ]);
    expect(pop.querySelector('footer a')?.textContent).toBe('Open in the claims map');
    await expectNoAxeViolations(pop);
    pop.hidePopover();
  });

  it('closes its popover with a visible Close button and gives focus back to the pill', async () => {
    const {fixture, pill, pop} = await render();
    pill.focus();
    pill.click();
    await fixture.whenStable();
    const close = pop.querySelector('header button[aria-label="Close"]') as HTMLButtonElement;
    expect(close).not.toBeNull();
    expect(close.getBoundingClientRect().width).toBeGreaterThan(0);
    close.focus();
    close.click();
    await fixture.whenStable();
    expect(pop.matches(':popover-open')).toBe(false);
    expect(document.activeElement).toBe(pill);
  });

  it('draws a waiting request in violet and names who waits and where they are in line', async () => {
    const {fixture, pill, pop} = await render();
    fixture.componentInstance.record.set(
      claim({...section, state: 'waiting', holder: holder(ben), queue_position: 1, queue_length: 1, lease_end: null, requested_at: '2026-12-21T09:31:00Z', reason: {text: 'Paste the EU volumes table into the fees section.', author: ben}}),
    );
    await fixture.whenStable();
    expect(pill.classList).toContain('m-waiting');
    expect(pill.getAttribute('aria-label')).toBe('3 Fees by country, section of EU fee report.docx, Ben Okafor waits, 1st');
    pill.click();
    const facts = [...pop.querySelectorAll('dt')].map((term) => term.textContent);
    expect(facts).toEqual(['Request', 'Since', 'Asked by', 'Why']);
    expect(visibleText(pop.querySelector('dd'))).toBe('Waiting 1st in line');
    pop.hidePopover();
  });

  it('strikes through an expired claim and counts the queue when nobody is named', async () => {
    const {fixture, pill, pop} = await render();
    fixture.componentInstance.waiting.set(null);
    fixture.componentInstance.record.set(claim({...section, state: 'expired', queue_length: 2}));
    await fixture.whenStable();
    expect(pill.classList).toContain('m-expired');
    expect(getComputedStyle(pill.querySelector('.lbl')!).textDecorationLine).toBe('line-through');
    pill.click();
    expect(visibleText([...pop.querySelectorAll('dd')].at(-1)!)).toBe('2 people waiting');
    pop.hidePopover();
  });

  it('names a claim in a watched folder by the folder, in its name and its popover', async () => {
    const {fixture, pill, pop} = await render();
    fixture.componentInstance.waiting.set(null);
    fixture.componentInstance.record.set(
      claim({
        id: 'clm_ana_drafts',
        resource: {kind: 'path', patterns: ['drafts/**'], source: 'src_share', branches: '**'},
        source: {id: 'src_share', kind: 'folder', name: 'Pricing share'},
        queue_length: 0,
      }),
    );
    await fixture.whenStable();
    expect(pill.getAttribute('aria-label')).toBe('drafts/**, in the folder Pricing share, exclusive, held by Ana Ruiz, until 10:52');
    pill.click();
    expect(visibleText(pop.querySelector('header .meta'))).toBe('Files in the folder Pricing share');
    await expectNoAxeViolations(pop);
    pop.hidePopover();
  });

  it('shows the advisory caveat whole when the pill sits in a card, whose meta lines are cut to one', async () => {
    const {fixture, pill, pop} = await render();
    (fixture.nativeElement.querySelector('.chips') as HTMLElement).classList.add('card');
    pill.click();
    await fixture.whenStable();
    const caveat = [...pop.querySelectorAll('p.meta')].find((line) => line.textContent?.startsWith('Advisory')) as HTMLElement;
    expect(caveat.scrollWidth).toBeLessThanOrEqual(caveat.clientWidth);
    expect(getComputedStyle(caveat).whiteSpace).toBe('normal');
    pop.hidePopover();
  });

  it('draws its mode icon in the pill’s own ink inside a row cell, in light and in dark', async () => {
    const {fixture, pill} = await render();
    (fixture.nativeElement.querySelector('.chips') as HTMLElement).classList.add('cell');
    const icon = pill.querySelector('bt-icon') as HTMLElement;
    try {
      for (const theme of ['light', 'dark']) {
        document.documentElement.setAttribute('data-theme', theme);
        // The amber fill's ink is near black in both themes; the row's muted grey would fade the lock into the fill.
        expect(getComputedStyle(icon).color, theme).toBe('rgb(16, 17, 15)');
        expect(getComputedStyle(icon).color, theme).toBe(getComputedStyle(pill).color);
      }
    } finally {
      document.documentElement.removeAttribute('data-theme');
    }
  });

  it('says since when a claim was held at a past moment, with no lease countdown', async () => {
    const {fixture, pill, pop} = await render();
    fixture.componentInstance.past.set(true);
    await fixture.whenStable();
    expect(pill.getAttribute('aria-label')).toBe('3 Fees by country, section of EU fee report.docx, exclusive, advisory, held by you, held since 10:02, 1 waiting');
    pill.click();
    const facts = [...pop.querySelectorAll('dt')].map((term) => `${term.textContent}: ${visibleText(term.nextElementSibling)}`);
    expect(facts).toContain('Held since: 10:02');
    expect(facts.some((fact) => fact.startsWith('Until'))).toBe(false);
    pop.hidePopover();
  });
});
