import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {HttpHeaders} from '@angular/common/http';
import {Router} from '@angular/router';
import {claim, session, visibleText} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {LivePage} from './live';

// Live at a past moment (R51.7): what the board answered for is named with its journal position, the sessions and
// claims are those of that moment, and nothing can be broken, ended or accepted until the reader is back to now.

const ben = {id: 'mbr_ben', display_name: 'Ben Okafor'};
const benCowork = session({
  id: 'ses_ben_cowork',
  member: ben,
  host_kind: 'mcp:claude-ai',
  agent: {id: 'agt_ben_cowork', host_kind: 'mcp:claude-ai', label: 'Claude Cowork'},
  device: {id: 'dev_ben_claude', name: 'Claude', kind: 'connector'},
  project: {id: 'prj_eu', key: 'acme/eu-fee-launch'},
});
const fees = claim({
  id: 'clm_ben_fees',
  enforcement: 'advisory',
  holder: {member: ben, session: {id: benCowork.id, host_kind: 'mcp:claude-ai', started_at: benCowork.started_at}, agent: benCowork.agent, device: benCowork.device},
  resource: {kind: 'doc_part', document: 'EU fee report.docx', part: {scheme: 'heading', path: ['3 Fees by country']}, branches: '**'},
} as Parameters<typeof claim>[0]);

@Component({template: ''})
class Blank {}

describe('Live at a past moment', () => {
  it('names the moment with its journal position, shows that moment’s sessions and claims, and offers no break, end or accept (AC-235)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', component: Blank}])});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('admin'));
    await signedIn;
    const projects = TestBed.inject(Projects);
    const loaded = projects.load();
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch', {id: 'prj_eu'})], next_cursor: null});
    await loaded;
    // Lea moved the time control to Dec 20, 17:00 in Madrid.
    await TestBed.inject(Router).navigateByUrl('/projects/acme/eu-fee-launch/live?as_of=2026-12-20T16:00:00Z');
    const fixture = TestBed.createComponent(LivePage);
    fixture.componentRef.setInput('org', 'acme');
    fixture.componentRef.setInput('project', 'eu-fee-launch');
    fixture.componentRef.setInput('session', benCowork.id);
    const asked: string[] = [];
    for (let round = 0; round < 8; round++) {
      await fixture.whenStable();
      for (const request of http().match(() => true)) {
        asked.push(decodeURIComponent(request.request.urlWithParams));
        const url = request.request.url;
        if (url === '/v1/reports/who')
          request.flush(
            {generated_at: '2026-12-20T16:00:00Z', sessions: [{session: benCowork, run_step: null, step: null, claims: [fees]}]},
            {headers: new HttpHeaders({'Baton-As-Of': '2026-12-20T16:00:00Z', 'Baton-Journal-Position': '1204330'})},
          );
        else if (url === `/v1/sessions/${benCowork.id}`) request.flush(benCowork);
        else request.flush({items: [], next_cursor: null});
      }
      await new Promise((resolve) => setTimeout(resolve));
    }
    await fixture.whenStable();
    const element = fixture.nativeElement as HTMLElement;

    // The board reads that moment and names it with its position (the shell's banner says "As of …" with it).
    expect(asked.find((url) => url.startsWith('/v1/reports/who'))).toMatch(/as_of=2026-12-20T16:00:00(\.000)?Z/);
    expect(TestBed.inject(TimeControl).resolvedMoment()).toBe('Dec 20, 17:00 (journal position 1,204,330)');
    // That moment's session, with the claim it held then.
    expect(visibleText(element)).toContain('Claude Cowork');
    expect(element.querySelector('bt-claim-pill')).not.toBeNull();
    // Nothing waits for an answer in the past: no Needs you with its accepts, and no break or end anywhere.
    expect(element.querySelector('[aria-label="Needs you"]')).toBeNull();
    // Buttons a reader can reach: a closed dialog's are not on the page until it opens.
    const actions = [...element.querySelectorAll('button')].filter((button) => button.checkVisibility()).map((button) => visibleText(button));
    expect(actions.filter((name) => /\b(break|end|accept)\b/i.test(name))).toEqual([]);
    expect(visibleText(element.querySelector('bt-session-sheet'))).toContain('No actions while you look at Dec 20, 17:00');
  });
});
