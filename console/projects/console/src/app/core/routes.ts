import {UrlSegment, type UrlMatchResult, type UrlMatcher} from '@angular/router';

/**
 * The console's addresses (console.md, Where everything goes): a project's modules live under
 * `/projects/:org/:project/…`, the organization's pages under `/org/…`, and the reader's own pages at the top. A
 * project key is `org/project` (`acme/eu-fee-launch`), so its two parts are the route's two parameters.
 */

export type ProjectModule = 'overview' | 'work' | 'live' | 'history' | 'settings';

/** `/projects/acme/eu-fee-launch/…rest` as router commands. */
export function projectLink(key: string, ...rest: readonly string[]): string[] {
  return ['/projects', ...key.split('/'), ...rest];
}

/** A project module's home, or Live and History across projects (the place All projects) when there is no key. */
export function moduleLink(module: ProjectModule, key: string | null): string[] {
  if (!key) return module === 'history' ? ['/history'] : ['/live'];
  return module === 'overview' ? projectLink(key) : projectLink(key, module);
}

export const liveLink = (key: string | null) => moduleLink('live', key);
export const inUseLink = (key: string | null) => [...liveLink(key), 'in-use'];
export const historyLink = (key: string | null) => moduleLink('history', key);
export const workLink = (key: string, view?: 'list' | 'plans' | 'milestones') => (view ? projectLink(key, 'work', view) : projectLink(key, 'work'));
export const settingsLink = (key: string, page?: 'members' | 'sources' | 'claim-rules' | 'lessons') =>
  page ? projectLink(key, 'settings', page) : projectLink(key, 'settings');

/** The address of a work type or a playbook in the organization's Work types. */
export const workTypeLink = (key: string) => ['/org/work-types', key];
export const playbookLink = (namespace: string, name: string) => ['/org/work-types/playbooks', namespace, name];
export const teamLink = (id: string) => ['/org/teams', id];

/** The same page of another project: `/projects/acme/eu-fee-launch/live/in-use` becomes Payments' Live, In use. */
export function sameModuleIn(url: string, key: string): string[] | null {
  const path = url.split(/[?#]/)[0];
  const project = projectPathOf(path);
  if (project) return [...projectLink(key), ...project.rest];
  // From All projects, Live and History keep their view in the project.
  const across = /^\/(live|history)(\/.*)?$/.exec(path);
  if (across) return [...projectLink(key, across[1]), ...(across[2] ?? '').split('/').filter(Boolean)];
  return null;
}

/**
 * The pages a project has after its key, longest first: `/projects/<key>/<module…>`. A project key has 2 to 7
 * segments (`acme/payments`, `gitlab.com/group/sub/repo`, D351), so the address is read from its end: the longest
 * module that fits, and the key is the rest. A key whose own last segment is a module word (`acme/live`) is
 * therefore read as that module of the key before it; its Overview opens from the place menu.
 */
const MODULE_PATHS: readonly (readonly string[])[] = [
  ['work', 'list'],
  ['work', 'plans'],
  ['work', 'milestones'],
  ['live', 'in-use'],
  ['settings', 'members'],
  ['settings', 'sources'],
  ['settings', 'claim-rules'],
  ['settings', 'lessons'],
  ['work'],
  ['live'],
  ['history'],
  ['settings'],
  [],
];
const KEY_SEGMENT = /^[a-z0-9._-]+$/;

/** The project key and the module path of the segments after `/projects/`, or null when no key of 2 to 7 fits. */
export function projectKeyOf(segments: readonly string[]): {key: string; rest: string[]} | null {
  for (const module of MODULE_PATHS) {
    const keyLength = segments.length - module.length;
    if (keyLength < 2 || keyLength > 7) continue;
    if (!module.every((word, index) => segments[keyLength + index] === word)) continue;
    const key = segments.slice(0, keyLength);
    if (!key.every((segment) => KEY_SEGMENT.test(segment))) continue;
    return {key: key.join('/'), rest: [...module]};
  }
  return null;
}

/** The project of a console path such as `/projects/gitlab.com/group/repo/live`, or null for any other path. */
export function projectPathOf(path: string): {key: string; rest: string[]} | null {
  const segments = path.split(/[?#]/)[0].split('/').filter(Boolean).map(decodedSegment);
  if (segments[0] !== 'projects') return null;
  return projectKeyOf(segments.slice(1));
}

/** A path segment decoded; raw when it holds no valid escape, as a sign-in link's return_to may ("growth-100%"). */
function decodedSegment(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

/**
 * A route of one project page: `/projects/<key>/<module>` with the whole key, whatever its number of segments. The
 * page reads it from its `org` and `project` inputs as before: the key's first segment and the rest of it.
 */
export function projectMatcher(module: readonly string[]): UrlMatcher {
  return (segments: UrlSegment[]): UrlMatchResult | null => {
    if (segments[0]?.path !== 'projects') return null;
    const found = projectKeyOf(segments.slice(1).map((segment) => segment.path));
    if (!found || found.rest.join('/') !== module.join('/')) return null;
    const [org, ...rest] = found.key.split('/');
    return {consumed: segments, posParams: {org: new UrlSegment(org, {}), project: new UrlSegment(rest.join('/'), {})}};
  };
}

/**
 * The inbox, with or without an item open in its sheet: `/inbox` and `/inbox/:id` are one route, so opening or
 * closing an item keeps the page, its loaded list and the reader's place in it.
 */
export const inboxMatcher: UrlMatcher = (segments: UrlSegment[]): UrlMatchResult | null => {
  if (segments[0]?.path !== 'inbox' || segments.length > 2) return null;
  return {consumed: segments, posParams: segments[1] ? {id: segments[1]} : {}};
};
