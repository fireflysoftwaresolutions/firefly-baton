import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {page} from 'vitest/browser';
import {ana, ben, expectNoAxeViolations, holder, lea, spokenText, visibleText} from '../../../testing';
import type {Attribution as AttributionRecord, HolderSummary} from '../api';
import {provideFixedClock} from '../time/clock';
import {AttributionLine} from './attribution';

@Component({imports: [AttributionLine], template: `<bt-attribution [chain]="chain()" [showStart]="start()" />`})
class Host {
  readonly chain = signal<AttributionRecord | HolderSummary>(holder(ana));
  readonly start = signal(false);
}

async function line(chain: AttributionRecord | HolderSummary, start = false) {
  const fixture = TestBed.createComponent(Host);
  fixture.componentInstance.chain.set(chain);
  fixture.componentInstance.start.set(start);
  await fixture.whenStable();
  return {fixture, text: visibleText(fixture.nativeElement)};
}

const base: AttributionRecord = {
  member: ana,
  agent: {id: 'agt_1', host_kind: 'claude-code'},
  device: {id: 'dev_1', name: 'ana-mbp', kind: 'local'},
  session: {id: 'ses_1', host_kind: 'claude-code', started_at: '2026-12-21T08:58:00Z'},
  trust: 'device_hook',
  at: '2026-12-21T09:02:00Z',
};

/** A change's line as the item's Changes list writes it: who did it, then a comma and its time. */
@Component({imports: [AttributionLine], template: `<p class="quiet-text" style="width: 358px"><bt-attribution [chain]="chain()" />, 09:58</p>`})
class ChangeLine {
  readonly chain = signal<AttributionRecord | HolderSummary>(holder(ana));
}

/** Ben's agent in a lane with this label. */
const inLane = (label: string): AttributionRecord => ({...base, member: ben, agent: {id: 'agt_ben', host_kind: 'claude-code'}, device: {id: 'dev_ben', name: 'ben-xps', kind: 'local'}, lane: {id: 'lan_review', label}});

/** The rows a paragraph lays out, as a sighted reader sees them: its visible characters grouped by the row they sit on. */
function rows(element: Element): string[] {
  const found = new Map<number, string>();
  const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.parentElement?.closest('.vh')) continue;
    const text = node.textContent ?? '';
    for (let at = 0; at < text.length; at++) {
      const range = document.createRange();
      range.setStart(node, at);
      range.setEnd(node, at + 1);
      const box = range.getBoundingClientRect();
      if (!box.width) continue;
      const top = [...found.keys()].find((one) => Math.abs(one - box.top) < 4) ?? box.top;
      found.set(top, (found.get(top) ?? '') + text[at]);
    }
  }
  return [...found.entries()].sort(([a], [b]) => a - b).map(([, text]) => text.trim());
}

