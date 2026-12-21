import {Component, ElementRef, computed, inject, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {Icon, StateChip, chipFor, type Project} from 'baton-ui/core';
import {Projects} from '../core/projects';

/**
 * The header's project switcher: the projects the reader can see with their status, their own first, and a filter
 * field. Choosing one keeps the page: a project page opens the same page of the new project; the board and the
 * organization pages simply follow it.
 */
@Component({
  selector: 'bt-project-switcher',
  imports: [Icon, StateChip],
  template: `
    <button
      #trigger
      type="button"
      class="switcher"
      [attr.commandfor]="panelId"
      command="toggle-popover"
      [attr.aria-expanded]="open()"
    >
      <!-- The name is the visible text with its context: "Project: acme/payments. Change project", or the project's
           name on a phone, where the key does not fit (WCAG 2.5.3 label in name). -->
      <bt-icon name="folder-kanban" />
      @if (current(); as project) {
        <span class="vh">Project: </span>
        <code class="key">{{ project.key }}</code>
        <span class="short">{{ project.name }}</span>
        <span class="vh">. Change project</span>
      } @else {
        <span class="choose">Choose a project</span>
      }
      <bt-icon name="chevron-down" />
    </button>
    <dialog #panel class="panel-pop" popover="auto" [id]="panelId" aria-label="Projects" (toggle)="onToggle($event)">
      <div class="filter">
        <label class="vh" [for]="filterId">Filter projects</label>
        <input #filterField type="search" [id]="filterId" placeholder="Filter projects" [value]="filter()" (input)="filter.set(filterField.value)" (keydown.arrowdown)="focusFirst($event)" />
      </div>
      @if (shown().length) {
        <ul>
          @for (project of shown(); track project.id) {
            <li>
              <button type="button" class="project" [attr.aria-current]="project.id === current()?.id ? 'true' : null" (click)="choose(project)">
                <span class="names"><span class="name">{{ project.name }}</span><code class="pkey">{{ project.key }}</code></span>
                @if (chip(project); as state) {
                  <bt-state-chip [group]="state.group" [state]="state.state" />
                }
              </button>
            </li>
          }
        </ul>
      } @else if (projects.loaded()) {
        <p class="none">{{ filter() ? 'No project you can see matches “' + filter() + '”.' : 'You cannot see any project yet. Ask an admin to add you to a team.' }}</p>
      } @else {
        <p class="none">Loading your projects…</p>
      }
    </dialog>
  `,
  styleUrls: ['./popover.css', './project-switcher.css'],
})
export class ProjectSwitcher {
  private static next = 0;
  protected readonly projects = inject(Projects);
  private readonly router = inject(Router);
  protected readonly panelId = `bt-projects-${ProjectSwitcher.next++}`;
  protected readonly filterId = `${this.panelId}-filter`;
  protected readonly open = signal(false);
  protected readonly filter = signal('');
  protected readonly current = this.projects.current;
  protected readonly chip = (project: Project) => chipFor('project', project.status);
  private readonly panel = viewChild.required<ElementRef<HTMLElement>>('panel');
  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
  private readonly filterField = viewChild.required<ElementRef<HTMLInputElement>>('filterField');

  protected readonly shown = computed(() => {
    const words = this.filter().trim().toLowerCase();
    return this.projects.all().filter((project) => !words || `${project.name} ${project.key}`.toLowerCase().includes(words));
  });

  protected onToggle(event: Event): void {
    const open = (event as ToggleEvent).newState === 'open';
    this.open.set(open);
    if (open) {
      this.filter.set('');
      this.filterField().nativeElement.focus();
    }
  }

  protected focusFirst(event: Event): void {
    event.preventDefault();
    this.panel().nativeElement.querySelector<HTMLButtonElement>('button.project')?.focus();
  }

  protected async choose(project: Project): Promise<void> {
    this.panel().nativeElement.hidePopover();
    this.trigger().nativeElement.focus();
    const url = this.router.url.split('?')[0];
    const inProject = /^\/p\/[^/]+\/[^/]+(\/[^/]+)?/.exec(url);
    this.projects.follow(project.key);
    if (inProject) await this.router.navigate(['/p', ...project.key.split('/'), ...(inProject[1] ? [inProject[1].slice(1)] : [])]);
  }
}
