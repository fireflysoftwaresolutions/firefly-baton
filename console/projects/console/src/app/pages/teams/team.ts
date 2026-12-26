import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {AgentMark, Avatar, Banner, Icon, PageHeader, Rows, Sheet, Skeleton, StateChip, Term, agentListName, chipFor, listOf, type Team, type TeamView, type Trail} from 'baton-ui';
import {BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {projectLink} from '../../core/routes';
import {ConsoleSession} from '../../core/session';
import {NewProjectDialog} from '../../ui/new-project/new-project-dialog';
import {agentLine, availabilityWords, canDo, loadWords, teamContext, withoutDirect} from './teams-model';

type Row = TeamView['rows'][number];

/**
 * A team (console.md, Teams and a team): who is in it, with which agents, what each can do, and how much room they
 * have. People in name order, never ranked; a person's sheet lists their agents and their away dates.
 */
@Component({
  selector: 'bt-team-page',
  imports: [AgentMark, Avatar, Banner, Icon, NewProjectDialog, PageHeader, RouterLink, Rows, Sheet, Skeleton, StateChip, Term],
  styleUrl: '../../../../../baton-ui/src/styles/screens/teams.css',
  template: `
    <header bt-page-header [heading]="heading()" [trail]="orgTrail()" [context]="context()" [busy]="!view() && !failure()"></header>
    @if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="failure === 404 ? 'No such team' : 'baton could not load the team'">
        {{ failure === 404 ? 'It may have been archived, or the address is wrong. The teams you can see are in Teams.' : 'Nothing changed. Try again in a moment.' }}
        <a actions class="btn" routerLink="/org/teams">Open Teams</a>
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
      <!-- The columns explain themselves in their tips (D588), on heads the keyboard reaches; a screen reader hears the
           same words with the list, and on a head as its description. -->
      <section class="card list team-list region" aria-labelledby="tm-t" aria-describedby="tm-d">
        <header><div class="t"><h2 class="title" id="tm-t">People</h2><p class="meta">{{ peopleMeta() }}</p></div></header>
        <p class="vh" id="tm-d"><span id="tm-d-agents">Agents: {{ agentsTip }}.</span>&ngsp;<span id="tm-d-open">Open: {{ openTip }}.</span></p>
        <div class="row-head"><span aria-hidden="true">Person</span><span aria-hidden="true">Role</span><span><bt-term [hint]="agentsTip" describedBy="tm-d-agents">Agents</bt-term></span><span aria-hidden="true">Can do</span><span class="end"><bt-term [hint]="openTip" describedBy="tm-d-open">Open</bt-term></span><span aria-hidden="true">Availability</span></div>
        <div class="row-list lined" btRows>
          @for (row of people(); track row.member.id) {
            <div class="row-item" [class.is-selected]="open()?.member?.id === row.member.id">
              <span class="cell"><bt-avatar size="sm" [name]="row.member.display_name" /><button class="row-link" type="button" (click)="openPerson(row)">{{ row.member.display_name }}@if (row.member.id === readerId()) {<span class="muted"> (you)</span>}</button></span>
              <span class="cell" data-label="Role"><span class="trunc">{{ row.role === 'lead' ? 'Lead' : 'Member' }}</span></span>
              <!-- On a phone the head is hidden: Agents and Open label their cells as terms the keyboard and a tap reach. -->
              <span class="cell" data-label="Agents">
                <bt-term class="cell-term" [hint]="agentsTip" describedBy="tm-d-agents">Agents</bt-term>
                @if (row.agents.length) {
                  <bt-agent-mark [person]="row.member.display_name" [agent]="agent(row)" />
                  <span class="trunc" [attr.data-tip]="agent(row)">{{ agent(row) }}</span>
                } @else {
                  <span class="trunc muted">No agent in these projects</span>
                }
              </span>
              <span class="cell" data-label="Can do"><span class="trunc">{{ canDo(row.capabilities) }}</span></span>
              <span class="cell end" data-label="Open"><bt-term class="cell-term" [hint]="openTip" describedBy="tm-d-open">Open</bt-term><span class="capacity" [class.over]="room(row).over">{{ room(row).text }}</span></span>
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
              <span class="cell"><bt-icon name="folder-kanban" /><a class="row-link" [routerLink]="projectLink(project.key)">{{ project.name }}</a></span>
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
            <h3 id="pa-t">Their agents in the team’s projects</h3>
            @if (person.agents.length) {
              <div class="agent-rows">
                @for (agent of agentsOf(person); track agent.agent.id) {
                  <div class="agent-row">
                    <bt-agent-mark [person]="person.member.display_name" [agent]="named(agent.agent)" />
                    <div class="t">
                      <span class="strong">{{ named(agent.agent) }}</span>
                      <span class="meta">{{ agent.live_sessions.length ? 'Working now' : 'No live session' }}</span>
                      @if (agentLine(agent.agent); as line) {
                        <span class="meta">{{ line }}</span>
                      }
                    </div>
                  </div>
                }
              </div>
            } @else {
              <p class="muted">No agent in these projects. Agents appear once they work for {{ person.member.display_name }} in a project of the team.</p>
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
  /** An object page's trail: the organization, then Teams (console.md, Screen anatomy). */
  protected readonly projectLink = projectLink;
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, link: '/org/people'}, {label: 'Teams', link: '/org/teams'}]);
  /** Route parameter: the team's id. */
  readonly team = input.required<string>();
  private readonly api = inject(BatonApi);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  protected readonly view = signal<TeamView | null>(null);
  protected readonly failure = signal<number | null>(null);
  protected readonly open = signal<Row | null>(null);
  protected readonly canDo = canDo;
  protected readonly agentLine = agentLine;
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
  /** "Who works in the team’s 3 projects": what the list is, in one line under its title. */
  protected readonly peopleMeta = computed(() => {
    // The projects the context line counts: an archived one has nobody working in it.
    const projects = this.owned().filter((project) => project.status !== 'archived').length;
    if (!projects) return 'Who is in the team';
    return projects === 1 ? 'Who works in the team’s project' : `Who works in the team’s ${projects} projects`;
  });
  protected readonly agentsTip = 'Agents that worked in, or have open work in, the team’s projects';
  protected readonly openTip = 'Open items and steps of each person and their agents, of what they take on at once';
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
      this.view.set(withoutDirect((await firstValueFrom(this.api.get('/v1/reports/team', {query: {team}}))) as TeamView));
    } catch (error) {
      this.failure.set(toApiError(error).status || 500);
    }
  }

  protected openPerson(row: Row): void {
    this.open.set(row);
  }

  /** An agent by its own label and where it runs, as My agents and People name it (R46.9, AC-434). */
  protected readonly named = agentListName;

  /** The person's agents in the team's projects, the chat agent first, then by name (console.md, a team). */
  protected agentsOf(row: Row): Row['agents'] {
    const chat = (one: Row['agents'][number]) => (one.agent.device?.kind === 'connector' ? 0 : 1);
    return [...row.agents].sort((a, b) => chat(a) - chat(b) || agentListName(a.agent).localeCompare(agentListName(b.agent)));
  }

  /** "Claude Cowork and Claude Code on lea-mbp": the person's agents in the team's projects, by name. */
  protected agent(row: Row): string {
    return listOf(this.agentsOf(row).map((one) => agentListName(one.agent)));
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
