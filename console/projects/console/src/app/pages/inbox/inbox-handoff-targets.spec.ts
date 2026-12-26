import {Component, signal} from '@angular/core';
import {TestBed, type ComponentFixture} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {userEvent} from 'vitest/browser';
import {ToastOutlet, type Handoff, type InboxItem, type Me, type Session} from 'baton-ui';
import {ana, claim, session, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {InboxDetail, type InboxSelection} from './inbox-detail';

// Where the claims of a handoff accepted in the console inbox go: the reader's console sign-in is a session of hers
// (host_kind direct), but it never receives claims by default (R35.12, D726); her chat does.

const cara = {id: 'mbr_cara', display_name: 'Cara Lind'};
const study = {id: 'src_study', kind: 'documents' as const, name: 'acme/market-study-eu'};
const europe = claim({
  id: 'clm_europe',
  fencing_token: 41,
  enforcement: 'advisory',
  source: study,
  resource: {kind: 'doc_part', document: 'EU fee study.docx', part: {scheme: 'heading', path: ['Market sizing', 'Europe']}, branches: '**'},
});
const record: Handoff = {
  id: 'hof_europe',
  project: 'prj_study',
  sender: {member: ana, agent: null, device: null, session: {id: 'ses_ana_cowork', host_kind: 'mcp:claude-ai', started_at: '2026-12-21T08:00:00Z'}, trust: 'mcp_connector', at: '2026-12-21T09:00:00Z'},
  sender_kind: 'session',
  receiver: {kind: 'member', member: cara},
  state: 'proposed',
  claims: [europe],
  items: [],
  runs: [],
  context: {current_state: {text: 'Europe is sized; the DE figures need a second source.', author: ana}},
  evidence: [],
  expires_at: {at: '2026-12-22T01:00:00Z', seconds_remaining: 55_075},
  created_at: '2026-12-21T09:00:00Z',
  version: 1,
};
/** Cara's Claude chat, working in the study. */
const claudeAi: Session = session({
  id: 'ses_cara_web',
  member: cara,
  host_kind: 'mcp:claude-ai',
  host_detected: 'declared',
  surface: 'claude.ai',
  agent: {id: 'agt_cara_web', host_kind: 'mcp:claude-ai', label: 'Claude'},
  device: {name: 'Claude', kind: 'connector'},
  place: {source: study, part: null},
  last_seen_at: '2026-12-21T09:41:00Z',
});
/** Cara herself, signed in to the console: the newest live session she has. */
const signIn: Session = session({
  id: 'ses_cara_console',
  member: cara,
  host_kind: 'direct',
  agent: {id: 'agt_cara_direct', host_kind: 'direct', label: ''},
  device: {id: null, name: 'web console', kind: 'web_console'},
  last_seen_at: '2026-12-21T09:42:05Z',
});

const proposed: InboxItem = {id: 'inb_europe', kind: 'handoff', ref: 'hof_europe', project: {id: 'prj_study', key: 'acme/market-study-eu'}, summary: 'Ana Ruiz hands you Market sizing/Europe', created_at: '2026-12-21T09:00:00Z', actions: ['open', 'accept', 'decline']};

@Component({imports: [InboxDetail, ToastOutlet], template: `<bt-inbox-detail [selection]="selection()" (answered)="answered.set($event)" /><bt-toasts />`})
class Host {
  readonly selection = signal<InboxSelection>({kind: 'item', item: proposed});
  /** The toast of an answer the inbox moves on from (D167). */
  readonly answered = signal<string | null>(null);
}

async function serve(fixture: ComponentFixture<Host>, posts: {url: string; body: unknown}[]): Promise<void> {
  for (let round = 0; round < 8; round++) {
    for (const request of http().match(() => true) as TestRequest[]) {
      const url = request.request.url;
      if (request.request.method === 'POST') posts.push({url, body: request.request.body});
      if (url === '/v1/handoffs/hof_europe') request.flush(record);
      else if (url === '/v1/sessions') request.flush({items: [signIn, claudeAi], next_cursor: null});
      else if (url === '/v1/sessions/ses_ana_cowork') request.flush(session({id: 'ses_ana_cowork', state: 'active'}));
      else if (url === '/v1/handoffs/hof_europe:accept') request.flush({...record, state: 'accepted', claims_parked_until: null});
      else request.flush({type: 'https://baton.firefly.dev/problems/not-found', title: 'not found', status: 404}, {status: 404, statusText: 'Not Found'});
    }
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

describe('InboxDetail, where a handoff’s claims go', () => {
  it('never offers the reader’s console sign-in, preselects her chat, and accepts into it by default (AC-261)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    const base = me('member');
    answer('/v1/me', {...base, member: {...base.member!, id: cara.id, display_name: cara.display_name}} satisfies Me);
    await signedIn;
    const projects = TestBed.inject(Projects);
    const loaded = projects.load();
    answer('/v1/projects', {items: [project('acme/market-study-eu', 'Market study EU', {id: 'prj_study'})], next_cursor: null});
    await loaded;
    const fixture = TestBed.createComponent(Host);
    const posts: {url: string; body: unknown}[] = [];
    await serve(fixture, posts);
    const element = fixture.nativeElement as HTMLElement;

    const pick = element.querySelector('fieldset')!;
    expect(visibleText(pick.querySelector('legend'))).toBe('Give the claims to');
    const options = [...pick.querySelectorAll('label')].map((label) => ({text: visibleText(label), checked: label.querySelector<HTMLInputElement>('input')!.checked}));
    expect(options.map((option) => option.text.split(',')[0])).toEqual(['Claude in claude.ai']);
    expect(options[0].checked).toBe(true);
    expect(visibleText(pick)).not.toMatch(/console/i);

    await userEvent.click([...element.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Accept handoff')!);
    await serve(fixture, posts);
    expect(posts.find((post) => post.url.endsWith(':accept'))?.body).toEqual({session: 'ses_cara_web'});
    expect(fixture.componentInstance.answered()).toBe('Accepted. Your Claude chat holds Market sizing/Europe in EU fee study.docx now.');
  });
});
