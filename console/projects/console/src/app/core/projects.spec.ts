import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {answer, consoleProviders, me, project} from '../../testing/console-testing';
import {Projects, placeOf, projectTile, teamLine} from './projects';
import {sameModuleIn} from './routes';
import {Preferences} from './preferences';
import {ConsoleSession} from './session';

describe('the place', () => {
  it('reads the place from the address: a project, the organization, All projects, or none for your own pages', () => {
    expect(placeOf('/projects/acme/eu-fee-launch/live/in-use?claim=clm_1')).toEqual({kind: 'project', key: 'acme/eu-fee-launch'});
    expect(placeOf('/org/teams/team_payments')).toEqual({kind: 'org'});
    expect(placeOf('/history?from=commit:c3d4e5f')).toEqual({kind: 'all'});
    expect(placeOf('/live/in-use')).toEqual({kind: 'all'});
    expect(placeOf('/inbox/inb_1')).toBeNull();
    expect(placeOf('/items/RS-ii8vx2k4m9pq')).toBeNull();
    // A key of more than two segments is the place whole (D351).
    expect(placeOf('/projects/gitlab.com/group/repo/live/in-use')).toEqual({kind: 'project', key: 'gitlab.com/group/repo'});
    expect(placeOf('/projects/gitlab.com/group/repo')).toEqual({kind: 'project', key: 'gitlab.com/group/repo'});
  });

  it('draws a project’s tile from its name: an acronym as written, else the first letters', () => {
    expect(projectTile('EU fee launch')).toBe('EU');
    expect(projectTile('Fee pricing study')).toBe('FP');
    expect(projectTile('Payments')).toBe('PA');
  });

  it('names a project’s team the one way the place block does: Payments team, once', () => {
    expect(teamLine('Payments')).toBe('Payments team');
    expect(teamLine('Payments team')).toBe('Payments team');
  });

  it('keeps the module and its view when the reader chooses another project', () => {
    expect(sameModuleIn('/projects/acme/eu-fee-launch/live/in-use?claim=clm_1', 'acme/payments')).toEqual(['/projects', 'acme', 'payments', 'live', 'in-use']);
    expect(sameModuleIn('/history', 'acme/payments')).toEqual(['/projects', 'acme', 'payments', 'history']);
    expect(sameModuleIn('/inbox', 'acme/payments')).toBeNull();
    expect(sameModuleIn('/projects/gitlab.com/group/repo/work/list', 'acme/payments')).toEqual(['/projects', 'acme', 'payments', 'work', 'list']);
  });

  async function firstVisit(role: 'admin' | 'auditor' | 'member', projects: ReturnType<typeof project>[]) {
    localStorage.removeItem('baton.place');
    localStorage.removeItem('baton.project');
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
    const signing = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me(role));
    await signing;
    await TestBed.inject(Router).navigateByUrl('/inbox');
    const service = TestBed.inject(Projects);
    const loading = service.load();
    answer('/v1/projects', {items: projects, next_cursor: null});
    await loading;
    return service;
  }

  it('starts a lead in their team’s first active project, even an admin, on a first visit', async () => {
    const service = await firstVisit('admin', [project('acme/ledger', 'Ledger', {your_role: 'viewer'}), project('acme/eu-fee-launch', 'EU fee launch')]);
    expect(service.place()).toEqual({kind: 'project', key: 'acme/eu-fee-launch'});
  });

  it('starts an auditor, and an admin with no project of their own, in All projects', async () => {
    const admin = await firstVisit('admin', [project('acme/ledger', 'Ledger', {your_role: 'viewer'})]);
    expect(admin.place()).toEqual({kind: 'all'});
    TestBed.resetTestingModule();
    const auditor = await firstVisit('auditor', [project('acme/eu-fee-launch', 'EU fee launch')]);
    expect(auditor.place()).toEqual({kind: 'all'});
  });

  it('keeps the last place on the reader’s own pages, and remembers it for the next visit', async () => {
    const service = await firstVisit('member', [project('acme/eu-fee-launch', 'EU fee launch'), project('acme/payments', 'Payments')]);
    await TestBed.inject(Router).navigateByUrl('/projects/acme/payments/live');
    expect(service.place()).toEqual({kind: 'project', key: 'acme/payments'});
    await TestBed.inject(Router).navigateByUrl('/my-work');
    expect(service.place()).toEqual({kind: 'project', key: 'acme/payments'});
    expect(TestBed.inject(Preferences).lastPlace()).toBe('acme/payments');
  });

  it('forgets the last place and the project names another reader of this browser left', async () => {
    // Ben used this browser last, in Acme: his place, his project and its name stay out of Lea’s console.
    localStorage.setItem('baton.place', 'acme/ledger-audit');
    localStorage.setItem('baton.project', 'acme/ledger-audit');
    localStorage.setItem('baton.place-names', JSON.stringify({'acme/ledger-audit': {name: 'Ledger audit', team: 'Ledger'}}));
    localStorage.setItem('baton.place-owner', 'org_acme/mbr_ben');
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
    const signing = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('member'));
    await signing;
    await TestBed.inject(Router).navigateByUrl('/inbox');
    const service = TestBed.inject(Projects);
    await new Promise((resolve) => setTimeout(resolve));
    expect(service.placeKnown()).toBe(false);
    expect(service.knownName('acme/ledger-audit')).toBeNull();
    expect(localStorage.getItem('baton.place-names')).toBeNull();
    expect(localStorage.getItem('baton.place-owner')).toBe('org_acme/mbr_lea');
  });

  it('names a project as the list or this browser last named it, and by no word of its address while the list loads', async () => {
    localStorage.setItem('baton.place-owner', 'org_acme/mbr_lea');
    localStorage.setItem('baton.place-names', JSON.stringify({'acme/payments': {name: 'Payments', team: 'Payments'}}));
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
    const signing = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('member'));
    await signing;
    await TestBed.inject(Router).navigateByUrl('/projects/acme/eu-fee-launch/live');
    const service = TestBed.inject(Projects);
    const loading = service.load();
    expect(service.knownName('acme/payments')).toBe('Payments');
    expect(service.knownName('acme/eu-fee-launch')).toBeNull();
    // The trail waits for the name in the skeleton tone rather than print eu-fee-launch.
    expect(service.trailStep('acme/eu-fee-launch')).toEqual({label: '', pending: true});
    expect(service.trailStep('acme/payments')).toEqual({label: 'Payments', link: ['/projects', 'acme', 'payments']});
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
    await loading;
    expect(service.knownName('acme/eu-fee-launch')).toBe('EU fee launch');
    expect(service.trailStep('acme/eu-fee-launch')).toEqual({label: 'EU fee launch', link: ['/projects', 'acme', 'eu-fee-launch']});
    // Loaded without the key, the trail shows the address it was given, as an address and with no link.
    expect(service.knownName('acme/renamed')).toBeNull();
    expect(service.trailStep('acme/renamed')).toEqual({label: 'acme/renamed'});
  });

  it('drops a remembered project the reader can no longer see once the list loads', async () => {
    localStorage.setItem('baton.place-owner', 'org_acme/mbr_lea');
    localStorage.setItem('baton.place', 'acme/renamed');
    localStorage.setItem('baton.project', 'acme/renamed');
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
    const signing = TestBed.inject(ConsoleSession).load();
    answer('/v1/me', me('member'));
    await signing;
    await TestBed.inject(Router).navigateByUrl('/inbox');
    const service = TestBed.inject(Projects);
    const loading = service.load();
    answer('/v1/projects', {items: [project('acme/eu-fee-launch', 'EU fee launch')], next_cursor: null});
    await loading;
    expect(service.place()).toEqual({kind: 'project', key: 'acme/eu-fee-launch'});
  });

  it('forgets the place when the reader signs out', async () => {
    localStorage.setItem('baton.place', 'acme/eu-fee-launch');
    localStorage.setItem('baton.place-names', JSON.stringify({'acme/eu-fee-launch': {name: 'EU fee launch', team: 'Payments'}}));
    TestBed.configureTestingModule({providers: consoleProviders([{path: '**', children: []}])});
    const session = TestBed.inject(ConsoleSession);
    const signing = session.load();
    answer('/v1/me', me('member'));
    await signing;
    const out = session.signOut();
    answer('/auth/logout', null, 204);
    await out;
    expect(localStorage.getItem('baton.place')).toBeNull();
    expect(localStorage.getItem('baton.project')).toBeNull();
    expect(localStorage.getItem('baton.place-names')).toBeNull();
  });
});
