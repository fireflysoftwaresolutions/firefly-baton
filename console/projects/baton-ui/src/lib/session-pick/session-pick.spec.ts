import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import type {Claim} from '../api';
import {provideFixedClock} from '../time/clock';
import {ben, claim, expectNoAxeViolations, holder, lea, session, visibleText} from '../../../testing';
import {acceptOutcome, claimTargets, type ClaimTarget} from './claim-targets';
import {SessionPick} from './session-pick';

const coding = session({id: 'ses_lea_cc', member: lea, branch: 'feat/export-paging', device: {id: 'dev_lea', name: 'lea-mbp', kind: 'local'}, last_seen_at: '2026-12-21T09:42:00Z'});
const chat = session({id: 'ses_lea_chat', member: lea, host_kind: 'mcp:claude-ai', host_detected: 'declared', surface: 'claude.ai', agent: {id: 'a', host_kind: 'mcp:claude-ai', label: 'Claude'}, device: {name: 'Claude', kind: 'connector'}, last_seen_at: '2026-12-21T09:40:00Z'});
const claudeAi = session({
  id: 'ses_lea_web',
  member: lea,
  host_kind: 'mcp:claude-ai',
  host_detected: 'declared',
  surface: 'claude.ai',
  agent: {id: 'a2', host_kind: 'mcp:claude-ai', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  last_seen_at: '2026-12-21T09:42:00Z',
});
// Ben's chat agent, which he labelled Claude Cowork: a Claude chat like any other through the connector (D1039).
const cowork = session({id: 'ses_ben_cowork', member: ben, host_kind: 'mcp:claude-ai', host_detected: 'declared', surface: 'claude.ai', agent: {id: 'a3', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'}, device: {name: 'Claude', kind: 'connector'}, last_seen_at: '2026-12-21T09:42:00Z'});
const code = [claim({id: 'clm_api'}), claim({id: 'clm_docs', resource: {kind: 'path', patterns: ['docs/refunds.md'], branches: '**'}})];
const users = claim({id: 'clm_users', resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
const section = claim({id: 'clm_section', enforcement: 'advisory', resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Plan']}, branches: '**'}});
const europe = claim({id: 'clm_europe', enforcement: 'advisory', resource: {kind: 'doc_part', document: 'EU fee study.docx', part: {scheme: 'heading', path: ['Market sizing', 'Europe']}, branches: '**'}});
const question = claim({id: 'clm_question', enforcement: 'advisory', resource: {kind: 'named', named: 'question:eu-fees-de', branches: '**'}});

@Component({
  imports: [SessionPick],
  template: `<bt-session-pick [choices]="choices()" [(chosen)]="chosen" [project]="project()" [claims]="claims()" parkedUntil="18:42" [maxHoldHours]="8" />`,
})
class Host {
  readonly choices = signal<readonly ClaimTarget[]>([]);
  readonly chosen = signal<ClaimTarget | null>(null);
  readonly project = signal('Payments');
  readonly claims = signal<readonly Claim[]>([]);
}

async function render(sessions: Parameters<typeof claimTargets>[0], claims: readonly Claim[], project = 'Payments') {
  TestBed.configureTestingModule({providers: [provideFixedClock(new Date('2026-12-21T09:42:05Z'))]});
  const fixture = TestBed.createComponent(Host);
  const {choices, preselected} = claimTargets(sessions, null, claims);
  fixture.componentInstance.choices.set(choices);
  fixture.componentInstance.chosen.set(preselected);
  fixture.componentInstance.claims.set(claims);
  fixture.componentInstance.project.set(project);
  await fixture.whenStable();
  const element: HTMLElement = fixture.nativeElement;
  const options = () => [...element.querySelectorAll('label')].map((label) => visibleText(label));
  const radio = (name: RegExp) => [...element.querySelectorAll<HTMLInputElement>('input[type=radio]')].find((input) => name.test(visibleText(input.closest('label'))))!;
  return {fixture, element, options, radio};
}

describe('SessionPick', () => {
  it('offers the latest coding session first, preselected, and says a chat cannot work in the checkout', async () => {
    const {fixture, element, options, radio} = await render([chat, coding], code);
    expect(visibleText(element.querySelector('legend'))).toBe('Give the claims to');
    expect(options()).toEqual([
      'Claude Code on lea-mbp, active now Your latest coding session in Payments, on feat/export-paging.',
      'Claude in claude.ai, active 2 min ago A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.',
    ]);
    expect(radio(/lea-mbp/).checked).toBe(true);
    // Each option's name and its explanation are one step of the spacing scale apart (--space-1).
    expect(getComputedStyle(element.querySelector('.opt .what')!).rowGap).toBe('4px');
    await userEvent.click(radio(/claude\.ai/));
    const chosen = fixture.componentInstance.chosen();
    expect(chosen?.kind === 'session' && chosen.session.id).toBe('ses_lea_chat');
    await expectNoAxeViolations(element);
  });

  // AC-191: Ben opens Ana's handoff of git path claims at 09:12 with Claude Code on ben-xps last active at 09:10, Codex
  // on ben-xps at 09:05 and a Claude chat, while Cara waits for src/api/users.py
  it('preselects the latest coding session, lists the other coding session, then the chat with its lapse, and names the waiter', async () => {
    const xps = {id: 'dev_ben_xps', name: 'ben-xps', kind: 'local' as const};
    const benCode = session({id: 'ses_ben_cc', member: ben, branch: 'feat/refunds', device: xps, last_seen_at: '2026-12-21T09:10:00Z'});
    const benCodex = session({id: 'ses_ben_codex', member: ben, host_kind: 'codex', agent: {id: 'agt_codex', host_kind: 'codex', label: 'Codex'}, branch: 'feat/refunds', device: xps, last_seen_at: '2026-12-21T09:05:00Z'});
    const benChat = {...claudeAi, id: 'ses_ben_web', member: ben, last_seen_at: '2026-12-21T09:11:00Z'};
    const cara = {id: 'mem_cara', display_name: 'Cara Lind'};
    const caraWaits = claim({id: 'clm_cara', state: 'waiting', queue_position: 1, holder: holder(cara), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    TestBed.configureTestingModule({providers: [provideFixedClock(new Date('2026-12-21T09:12:00Z'))]});
    const fixture = TestBed.createComponent(Host);
    const {choices, preselected} = claimTargets([benChat, benCodex, benCode], null, code);
    fixture.componentInstance.choices.set(choices);
    fixture.componentInstance.chosen.set(preselected);
    fixture.componentInstance.claims.set(code);
    await fixture.whenStable();
    const element: HTMLElement = fixture.nativeElement;
    const options = [...element.querySelectorAll('label')].map((label) => visibleText(label));
    expect(visibleText(element.querySelector('legend'))).toBe('Give the claims to');
    expect(options).toEqual([
      'Claude Code on ben-xps, active 2 min ago Your latest coding session in Payments, on feat/refunds.',
      'Codex on ben-xps, active 7 min ago Started 09:58, on feat/refunds.',
      'Claude in claude.ai, active 1 min ago A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.',
    ]);
    expect(visibleText(element.querySelector<HTMLInputElement>('input[type=radio]:checked')!.closest('label'))).toMatch(/^Claude Code on ben-xps/);
    const facts = {claims: code, firstWaiters: [caraWaits], items: [], runs: 0, project: 'Payments', parkedUntil: '17:12', maxHoldHours: 8, connectorLeaseMinutes: 60};
    expect(acceptOutcome(preselected, facts)).toContain('Cara Lind keeps waiting for src/api/users.py, now behind you.');
  });

  it('splits a mixed handoff when only a chat is live, preselecting the split', async () => {
    const {element, options, radio} = await render([claudeAi], [users, section]);
    expect(options()).toEqual([
      'Split them: code waits for your next coding session, the section goes to this chat src/api/users.py parks for your next coding session in Payments, until 18:42. Rollout/Plan in rollout.docx goes to your Claude chat now.',
      'Claude in claude.ai, active now All of them. A chat does not work in your checkout: its claim on src/api/users.py ends 10 minutes after its last call to baton.',
    ]);
    expect(radio(/Split them/).checked).toBe(true);
    await expectNoAxeViolations(element);
    // A chat agent labelled Claude Cowork is still a Claude chat in a sentence; the console never says Cowork for it.
    TestBed.resetTestingModule();
    const labelled = await render([{...cowork, member: lea}], [users, section]);
    expect(labelled.options()[0]).toMatch(/^Split them: code waits for your next coding session, the section goes to this chat .* goes to your Claude chat now\.$/);
  });

  it('names the sections of one document once, under it, in the split’s sentence', async () => {
    const overview = claim({id: 'clm_overview', enforcement: 'advisory', resource: {kind: 'doc_part', document: 'rollout.docx', part: {scheme: 'heading', path: ['Rollout', 'Overview']}, branches: '**'}});
    const {options} = await render([claudeAi], [users, section, question, overview]);
    expect(options()[0]).toContain('Rollout/Plan and Rollout/Overview in rollout.docx, and Question: eu-fees-de go to your Claude chat now.');
  });

  it('names each session’s surface once, then when it was active (D385)', async () => {
    const {options} = await render([coding, claudeAi], [europe]);
    expect(options().map((option) => option.split(' Your latest')[0].split(' It can')[0])).toEqual(['Claude Code on lea-mbp, active now', 'Claude in claude.ai, active now']);
  });

  it('preselects the chat working in the documents’ source, and says why (D384)', async () => {
    const pricing = {id: 'src_pricing', kind: 'documents' as const, name: 'Pricing'};
    const inPricing = {...cowork, place: {source: pricing, part: null}};
    const {radio, options} = await render([coding, inPricing], [{...europe, source: pricing}, question], 'Fee pricing study');
    expect(radio(/Cowork/).checked).toBe(true);
    expect(options()[1]).toBe('Claude Cowork, active now Your latest session working in Pricing, and it can work on documents and questions.');
  });

  it('gives documents and questions to the chat, and parks them when nothing is live', async () => {
    const alone = await render([cowork], [europe, question], 'Fee pricing study');
    expect(alone.options()).toEqual(['Claude Cowork, active now Your latest session in Fee pricing study, and it can work on documents and questions.']);
    expect(alone.radio(/Cowork/).checked).toBe(true);
    TestBed.resetTestingModule();
    const none = await render([], [europe, question], 'Fee pricing study');
    expect(none.options()).toEqual(['Your next session in Fee pricing study baton parks them for you until 18:42 (Fee pricing study’s maximum hold of 8 hours).']);
  });
});
