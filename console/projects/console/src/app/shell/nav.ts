import {Component, computed, inject, input} from '@angular/core';
import {RouterLink, RouterLinkActive} from '@angular/router';
import {Icon, type IconName} from 'baton-ui/core';
import {ConsoleSession} from '../core/session';
import {InboxCount} from '../core/inbox-count';
import {Projects} from '../core/projects';

interface NavLink {
  readonly label: string;
  readonly icon: IconName;
  readonly link: readonly string[] | string;
  readonly exact?: boolean;
  readonly count?: boolean;
}

/**
 * The sidebar's three groups in the order of a working day: Now, the current project, the organization. The
 * current page has aria-current="page" and the selected background; amber stays for holders.
 */
@Component({
  selector: 'bt-nav',
  imports: [Icon, RouterLink, RouterLinkActive],
  template: `
    @for (group of groups(); track group.heading) {
      <h2 class="group">{{ group.heading }}</h2>
      <ul>
        @for (item of group.links; track item.label) {
          <li>
            <a
              [routerLink]="item.link"
              routerLinkActive="current"
              ariaCurrentWhenActive="page"
              [routerLinkActiveOptions]="{exact: item.exact ?? false}"
            >
              <bt-icon [name]="item.icon" [size]="20" />
              <span class="label">{{ item.label }}</span>
              @if (item.count && inbox.known() && inbox.waiting() > 0) {
                <span class="count" aria-hidden="true">{{ inbox.label() }}</span>
                <span class="vh">, {{ inbox.label() }} waiting</span>
              }
            </a>
          </li>
        }
      </ul>
    }
  `,
  styleUrl: './nav.css',
  host: {'[class.collapsible]': 'collapsible()'},
})
export class Nav {
  /** Collapses to icons between 760 and 1023 px, names shown on hover and focus. */
  readonly collapsible = input(true);
  protected readonly inbox = inject(InboxCount);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);

  protected readonly groups = computed(() => {
    const project = this.projects.current();
    const groups: {heading: string; links: NavLink[]}[] = [
      {
        heading: 'Now',
        links: [
          {label: 'Board', icon: 'radio', link: '/board'},
          {label: 'Inbox', icon: 'inbox', link: '/inbox', count: true},
        ],
      },
    ];
    if (project) {
      const base = ['/p', ...project.key.split('/')];
      groups.push({
        heading: project.name,
        links: [
          {label: 'Overview', icon: 'folder-kanban', link: base, exact: true},
          {label: 'Claims map', icon: 'folder-tree', link: [...base, 'claims']},
          {label: 'Work items', icon: 'list-checks', link: [...base, 'items']},
          {label: 'Plans', icon: 'file-text', link: [...base, 'plans']},
          {label: 'Trace', icon: 'waypoints', link: '/trace'},
          {label: 'Lessons', icon: 'lightbulb', link: [...base, 'lessons']},
          {label: 'Policy', icon: 'sliders-horizontal', link: [...base, 'policy']},
        ],
      });
    }
    groups.push({
      heading: this.session.me()?.organization.name ?? 'Organization',
      links: [
        {label: 'Members', icon: 'users', link: '/members'},
        {label: 'Devices and connectors', icon: 'laptop', link: '/devices'},
        {label: 'Data requests', icon: 'file-lock', link: '/data-requests'},
      ],
    });
    return groups;
  });
}
