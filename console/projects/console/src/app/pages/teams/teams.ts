import {Component, computed, inject, signal} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Banner, PageHeader, Rows, Skeleton, TeamMark, type Team, type Trail} from 'baton-ui';
import {BatonApi, type ApiError, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {teamsContext} from './teams-model';

/** Teams (console.md, Teams and a team): which teams the organization has, who leads each, and what they own. */
@Component({
  selector: 'bt-teams-page',
  imports: [CopyDetails, Banner, PageHeader, RouterLink, Rows, Skeleton, TeamMark],
  styleUrl: '../../../../../baton-ui/src/styles/screens/teams.css',
  template: `
    <header bt-page-header heading="Teams" [trail]="orgTrail()" [context]="context()" [busy]="!teams() && !failed()"></header>
    @if (failed()) {
      <bt-banner tone="danger" live="alert" heading="baton could not load the teams">
        Nothing changed. Try again in a moment.
        <button actions type="button" class="btn" (click)="load()">Try again</button>
        <bt-copy-details actions [failure]="failed()" />
      </bt-banner>
    } @else if (!teams()) {
      <section class="card list teams-list" btSkeleton>
        <div class="row-list lined">
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="trunc">A team</span></span><span class="cell"><span class="trunc">Its lead</span></span><span class="cell"><span class="trunc">People</span></span><span class="cell"><span class="trunc">Projects</span></span><span class="cell"><span class="trunc">Its projects</span></span></div>
          }
        </div>
      </section>
    } @else {
      <section class="card list teams-list" aria-labelledby="teams-t">
        <header><div class="t"><h2 class="title" id="teams-t">Teams</h2><p class="meta">In name order; a team owns its projects and shares their work</p></div></header>
        <div class="row-head" aria-hidden="true"><span>Team</span><span>Led by</span><span>People</span><span>Projects</span><span>Owns</span></div>
        <div class="row-list lined" btRows>
          @for (team of rows(); track team.id) {
            <div class="row-item">
              <span class="cell"><bt-team-mark [name]="team.name" /><a class="row-link" [routerLink]="['/org/teams', team.id]">{{ team.name }}</a></span>
              <span class="cell" data-label="Led by"><span class="trunc" [class.quiet-text]="!team.leads">{{ team.leads || 'Nobody yet' }}</span></span>
              <span class="cell" data-label="People"><span class="trunc">{{ team.people }}</span></span>
              <span class="cell" data-label="Projects"><span class="trunc">{{ team.projectCount }}</span></span>
              <span class="cell quiet" data-label="Owns"><span class="trunc">{{ team.projects || 'No project yet' }}</span></span>
            </div>
          }
        </div>
      </section>
    }
  `,
})
export class TeamsPage {
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, icon: 'building-2'}]);
  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  protected readonly teams = signal<readonly Team[] | null>(null);
  protected readonly failed = signal<ApiError | null>(null);

  protected readonly context = computed(() => {
    const teams = this.teams();
    if (this.failed()) return 'The teams could not load';
    if (!teams) return 'Loading the teams…';
    return teamsContext(teams, this.session.me()?.organization.name ?? 'your organization');
  });
  protected readonly rows = computed(() =>
    (this.teams() ?? [])
      .filter((team) => !team.archived)
      .map((team) => {
        const owned = this.projects.all().filter((project) => project.team?.id === team.id && project.status !== 'archived');
        const members = team.members ?? [];
        return {
          id: team.id,
          name: team.name,
          leads: members.filter((one) => one.role === 'lead').map((one) => one.member.display_name).join(', '),
          people: `${members.length} ${members.length === 1 ? 'person' : 'people'}`,
          projectCount: `${owned.length}`,
          projects: owned.map((project) => project.name).join(', '),
        };
      })
      .sort((a, b) => a.name.localeCompare(b.name)),
  );

  constructor() {
    void this.load();
  }

  protected async load(): Promise<void> {
    this.failed.set(null);
    try {
      const page = await firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}}));
      this.teams.set(page.items);
    } catch (error) {
      this.failed.set(toApiError(error));
    }
  }
}
