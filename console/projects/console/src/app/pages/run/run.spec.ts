import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {HttpHeaders} from '@angular/common/http';
import {Router} from '@angular/router';
import {run} from 'baton-ui/testing';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {TimeControl} from '../../core/time-control';
import {answer, consoleProviders, http, me, project} from '../../../testing/console-testing';
import {RunPage} from './run';

@Component({template: ''})
class Blank {}

describe('RunPage at a past moment', () => {
  it('names the moment it shows with the journal position the run’s read answered, as the board does (AC-265)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', component: Blank}])});
    const reader = TestBed.inject(ConsoleSession);
    const signedIn = reader.load();
    answer('/v1/me', me('member'));
    await signedIn;
    const projects = TestBed.inject(Projects);
    const loaded = projects.load();
    answer('/v1/projects', {items: [project('acme/market-study-eu', 'Market study EU', {id: 'prj_eu_fee_launch'})], next_cursor: null});
    await loaded;
    await TestBed.inject(Router).navigateByUrl('/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1?as_of=2026-12-21T09:05:00Z');
    const fixture = TestBed.createComponent(RunPage);
    fixture.componentRef.setInput('run', 'run_01jfb0q4z6x8n2m4k6h8g0f2b1');
    // Every read of the past answers its resolved moment and position; the shell's banner shows what the page reported.
    const past = {headers: new HttpHeaders({'Baton-As-Of': '2026-12-21T09:05:00Z', 'Baton-Journal-Position': '1204400'})};
    for (let round = 0; round < 8; round++) {
      await fixture.whenStable();
      for (const request of http().match(() => true)) {
        if (request.request.url === '/v1/runs/run_01jfb0q4z6x8n2m4k6h8g0f2b1') request.flush(run({item: null}), past);
        else request.flush({items: [], next_cursor: null}, past);
      }
      await new Promise((resolve) => setTimeout(resolve));
    }
    expect(TestBed.inject(TimeControl).resolvedMoment()).toBe('10:05 (journal position 1,204,400)');
  });
});
