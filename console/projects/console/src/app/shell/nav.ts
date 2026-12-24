import {Injectable, computed, inject} from '@angular/core';
import type {NavItem, NavPlace} from 'baton-ui/core';
import {ConsoleSession} from '../core/session';
import {InboxCount} from '../core/inbox-count';
import {Projects, type Place} from '../core/projects';
import {historyLink, liveLink, projectLink} from '../core/routes';
import {TimeControl} from '../core/time-control';

/**
 * The sidebar's three zones (console.md, Navigation): the reader's own links (Inbox with its count, My work, My
 * agents); the place's links (a project's five modules always in the same order, Live and History for All projects,
 * or the organization's pages); and the foot, which leads to the other place. Live and History keep a past
 * moment; every other link opens at now.
 */
@Injectable({providedIn: 'root'})
export class ConsoleNav {
  private readonly inbox = inject(InboxCount);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly time = inject(TimeControl);

  readonly reader = computed(() => this.session.me()?.member.display_name ?? '');
  private readonly organization = computed(() => this.session.me()?.organization.name ?? 'Organization');

  readonly mine = computed<NavItem[]>(() => {
    const waiting = this.inbox.known() ? this.inbox.waiting() : 0;
    const [inbox, ...rest] = OWN_LINKS;
    return [{...inbox, count: waiting || null, countWords: `${this.inbox.label()} waiting`}, ...rest];
  });

  readonly place = computed<NavPlace>(() => {
    const past = this.time.param();
    if (!this.projects.placeKnown()) return {kind: 'all', label: 'Where you work, loading', items: [], loading: true};
    const place = this.projects.place();
    const items = placeLinks(place, {admin: this.session.isAdmin(), asOf: past});
    if (place.kind === 'org') return {kind: 'org', label: `${this.organization()} organization`, items};
    if (place.kind === 'all') return {kind: 'all', label: 'All projects', items};
    const name = this.projects.knownName(place.key);
    return {kind: 'project', label: name ? `Project ${name}` : 'Project, loading', items};
  });

  /** From a project or All projects, the organization; from the organization, back to the last project. */
  readonly foot = computed<NavItem>(() => {
    if (this.projects.place().kind !== 'org') return {label: this.organization(), sub: 'Organization', icon: 'building-2', link: '/org/people'};
    const key = this.projects.lastProjectKey();
    if (!key) return {label: 'Back to All projects', icon: 'arrow-left', link: liveLink(null)};
    const name = this.projects.knownName(key);
    return {label: name ? `Back to ${name}` : 'Back to your last project', icon: 'arrow-left', link: projectLink(key)};
  });

  /** Every link of the three zones, for the command palette's Go to group. */
  readonly all = computed<{readonly item: NavItem; readonly where: string | null}[]>(() => {
    const place = this.place();
    const where = place.kind === 'project' ? this.projects.knownName((this.projects.place() as {key: string}).key) : place.kind === 'all' ? 'All projects' : this.organization();
    return [...this.mine().map((item) => ({item, where: null})), ...place.items.map((item) => ({item, where}))];
  });
}

/** The reader's own three links, the same in every place; the Inbox's count is the shell's. */
export const OWN_LINKS: readonly NavItem[] = [
  {label: 'Inbox', icon: 'inbox', link: '/inbox'},
  {label: 'My work', icon: 'list-checks', link: '/my-work'},
  {label: 'My agents', icon: 'bot', link: '/my-agents'},
];

/**
 * A place's links: a project's five modules always in the same order, Live and History for All projects, the
 * organization's pages (Agents and devices, Data requests and Sign-in for admins). Live and History keep a past
 * moment (`asOf`); every other link opens at now.
 */
export function placeLinks(place: Place, {admin, asOf}: {readonly admin: boolean; readonly asOf?: string | null}): NavItem[] {
  const keep = asOf ? {as_of: asOf} : null;
  if (place.kind === 'org') {
    return [
      {label: 'People', icon: 'users', link: '/org/people'},
      {label: 'Teams', icon: 'users-round', link: '/org/teams'},
      ...(admin ? [{label: 'Agents and devices', icon: 'laptop', link: '/org/devices'} as NavItem] : []),
      {label: 'Work types', icon: 'layers', link: '/org/work-types'},
      ...(admin ? [{label: 'Data requests', icon: 'file-lock', link: '/org/data-requests'} as NavItem] : []),
      ...(admin ? [{label: 'Sign-in', icon: 'key-round', link: '/org/sign-in'} as NavItem] : []),
    ];
  }
  if (place.kind === 'all') {
    return [
      {label: 'Live', icon: 'radio', link: liveLink(null), queryParams: keep},
      {label: 'History', icon: 'history', link: historyLink(null), queryParams: keep},
    ];
  }
  const key = place.key;
  return [
    {label: 'Overview', icon: 'house', link: projectLink(key), exact: true},
    {label: 'Work', icon: 'square-kanban', link: projectLink(key, 'work')},
    {label: 'Live', icon: 'radio', link: liveLink(key), queryParams: keep},
    {label: 'History', icon: 'history', link: historyLink(key), queryParams: keep},
    {label: 'Settings', icon: 'settings', link: projectLink(key, 'settings')},
  ];
}
