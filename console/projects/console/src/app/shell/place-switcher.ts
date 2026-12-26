import {Component, ElementRef, ViewContainerRef, computed, effect, inject, input, signal, untracked, viewChild, type ComponentRef} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {Icon, type Project} from 'baton-ui/core';
import {Directory} from '../core/directory';
import {Projects, projectTile, teamLine} from '../core/projects';
import {sameModuleIn} from '../core/routes';
import {ConsoleSession} from '../core/session';
import type {NewProjectDialog} from '../ui/new-project/new-project-dialog';

const STATE: Record<Project['status'], string> = {active: 'active', paused: 'paused', blocked: 'blocked', done: 'done', archived: 'archived'};

/** A team named "Payments" reads "Payments team"; one already named "Ledger team" keeps its name. */

/**
 * The place switcher, the top of the sidebar's place block (console.md, Navigation): the place's tile, its name and
 * one line under it (the team, the organization's people, or the count of projects), and a chevron. It opens the
 * place menu: Find a project, Your projects, Other projects you can see, All projects (Live and History across the
 * organization), the organization, and New project for a team's leads and admins. Choosing a project keeps the
 * module and its view; a module the new place does not have opens its home. On the rail only the tile shows.
 */
@Component({
  selector: 'bt-place-switcher',
  imports: [Icon, RouterLink],
  template: `
    <button #trigger type="button" class="place-switch" [attr.popovertarget]="panelId" [attr.aria-expanded]="open()" [attr.aria-label]="label()" [attr.data-tip]="rail() ? name() : null">
      @switch (place().kind) {
        @case ('org') {
          <span class="place-tile org" aria-hidden="true"><bt-icon name="building-2" /></span>
        }
        @case ('all') {
          <span class="place-tile" aria-hidden="true"><bt-icon name="layers" /></span>
        }
        @default {
          <span class="place-tile" aria-hidden="true" [attr.data-initials]="tile()"></span>
        }
      }
      @if (projects.placeKnown() && name()) {
        <!-- The space between the two lines is the text's own, so the words read as the button's name says them. -->
        <span class="t"><span class="name">{{ name() }}</span>&ngsp;<span class="sub">{{ sub() }}</span></span>
      } @else {
        <span class="t"><span class="name skel" aria-hidden="true"></span></span>
      }
      <bt-icon class="chev" name="chevron-down" />
    </button>
    <div #panel class="pop place-pop panel-pop" popover="auto" role="dialog" aria-label="Change where you work" [id]="panelId" (toggle)="onToggle($event)">
      <label class="find field"><span class="vh">Find a project</span><input #find type="search" placeholder="Find a project" [value]="filter()" (input)="filter.set(find.value)" /></label>
      @if (!projects.loaded()) {
        <p class="none">Loading your projects…</p>
      } @else if (!yours().length && !others().length) {
        <p class="none">{{ filter() ? 'No project you can see matches “' + filter() + '”.' : 'You cannot see any project yet. Ask an admin to add you to a team.' }}</p>
      }
      @if (yours().length) {
        <p class="grp">Your projects</p>
        @for (project of yours(); track project.id) {
          <button type="button" class="pick" [attr.aria-current]="project.key === placeKey() ? 'true' : null" (click)="choose(project)">
            <span class="place-tile" aria-hidden="true">{{ tileOf(project) }}</span><span class="t"><b>{{ project.name }}</b><span class="sub">{{ teamOf(project) }}, {{ state(project) }}</span></span>
          </button>
        }
      }
      @if (others().length) {
        <p class="grp">Other projects you can see</p>
        @for (project of others(); track project.id) {
          <button type="button" class="pick" [attr.aria-current]="project.key === placeKey() ? 'true' : null" (click)="choose(project)">
            <span class="place-tile" aria-hidden="true">{{ tileOf(project) }}</span><span class="t"><b>{{ project.name }}</b><span class="sub">{{ teamOf(project) }}, {{ state(project) }}</span></span>
          </button>
        }
      }
      <hr />
      <a class="pick" [routerLink]="acrossLink()" [attr.aria-current]="place().kind === 'all' ? 'true' : null" (click)="close()">
        <span class="place-tile" aria-hidden="true"><bt-icon name="layers" /></span><span class="t"><b>All projects</b><span class="sub">Live and History across {{ organization() }}</span></span>
      </a>
      <a class="pick" routerLink="/org/people" [attr.aria-current]="place().kind === 'org' ? 'true' : null" (click)="close()">
        <span class="place-tile org" aria-hidden="true"><bt-icon name="building-2" /></span><span class="t"><b>{{ organization() }} organization</b><span class="sub">People, teams, agents, work types</span></span>
      </a>
      @if (mayCreate()) {
        <hr />
        <button type="button" class="pick" (click)="newProject()"><span class="place-tile" aria-hidden="true"><bt-icon name="folder-plus" /></span><span class="t"><b>New project</b></span></button>
      }
    </div>
  `,
})
export class PlaceSwitcher {
  private static next = 0;
  /** On the rail only the tile shows; its name is the tooltip. */
  readonly rail = input(false);
  protected readonly projects = inject(Projects);
  private readonly router = inject(Router);
  private readonly session = inject(ConsoleSession);
  private readonly directory = inject(Directory);
  private readonly container = inject(ViewContainerRef);
  private dialog: ComponentRef<NewProjectDialog> | null = null;
  protected readonly panelId = `bt-place-${PlaceSwitcher.next++}`;
  protected readonly open = signal(false);
  protected readonly filter = signal('');
  protected readonly place = this.projects.place;
  protected readonly placeKey = this.projects.placeKey;
  private readonly panel = viewChild.required<ElementRef<HTMLElement>>('panel');
  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
  private readonly find = viewChild.required<ElementRef<HTMLInputElement>>('find');

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'the organization');
  protected readonly name = computed(() => {
    const place = this.place();
    if (place.kind === 'org') return this.organization();
    if (place.kind === 'all') return 'All projects';
    return this.projects.current()?.name ?? this.projects.knownName(place.key);
  });
  /** The project's initials, drawn once its name is known; until then the tile is blank. */
  protected readonly tile = computed(() => {
    const name = this.name();
    return name ? projectTile(name) : null;
  });
  /**
   * The button's name: the words it shows, then what it does, as one phrase ("Payments Payments team, change
   * project"). A hidden span would be read with a space before its comma; the tile's initials are drawn by CSS, so the
   * name holds all the text the button shows.
   */
  protected readonly label = computed(() => {
    const action = this.place().kind === 'project' ? 'change project' : 'change where you work';
    if (!this.projects.placeKnown() || !this.name()) return `Where you work, loading, ${action}`;
    const shown = [this.name(), this.sub()].filter(Boolean).join(' ');
    // The organization's line drops the kind word the building tile shows; the name says it after the words shown, so
    // it still starts with them (WCAG 2.5.3): "Acme 8 people, organization, change where you work".
    return this.place().kind === 'org' ? `${shown}, organization, ${action}` : `${shown}, ${action}`;
  });
  /** The line under the name fills in once the projects and the people load; until then it keeps its height. */
  protected readonly sub = computed(() => {
    const place = this.place();
    if (place.kind === 'org') {
      // People as the People page counts them: active people, not import placeholders or removed members.
      const people = this.directory.members().filter((member) => member.kind === 'person' && member.status === 'active').length;
      return people ? `${people} ${people === 1 ? 'person' : 'people'}` : '';
    }
    if (place.kind === 'all') return this.projects.loaded() ? `${this.projects.all().length} in ${this.organization()}` : '';
    const team = this.projects.current()?.team.name ?? this.projects.knownTeam(place.key);
    return team ? teamLine(team) : '';
  });
  /** Admins and a team's leads make projects (R58.1, D186). */
  protected readonly mayCreate = computed(() => {
    const reader = this.session.me()?.member.id;
    return this.session.isAdmin() || this.directory.teams().some((team) => !team.archived && (team.members ?? []).some((one) => one.member.id === reader && one.role === 'lead'));
  });
  private readonly matching = computed(() => {
    const words = this.filter().trim().toLowerCase();
    return this.projects.all().filter((project) => !words || `${project.name} ${project.key} ${project.team.name}`.toLowerCase().includes(words));
  });
  protected readonly yours = computed(() => this.matching().filter((project) => project.your_role !== 'viewer'));
  protected readonly others = computed(() => this.matching().filter((project) => project.your_role === 'viewer'));
  /** All projects opens History when the reader is in History, else Live. */
  protected readonly acrossLink = computed(() => (/\/history(\/|$|\?)/.test(this.router.url) ? '/history' : '/live'));
  protected readonly tileOf = (project: Project) => projectTile(project.name);
  /** A menu row names its team as the place line does: Payments team. */
  protected readonly teamOf = (project: Project) => teamLine(project.team.name);

  constructor() {
    // The organization's line counts its people, which the directory reads.
    effect(() => {
      if (this.place().kind === 'org') untracked(() => void this.directory.load());
    });
  }
  protected readonly state = (project: Project) => STATE[project.status];

  protected onToggle(event: Event): void {
    const open = (event as ToggleEvent).newState === 'open';
    this.open.set(open);
    if (open) {
      this.filter.set('');
      this.find().nativeElement.focus();
      // The teams say whether the reader leads one, for New project.
      void this.directory.load();
    }
  }

  protected close(): void {
    this.panel().nativeElement.hidePopover();
  }

  protected async newProject(): Promise<void> {
    this.close();
    const {NewProjectDialog} = await import('../ui/new-project/new-project-dialog');
    this.dialog ??= this.container.createComponent(NewProjectDialog);
    this.dialog.changeDetectorRef.detectChanges();
    this.dialog.instance.open();
  }

  /** The same module and view in the chosen project; from the reader's own pages or the organization, its Overview. */
  protected async choose(project: Project): Promise<void> {
    this.close();
    this.trigger().nativeElement.focus();
    await this.router.navigate(sameModuleIn(this.router.url, project.key) ?? ['/projects', ...project.key.split('/')]);
  }
}
