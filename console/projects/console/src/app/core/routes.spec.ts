import {Component, input} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {Router, provideRouter, withComponentInputBinding} from '@angular/router';
import {RouterTestingHarness} from '@angular/router/testing';
import {projectKeyOf, projectLink, projectMatcher} from './routes';

@Component({selector: 'bt-stub-page', template: '{{ org() }}/{{ project() }}'})
class Stub {
  readonly org = input<string>();
  readonly project = input<string>();
}

// Project keys have 2 to 7 segments (`acme/payments`, `gitlab.com/group/sub/repo`), so a project's address is the
// whole key, then its module (D351).
describe('project addresses', () => {
  it('splits an address into the whole key and the module after it', () => {
    expect(projectKeyOf(['acme', 'payments', 'live', 'in-use'])).toEqual({key: 'acme/payments', rest: ['live', 'in-use']});
    expect(projectKeyOf(['acme', 'payments', 'history', 'standup'])).toEqual({key: 'acme/payments', rest: ['history', 'standup']});
    expect(projectKeyOf(['gitlab.com', 'group', 'sub', 'repo', 'work', 'list'])).toEqual({key: 'gitlab.com/group/sub/repo', rest: ['work', 'list']});
    expect(projectKeyOf(['gitlab.com', 'group', 'repo'])).toEqual({key: 'gitlab.com/group/repo', rest: []});
    expect(projectKeyOf(['acme'])).toBeNull();
    expect(projectKeyOf(['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'])).toBeNull();
  });

  it('routes a key of more than two segments whole to its module, with the key in the page’s inputs', async () => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter(
          [
            {matcher: projectMatcher([]), component: Stub, data: {module: 'overview'}},
            {matcher: projectMatcher(['live']), component: Stub, data: {module: 'live'}},
            {matcher: projectMatcher(['work', 'list']), component: Stub, data: {module: 'list'}},
          ],
          // The pages read the key from their inputs, as the console's router config binds them.
          withComponentInputBinding(),
        ),
      ],
    });
    const harness = await RouterTestingHarness.create();
    const live = await harness.navigateByUrl('/projects/gitlab.com/group/repo/live', Stub);
    expect(harness.routeNativeElement?.textContent).toBe('gitlab.com/group/repo');
    expect(TestBed.inject(Router).routerState.snapshot.root.firstChild?.data['module']).toBe('live');
    expect(live).toBeTruthy();
    await harness.navigateByUrl('/projects/gitlab.com/group/sub/repo/work/list', Stub);
    expect(TestBed.inject(Router).routerState.snapshot.root.firstChild?.data['module']).toBe('list');
    expect(harness.routeNativeElement?.textContent).toBe('gitlab.com/group/sub/repo');
    await harness.navigateByUrl('/projects/acme/payments', Stub);
    expect(TestBed.inject(Router).routerState.snapshot.root.firstChild?.data['module']).toBe('overview');
    expect(projectLink('gitlab.com/group/repo', 'live')).toEqual(['/projects', 'gitlab.com', 'group', 'repo', 'live']);
  });
});
