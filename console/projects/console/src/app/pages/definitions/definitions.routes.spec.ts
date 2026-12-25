import {TestBed} from '@angular/core/testing';
import {Router, provideRouter, withComponentInputBinding, type ActivatedRouteSnapshot, type Route} from '@angular/router';
import {RouterTestingHarness} from '@angular/router/testing';
import {routes} from '../../app.routes';
import {consoleProviders} from '../../../testing/console-testing';
import {DefinitionPage} from './definition';
import {DefinitionsPage} from './definitions';
import {DefinitionEditor} from './editor';

/** The pages under the shell, as the console routes them, without the shell and its sign-in guard. */
const pages = (): Route[] => routes.find((route) => route.path === '' && route.children)!.children!;

function leaf(): ActivatedRouteSnapshot {
  let route = TestBed.inject(Router).routerState.snapshot.root;
  while (route.firstChild) route = route.firstChild;
  return route;
}

describe('Work types addresses', () => {
  it('open each Work types page with its title, its tab or kind, and the names in its address', async () => {
    TestBed.configureTestingModule({providers: [...consoleProviders(), provideRouter(pages(), withComponentInputBinding())]});
    const harness = await RouterTestingHarness.create();
    const cases: [string, unknown, string, Record<string, string>][] = [
      ['/org/work-types', DefinitionsPage, 'Work types · baton', {tab: 'types'}],
      ['/org/work-types/playbooks', DefinitionsPage, 'Work types · baton', {tab: 'playbooks'}],
      ['/org/work-types/registry', DefinitionsPage, 'Work types · baton', {tab: 'registry'}],
      ['/org/work-types/new', DefinitionEditor, 'Add a type · baton', {kind: 'new-type'}],
      ['/org/work-types/playbooks/new', DefinitionEditor, 'Publish a playbook · baton', {kind: 'new-playbook'}],
      ['/org/work-types/playbooks/org/vendor-due-diligence/publish', DefinitionEditor, 'Publish a playbook version · baton', {kind: 'playbook', namespace: 'org', name: 'vendor-due-diligence'}],
      ['/org/work-types/research/publish', DefinitionEditor, 'Publish a template version · baton', {kind: 'type', key: 'research'}],
      ['/org/work-types/playbooks/baton/market-research', DefinitionPage, 'Playbook · baton', {kind: 'playbook', namespace: 'baton', name: 'market-research'}],
      ['/org/work-types/research', DefinitionPage, 'Work type · baton', {kind: 'type', key: 'research'}],
    ];
    for (const [url, page, title, values] of cases) {
      await harness.navigateByUrl(url);
      const route = leaf();
      expect(route.component, url).toBe(page);
      expect(route.title, url).toBe(title);
      // The data's own keys: the router keeps the resolved title under a symbol beside them.
      expect(Object.fromEntries(Object.entries({...route.data, ...route.params})), url).toEqual(values);
    }
  });
});
