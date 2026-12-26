import type {Route} from '@angular/router';
import {firstValueFrom, isObservable} from 'rxjs';
import {registerIcons} from 'baton-ui/core';

let loading: Promise<void> | null = null;

/**
 * Loads the brand's icon table once and registers it for bt-icon. It is a chunk of its own, so the first bundle stays
 * small; main.ts starts it at once, and every page waits for it (withIcons), so no icon draws before it is there.
 */
export function loadIcons(): Promise<void> {
  loading ??= import('../../../../baton-ui/src/brand/icons').then(({ICONS}) => registerIcons(ICONS));
  return loading;
}

/** The routes with each page's loadComponent also waiting for the icon table, the pages under the shell included. */
export function withIcons(routes: Route[], icons: () => Promise<void> = loadIcons): Route[] {
  return routes.map((route) => {
    const load = route.loadComponent;
    const page = () => {
      const loaded = load!();
      return isObservable(loaded) ? firstValueFrom(loaded) : Promise.resolve(loaded);
    };
    return {
      ...route,
      ...(load ? {loadComponent: () => Promise.all([page(), icons()]).then(([component]) => component)} : {}),
      ...(route.children ? {children: withIcons(route.children, icons)} : {}),
    };
  });
}
