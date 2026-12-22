import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {AgentMark, Avatar, Banner, Icon, PageHeader, Rows, Sheet, Skeleton, StateChip, chipFor, type Team, type TeamView} from 'baton-ui';
import {BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {NewProjectDialog} from '../../ui/new-project/new-project-dialog';
import {availabilityWords, canDo, loadWords, teamContext} from './teams-model';

type Row = TeamView['rows'][number];

/**
 * A team (console.md, Teams and a team): who is in it, with which agents, what each can do, and how much room they
 * have. People in name order, never ranked; a person's sheet lists their agents and their away dates.
 */
@Component({
  selector: 'bt-team-page',
  imports: [AgentMark, Avatar, Banner, Icon, NewProjectDialog, PageHeader, RouterLink, Rows, Sheet, Skeleton, StateChip],
  styleUrl: '../../../../../baton-ui/src/styles/screens/teams.css',
  template: `
    <header bt-page-header [heading]="heading()" [context]="context()" [busy]="!view() && !failure()"></header>
    @if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="failure === 404 ? 'No such team' : 'baton could not load the team'">
        {{ failure === 404 ? 'It may have been archived, or the address is wrong. The teams you can see are in Teams.' : 'Nothing changed. Try again in a moment.' }}
        <a actions class="btn" routerLink="/teams">Open Teams</a>
      </bt-banner>
    } @else if (!view()) {
      <section class="card list team-list" btSkeleton>
        <div class="row-list lined">
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="avatar sm"></span><span class="trunc">A person’s name</span></span><span class="cell"><span class="trunc">Role</span></span><span class="cell"><span class="trunc">Agents</span></span><span class="cell"><span class="trunc">What they do</span></span><span class="cell"><span class="trunc">4 of 5</span></span><span class="cell"><span class="trunc">Here</span></span></div>
          }
        </div>
      </section>
    } @else {
      <section class="card list team-list region" aria-labelledby="tm-t">
        <header><div class="t"><h2 class="title" id="tm-t">People</h2><p class="meta">Open counts the items and steps each takes on at once; nobody is ranked</p></div></header>
        <div class="row-head" aria-hidden="true"><span>Person</span><span>Role</span><span>Agents</span><span>Can do</span><span class="end">Open</span><span>Availability</span></div>
        <div class="row-list lined" btRows>
          @for (row of people(); track row.member.id) {
            <div class="row-item" [class.is-selected]="open()?.member?.id === row.member.id">
              <span class="cell"><bt-avatar size="sm" [name]="row.member.display_name" /><button class="row-link" type="button" (click)="openPerson(row)">{{ row.member.display_name }}@if (row.member.id === readerId()) {<span class="muted"> (you)</span>}</button></span>
              <span class="cell" data-label="Role"><span class="trunc">{{ row.role === 'lead' ? 'Lead' : 'Member' }}</span></span>
              <span class="cell" data-label="Agents">
                @if (row.agents.length) {
                  <bt-agent-mark [person]="row.member.display_name" [agent]="agent(row)" />
                  <span class="trunc">{{ row.agents.length }} {{ row.agents.length === 1 ? 'agent' : 'agents' }}<span class="vh">: {{ agent(row) }}</span></span>
                } @else {
                  <span class="trunc muted">No agent</span>
                }
              </span>
              <span class="cell" data-label="Can do"><span class="trunc">{{ canDo(row.capabilities) }}</span></span>
              <span class="cell end" data-label="Open"><span class="capacity" [class.over]="room(row).over">{{ room(row).text }}</span></span>
              <span class="cell" data-label="Availability" [class.warn-text]="away(row).away">
                @if (away(row).away) {
                  <bt-icon name="plane" class="inherit" />
                }
                <span class="trunc">{{ away(row).text }}</span>
              </span>
            </div>
          }
        </div>
      </section>

      <section class="card list region team-projects" aria-labelledby="tp-t">
        <header><div class="t"><h2 class="title" id="tp-t">Projects</h2><p class="meta">The projects {{ view()!.team.name }} owns</p></div></header>
        <div class="row-list lined" btRows>
          @for (project of owned(); track project.id) {
            <div class="row-item">
              <span class="cell"><bt-icon name="folder-kanban" /><a class="row-link" [routerLink]="['/p', project.key.split('/')[0], project.key.split('/')[1]]">{{ project.name }}</a></span>
              <span class="cell quiet"><span class="trunc">{{ project.milestone ? 'Next: ' + project.milestone : 'No milestone yet' }}</span></span>
              <span class="cell end">
                @if (chip(project.status); as state) {
                  <bt-state-chip [group]="state.group" [state]="state.state" />
                }
              </span>
            </div>
          } @empty {
            <div class="row-item"><span class="cell quiet"><span class="trunc">No project yet</span></span></div>
          }
        </div>
        @if (mayCreate()) {
          <footer><button type="button" class="btn" (click)="newProject.open()"><bt-icon name="folder-plus" />New project</button></footer>
        }
      </section>
      <bt-new-project-dialog #newProject [team]="asTeam()" />

      <bt-sheet [open]="!!open()" (closed)="open.set(null)">
        @if (open(); as person) {
          <bt-avatar sheet-mark [name]="person.member.display_name" />
        }
        <span sheet-title>{{ open()?.member?.display_name ?? 'A person' }}</span>
        @if (open(); as person) {
          <p sheet-context class="context">{{ person.role === 'lead' ? 'Lead' : 'Member' }} of the {{ view()!.team.name }} team, {{ canDo(person.capabilities).toLowerCase() }}</p>
        }
        @if (open(); as person) {
          <section aria-labelledby="pa-t">
            <h3 id="pa-t">Agents</h3>
            @if (person.agents.length) {
              <div class="agent-rows">
                @for (agent of person.agents; track agent.agent.id) {
                  <div class="agent-row">
                    <bt-agent-mark [person]="person.member.display_name" [agent]="agent.agent.label" />
                    <div class="t">
                      <span class="strong">{{ agent.agent.label }}</span>
                      <span class="meta">{{ agent.live_sessions.length ? 'Working now' : 'No live session' }}{{ agent.agent.capabilities?.length ? ', can do ' + canDo(agent.agent.capabilities!).toLowerCase() : '' }}</span>
                    </div>
                  </div>
                }
              </div>
            } @else {
              <p class="muted">No agent yet. Agents appear once they work for {{ person.member.display_name }}.</p>
            }
          </section>
          <section aria-labelledby="pr-t">
            <h3 id="pr-t">Room</h3>
            <dl class="facts">
              <dt>Open</dt>
              <dd [class.warn-text]="room(person).over">{{ room(person).text }}</dd>
              <dt>Availability</dt>
              <dd [class.warn-text]="away(person).away">{{ away(person).text }}</dd>
            </dl>
          </section>
        }
      </bt-sheet>
    }
  `,
})
export class TeamPage {
  /** Route parameter: the team's id. */
  readonly team = input.required<string>();
  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly router = inject(Router);
  protected readonly view = signal<TeamView | null>(null);
  protected readonly failure = signal<number | null>(null);
  protected readonly open = signal<Row | null>(null);
  protected readonly canDo = canDo;
  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);

  protected readonly heading = computed(() => (this.view() ? `${this.view()!.team.name} team` : 'Team'));
  protected readonly context = computed(() => {
    const view = this.view();
    if (this.failure()) return 'The team could not load';
    if (!view) return 'Loading the team…';
    return teamContext(view, this.projects.all());
  });
  protected readonly people = computed(() => [...(this.view()?.rows ?? [])].sort((a, b) => a.member.display_name.localeCompare(b.member.display_name)));
  protected readonly owned = computed(() => this.projects.all().filter((project) => project.team?.id === this.view()?.team.id));
  /** A team's leads make its projects, and so do the organization's admins (R58.1, D186). */
  protected readonly mayCreate = computed(() => this.session.isAdmin() || !!this.view()?.rows.some((row) => row.member.id === this.readerId() && row.role === 'lead'));
  /** The team as the New project dialog names it, with who leads it. */
  protected readonly asTeam = computed<Team | null>(() => {
    const view = this.view();
    return view ? ({id: view.team.id, name: view.team.name, archived: false, version: 1, members: view.rows.map((row) => ({member: row.member, role: row.role}))} as Team) : null;
  });

  constructor() {
    effect(() => {
      const team = this.team();
      untracked(() => void this.load(team));
    });
  }

  private async load(team: string): Promise<void> {
    this.failure.set(null);
    try {
      this.view.set(await firstValueFrom(this.api.get('/v1/reports/team', {query: {team}})) as TeamView);
    } catch (error) {
      this.failure.set(toApiError(error).status || 500);
    }
  }

  protected openPerson(row: Row): void {
    this.open.set(row);
  }

  /** "Claude and Claude Code": the person's agents by name, for the row's agent mark and its spoken text. */
  protected agent(row: Row): string {
    const names = row.agents.map((one) => one.agent.label);
    return names.length <= 1 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`;
  }

  protected room(row: Row) {
    return loadWords(row.load);
  }

  protected away(row: Row) {
    return availabilityWords(row.availability);
  }

  protected chip(status: string) {
    return chipFor('project', status);
  }
}