describe('Attribution', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('names the person, the agent and the device, and the session start when asked', async () => {
    expect((await line(base)).text).toBe('Ana Ruiz · Claude Code on ana-mbp');
    expect((await line(base, true)).text).toBe('Ana Ruiz · Claude Code on ana-mbp · session started 09:58');
  });

  it('writes connectors, cloud sessions and the console in words', async () => {
    // A chat agent is named by its app, never as a connector (D284).
    expect((await line({...base, agent: {id: 'a', host_kind: 'mcp:claude-ai'}, device: {name: 'Claude', kind: 'connector'}})).text).toBe('Ana Ruiz · Claude in claude.ai');
    expect((await line({...base, agent: {id: 'a', host_kind: 'mcp:claude-ai', label: 'Claude'}, device: {name: 'Claude', kind: 'connector'}})).text).toBe('Ana Ruiz · Claude in claude.ai');
    expect((await line({...base, agent: {id: 'a', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: {name: 'Claude Cowork', kind: 'connector'}})).text).toBe('Ana Ruiz · Claude Cowork');
    // One name for a cloud agent on every screen, the one its lists use (AC-434).
    expect((await line({...base, member: ben, device: {name: 'web', kind: 'cloud'}})).text).toBe('Ben Okafor · Claude Code on the web');
    expect((await line({...base, member: lea, agent: null, device: {name: 'console', kind: 'web_console'}})).text).toBe('Lea Park · in the console');
  });

  it('names a service account and the member it acts for (AC-318 (in part: the server’s attribution and the CLI’s lane))', async () => {
    expect((await line({...base, service_account: {id: 'sa_1', name: 'forge'}, on_behalf_of: ana})).text).toBe('forge, for Ana Ruiz');
  });

  it('reads a lane’s record like its session’s line, with the lane after it (AC-318 (in part: the server’s attribution and the CLI’s lane))', async () => {
    const review = {...base, member: ben, agent: {id: 'agt_ben', host_kind: 'claude-code'}, device: {id: 'dev_ben', name: 'ben-xps', kind: 'local' as const}, lane: {id: 'lan_review', label: 'review'}};
    expect((await line(review)).text).toBe('Ben Okafor · Claude Code on ben-xps (lane review)');
  });

  it('cuts a lane’s label over 32 characters with an ellipsis, whole in its tooltip and spoken words, and keeps a change’s time on its last row on a phone', async () => {
    await page.viewport(390, 844);
    try {
      const label = 'Review the ledger export paging plan against the refunds API contract and list every gap';
      const fixture = TestBed.createComponent(ChangeLine);
      fixture.componentInstance.chain.set(inLane(label));
      await fixture.whenStable();
      const element = fixture.nativeElement as HTMLElement;
      const whole = `Claude Code on ben-xps (lane ${label})`;
      expect(visibleText(element)).toBe('Ben Okafor · Claude Code on ben-xps (lane Review the ledger export pagin…), 09:58');
      expect(element.querySelector('bt-attribution [title]')?.getAttribute('title')).toBe(whole);
      expect(spokenText(element)).toBe(`Ben Okafor, ${whole}, 09:58`);
      const lines = rows(element.querySelector('p')!);
      expect(lines.filter((row) => /^[,.·]/.test(row))).toEqual([]);
      expect(lines.at(-1)).toMatch(/pagin…\), 09:58$/);
      expect(lines.some((row) => row.includes('(lane Review the ledger export pagin…)'))).toBe(true);
    } finally {
      await page.viewport(1440, 900);
    }
  });

  it('keeps a lane’s label of 32 characters whole', async () => {
    const label = 'Check the refunds API contract!!';
    expect(label.length).toBe(32);
    expect((await line(inLane(label))).text).toBe(`Ben Okafor · Claude Code on ben-xps (lane ${label})`);
    expect((await line(inLane(`${label}?`))).text).toBe('Ben Okafor · Claude Code on ben-xps (lane Check the refunds API contract…)');
  });

  it('says it is the reader’s other session, with its start', async () => {
    const other = holder(ana, {your_other_session: true, agent: {id: 'a', host_kind: 'codex'}});
    expect((await line(other)).text).toBe('Your other session · Codex on ana-mbp, started 09:58');
  });

  it('shows an erased member by the pseudonym the server sends, capitalized where the name stood (AC-318 (in part: the server’s attribution and the CLI’s lane))', async () => {
    // The server stores and sends the pseudonym in lowercase, "former member 7" (the erasure's own words).
    const erased = {id: 'mbr_raj', display_name: 'former member 7', former: true};
    expect((await line({...base, member: erased, agent: null, device: null, session: null})).text).toBe('Former member 7');
    expect((await line({...base, member: erased, device: null})).text).toBe('Former member 7 · Claude Code');
  });

  it('isolates the name for right-to-left text and reads with pauses, not dots', async () => {
    const {fixture} = await line(base);
    expect(fixture.nativeElement.querySelector('bdi').textContent).toBe('Ana Ruiz');
    expect(spokenText(fixture.nativeElement)).toBe('Ana Ruiz, Claude Code on ana-mbp');
    await expectNoAxeViolations(fixture.nativeElement);
  });
});
