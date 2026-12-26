import {Component} from '@angular/core';
import type {Route} from '@angular/router';
import {withIcons} from './icons';

@Component({template: ''})
class Page {}

@Component({template: ''})
class Nested {}

describe('withIcons', () => {
  it('resolves each page only once the icon table is in, the pages under the shell included', async () => {
    let arrived!: () => void;
    const table = new Promise<void>((resolve) => (arrived = resolve));
    const routes: Route[] = withIcons([{path: 'sign-in', loadComponent: () => Promise.resolve(Page)}, {path: '', children: [{path: 'inbox', loadComponent: () => Promise.resolve(Nested)}]}], () => table);
    let ready = false;
    const page = Promise.resolve(routes[0].loadComponent!()).then((component) => {
      ready = true;
      return component;
    });
    const nested = routes[1].children![0].loadComponent!();
    await new Promise((resolve) => setTimeout(resolve));
    expect(ready).toBe(false);
    arrived();
    expect(await page).toBe(Page);
    expect(await nested).toBe(Nested);
  });
});
