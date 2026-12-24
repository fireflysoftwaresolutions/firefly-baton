import {Component} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router, TitleStrategy} from '@angular/router';
import {answer, consoleProviders, me, project} from '../../testing/console-testing';
import {ConsoleTitles} from './page-title';
import {Projects} from './projects';
import {projectMatcher} from './routes';
import {ConsoleSession} from './session';

@Component({template: ''})
class PageStub {}

describe('ConsoleTitles', () => {
  it('names a project’s tab after the project once its name is known, and leaves the place out until then', async () => {
    localStorage.removeItem('baton.place-names');
    TestBed.configureTestingModule({
      providers: [...consoleProviders([{matcher: projectMatcher(['live']), title: 'Live · baton', component: PageStub}]), {provide: TitleStrategy, useExisting: ConsoleTitles}],
    });
    const signedIn = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('member'));
    await signedIn;
    const list = TestBed.inject(Projects).load();
    await TestBed.inject(Router).navigateByUrl('/projects/acme/eu-fee-launch/live');
    TestBed.tick();
    // Never "Live · eu-fee-launch · baton": the address word is not the project's name.
    expect(document.title).toBe('Live · baton');
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
    await list;
    TestBed.tick();
    expect(document.title).toBe('Live · EU fee launch · baton');
  });
});
