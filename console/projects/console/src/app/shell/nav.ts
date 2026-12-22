import {Injectable, computed, inject} from '@angular/core';
import type {NavGroup, NavItem} from 'baton-ui/core';
import {ConsoleSession} from '../core/session';
import {InboxCount} from '../core/inbox-count';
import {Projects} from '../core/projects';
import {TimeControl} from '../core/time-control';

/**
 * The sidebar's groups in the order of a working day (DESIGN.md, Navigation): Now (Board, My work, Inbox), the
 * current project (Overview, Work, Plans, Claims map, Trace, Lessons, Policy) and the organization. The organization
 * group starts closed for members. The board, the claims map and the trace keep a past moment; every other link
 * opens at now.
 */
@Injectable({providedIn: 'root'})
export class ConsoleNav {
  private readonly inbox = inject(InboxCount);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly time = inject(TimeControl);

  readonly groups = computed<NavGroup[]>(() => {
    const past = this.time.param();
    const keep = past ? {as_of: past} : null;
    const waiting = this.inbox.known() ? this.inbox.waiting() : 0;
    const now: NavItem[] = [
      {label: 'Board', icon: 'radio', link: '/board', queryParams: keep},
      {label: 'My work', icon: 'square-kanban', link: '/work'},
      {label: 'Inbox', icon: 'inbox', link: '/inbox', count: waiting || null, countWords: `${this.inbox.label()} waiting`},
    ];
    const groups: NavGroup[] = [{id: 'now', heading: 'Now', items: now}];
    const project = this.projects.current();
    if (project) {
      const base = ['/p', ...project.key.split('/')];
      groups.push({
        id: 'project',
        heading: project.name,
        collapsible: true,
        items: [
          {label: 'Overview', icon: 'folder-kanban', link: base, exact: true},
          {label: 'Work', icon: 'list-checks', link: [...base, 'work']},
          {label: 'Plans', icon: 'file-text', link: [...base, 'plans']},
          {label: 'Claims map', icon: 'folder-tree', link: [...base, 'claims'], queryParams: keep},
          {label: 'Trace', icon: 'waypoints', link: '/trace', queryParams: keep},
          {label: 'Lessons', icon: 'lightbulb', link: [...base, 'lessons']},
          {label: 'Policy', icon: 'sliders-horizontal', link: [...base, 'policy']},
        ],
      });
    }
    const admin = this.session.isAdmin();
    groups.push({
      id: 'org',
      heading: this.session.me()?.organization.name ?? 'Organization',
      collapsible: true,
      openByDefault: admin,
      items: [
        {label: 'Teams', icon: 'users-round', link: '/teams'},
        {label: 'Members', icon: 'users', link: '/members'},
        {label: 'Devices and connectors', icon: 'laptop', link: '/devices'},
        {label: 'Data requests', icon: 'file-lock', link: '/data-requests'},
        {label: 'Types and playbooks', icon: 'layers', link: '/definitions'},
      ],
    });
    return groups;
  });
}
