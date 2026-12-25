import {Component, ElementRef, Injector, afterNextRender, computed, effect, inject, signal, untracked, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {BusyButton, CopyDetails, AgentMark, Avatar, Banner, FailureLine, Icon, PageHeader, ReasonDialog, Rows, Skeleton, Toasts, possessive, saidFor, type ProjectGrant, type ReasonDialogResult, type Said, type Team} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {ProjectPageBase} from './project-tabs';
import {ProjectUnavailable} from '../../ui/project-unavailable';
import {SettingsTabs} from './settings-tabs';
import {memberRows, membersContext, type MemberRow} from './tabs-model';

/**
 * Who may work in a project (console.md, Project pages): each person with their role and where it comes from, the
 * owning team or a grant, and their agents. Maintainers grant a role to someone outside the team, with a reason,
 * and revoke a grant.
 */
@Component({
  selector: 'bt-project-members',
  imports: [BusyButton, CopyDetails, AgentMark, Avatar, Banner, FailureLine, Icon, PageHeader, ProjectUnavailable, SettingsTabs, ReasonDialog, Rows, Skeleton],
  styleUrl: '../../../../../baton-ui/src/styles/screens/projects.css',
  template: `
    <header bt-page-header heading="Project settings" [trail]="trail()" [context]="context()" [busy]="!unavailable() && !rows() && !failure()">
      @if (maintainer() && !archived() && rows()) {
        <button class="btn primary" type="button" (click)="openGrant()"><bt-icon name="user-plus" />Grant a role</button>
      }
    </header>
    @if (!unavailable()) {
      <bt-settings-tabs [project]="key()" current="members" />
    }

    @if (unavailable(); as gone) {
      <bt-project-unavailable [state]="gone" [name]="name()" />
    } @else if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="'baton could not load who works in ' + name()">
        Nothing changed. Try again in a moment.
        <button actions type="button" class="btn" (click)="reload()">Try again</button>
        <bt-copy-details actions [failure]="failure" />
      </bt-banner>
    } @else if (rows(); as rows) {
      <section class="card list members-list" [attr.aria-label]="'Members of ' + name()">
        <div class="row-head" aria-hidden="true"><span>Person</span><span>Role</span><span>From</span><span>Agents</span><span></span></div>
        <div class="row-list lined" btRows>
          @for (row of rows; track row.member.id) {
            <div class="row-item">
              <span class="cell"><bt-avatar size="sm" [name]="row.member.display_name" /><span class="trunc">{{ row.member.display_name }}@if (row.member.id === readerId()) {<span class="muted"> (you)</span>}</span></span>
              <span class="cell" data-label="Role"><span class="trunc">{{ row.role }}</span></span>
              <span class="cell quiet" data-label="From"><span class="trunc">{{ row.from }}</span></span>
              <span class="cell" data-label="Agents">
                @if (agentsOf(row); as agents) {
                  @if (agents.length) {
                    <bt-agent-mark [person]="row.member.display_name" [agent]="agents[0]" />
                    <span class="trunc">{{ agents.join(', ') }}</span>
                  } @else {
                    <span class="trunc quiet-text">No agents</span>
                  }
                }
              </span>
              <span class="cell end">
                @if (row.grant && maintainer() && !archived()) {
                  <button class="btn quiet icon reveal" type="button" [attr.aria-label]="'Revoke ' + possessive(row.member.display_name) + ' grant'" data-tip="Revoke the grant" (click)="askRevoke(row)"><bt-icon name="user-x" /></button>
                }
              </span>
            </div>
          }
        </div>
      </section>
      <p class="meta below">Roles from the team change in the {{ teamName() }} team. A grant adds one person with a reason; it stays if the project moves to another team.</p>
    } @else {
      <section class="card list members-list" btSkeleton aria-label="Loading the members">
        <div class="row-list lined">
          @for (row of [1, 2, 3]; track row) {
            <div class="row-item"><span class="cell"><span class="avatar sm"></span><span class="trunc">A person’s name</span></span><span class="cell"><span class="trunc">Contributor</span></span><span class="cell"><span class="trunc">Member of the team</span></span><span class="cell"><span class="trunc">Claude</span></span><span class="cell"></span></div>
          }
        </div>
      </section>
    }

    <dialog #grant aria-labelledby="mb-grant-t" (cancel)="busy() && $event.preventDefault()" (close)="grantError.set(null)">
      <form class="dlg" novalidate (submit)="sendGrant($event)">
        <h1 id="mb-grant-t">Grant a role in {{ name() }}</h1>
        <label class="field">Person
          <select #person autofocus>
            @for (one of outsiders(); track one.id) {
              <option [value]="one.id">{{ one.display_name }}</option>
            }
          </select>
        </label>
        <label class="field">Role
          <select #role>
            <option value="contributor">Contributor: works and takes work</option>
            <option value="maintainer">Maintainer: also changes settings and milestones</option>
            <option value="viewer">Viewer: reads only</option>
          </select>
        </label>
        <label class="field">Why, shown to them and in the journal<textarea #why minlength="10" maxlength="500" (input)="grantReason.set(why.value)"></textarea><span class="counter" [attr.data-short]="grantReason().trim().length < 10">{{ grantReason().trim().length < 10 ? (10 - grantReason().trim().length) + ' more characters' : (500 - grantReason().trim().length) + ' left' }}</span></label>
        @if (grantError(); as error) {
          <p class="field"><span class="error"><bt-icon name="circle-x" /><bt-failure-line [said]="error" /></span></p>
        }
        <div class="actions">
          <button class="btn" type="button" [disabled]="busy()" (click)="grantDialog().nativeElement.close()">Cancel</button>
          <button class="btn primary" type="submit" [disabled]="grantReason().trim().length < 10 || !outsiders().length" [btBusy]="busy()">{{ busy() ? 'Granting…' : 'Grant the role' }}</button>
        </div>
      </form>
    </dialog>

    @if (revoking(); as row) {
      <bt-reason-dialog
        #revoke
        [heading]="'Revoke ' + possessive(row.member.display_name) + ' role in ' + name() + '?'"
        [reasonLabel]="'Why, shown to ' + first(row)"
        safeLabel="Keep the role"
        actionLabel="Revoke the role"
        tone="danger"
        [busy]="busy()"
        [error]="revokeError()"
        (confirmed)="sendRevoke(row, $event)"
        (closed)="revoking.set(null)"
      >
        <ul class="consequences">
          @for (line of revokeLines(); track line) {
            <li>{{ line }}</li>
          }
          <li>{{ first(row) }} is told, with your reason.</li>
        </ul>
        @if (handsOver()) {
          <label class="field">Who takes {{ possessive(first(row)) }} work
            <select (change)="workTo.set($any($event.target).value)">
              @for (one of takers(row); track one.member.id) {
                <option [value]="one.member.id" [selected]="one.member.id === workTo()">{{ one.member.display_name }}{{ one.member.id === readerId() ? ' (you)' : '' }}</option>
              }
            </select>
          </label>
        }
      </bt-reason-dialog>
    }
  `,
})
export class ProjectMembersPage extends ProjectPageBase {
  private readonly api = inject(BatonApi);
  private readonly directory = inject(Directory);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  private readonly team = signal<Team | null>(null);
  private readonly grants = signal<readonly ProjectGrant[] | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly revoking = signal<MemberRow | null>(null);
  protected readonly busy = signal(false);
  protected readonly grantReason = signal('');
  protected readonly grantError = signal<string | Said | null>(null);
  protected readonly revokeError = signal<string | Said | null>(null);
  protected readonly grantDialog = viewChild.required<ElementRef<HTMLDialogElement>>('grant');
  private readonly person = viewChild.required<ElementRef<HTMLSelectElement>>('person');
  private readonly role = viewChild.required<ElementRef<HTMLSelectElement>>('role');
  private readonly why = viewChild.required<ElementRef<HTMLTextAreaElement>>('why');
  private readonly revokeDialog = viewChild<ReasonDialog>('revoke');
  protected readonly possessive = possessive;
  /** What a revoke moves, from its preview: the lines of the dialog and whether someone takes the work. */
  protected readonly revokeLines = signal<string[]>([]);
  protected readonly handsOver = signal(false);
  protected readonly workTo = signal('');

  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly teamName = computed(() => this.record()?.team.name ?? 'owning');
  protected readonly rows = computed(() => {
    const grants = this.grants();
    return grants ? memberRows(this.team(), grants) : null;
  });
  protected readonly context = computed(() => {
    const gone = this.unavailableContext();
    if (gone) return gone;
    if (this.failure()) return 'Who works here could not load';
    const rows = this.rows();
    return rows ? membersContext(rows, this.teamName()) : 'Loading who works here…';
  });
  /** People of the organization who hold no role here yet. */
  protected readonly outsiders = computed(() => {
    const inside = new Set((this.rows() ?? []).map((row) => row.member.id));
    return this.directory
      .members()
      .filter((member) => member.kind === 'person' && member.status === 'active' && !inside.has(member.id))
      .sort((a, b) => a.display_name.localeCompare(b.display_name));
  });

  constructor() {
    super();
    void this.directory.load();
    effect(() => {
      const project = this.record();
      if (project) untracked(() => void this.load(project.id, project.team.id));
    });
  }

  protected reload(): void {
    const project = this.record();
    if (project) void this.load(project.id, project.team.id);
  }

  private async load(projectId: string, teamId: string): Promise<void> {
    this.failure.set(null);
    try {
      const [team, grants] = await Promise.all([
        firstValueFrom(this.api.get('/v1/teams/{teamId}', {path: {teamId}})).catch(() => null),
        firstValueFrom(this.api.get('/v1/projects/{projectId}/grants', {path: {projectId}})),
      ]);
      this.team.set(team as Team | null);
      this.grants.set(grants);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected agentsOf(row: MemberRow): string[] {
    return this.directory
      .agents()
      .filter((agent) => agent.member?.id === row.member.id)
      .map((agent) => agent.label);
  }

  protected openGrant(): void {
    this.why().nativeElement.value = '';
    this.grantReason.set('');
    this.grantDialog().nativeElement.showModal();
  }

  protected async sendGrant(event: Event): Promise<void> {
    event.preventDefault();
    const project = this.record();
    const memberId = this.person().nativeElement.value;
    if (!project || !memberId || this.grantReason().trim().length < 10) return;
    this.busy.set(true);
    try {
      const role = this.role().nativeElement.value as 'contributor' | 'maintainer' | 'viewer';
      await firstValueFrom(this.api.put('/v1/projects/{projectId}/grants/{memberId}', {path: {projectId: project.id, memberId}, body: {role, reason: this.grantReason().trim()}, idempotencyKey: newIdempotencyKey()}));
      this.grantDialog().nativeElement.close();
      const who = this.directory.memberById().get(memberId)?.display_name ?? 'They';
      this.toasts.show(`Granted. ${who} is told.`);
      this.reload();
    } catch (error) {
      this.grantError.set(this.failed(error));
    } finally {
      this.busy.set(false);
    }
  }

  protected first(row: MemberRow): string {
    return row.member.display_name.split(' ')[0];
  }

  /** Who may take a member's work: everyone else here who is not a viewer. */
  protected takers(row: MemberRow): MemberRow[] {
    return (this.rows() ?? []).filter((one) => one.member.id !== row.member.id && one.role !== 'Viewer');
  }

  /** The dialog first reads what would move (previewProjectGrantRevoke), so it names the work before the reason. */
  protected async askRevoke(row: MemberRow): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.revokeError.set(null);
    this.workTo.set(this.readerId() ?? '');
    const preview = await firstValueFrom(this.api.get('/v1/projects/{projectId}/grants/{memberId}:revoke-preview', {path: {projectId: project.id, memberId: row.member.id}})).catch(() => null);
    const work = preview?.people.find((one) => one.member.id === row.member.id) ?? preview?.people[0];
    const items = work?.items.length ?? 0;
    const claims = (work?.claims.length ?? 0) + (work?.parked_claims.length ?? 0);
    const first = this.first(row);
    const lines = [
      items ? `${possessive(first)} ${items} open ${items === 1 ? 'item' : 'items'} here go to the person you choose, as one handoff.` : `${first} has no open work here, so nothing moves.`,
      ...(claims ? [`${possessive(first)} ${claims === 1 ? 'claim moves' : `${claims} claims move`} with it.`] : []),
    ];
    this.revokeLines.set(lines);
    this.handsOver.set(items + claims > 0);
    this.revoking.set(row);
    afterNextRender(() => this.revokeDialog()?.open(), {injector: this.injector});
  }

  protected async sendRevoke(row: MemberRow, result: ReasonDialogResult): Promise<void> {
    const project = this.record();
    if (!project) return;
    this.busy.set(true);
    try {
      const body = {reason: result.reason, keep_viewer: false, ...(this.handsOver() && this.workTo() ? {work_to: this.workTo()} : {})};
      await firstValueFrom(this.api.post('/v1/projects/{projectId}/grants/{memberId}:revoke', {path: {projectId: project.id, memberId: row.member.id}, body, idempotencyKey: newIdempotencyKey()}));
      this.revokeDialog()?.close();
      const taker = this.handsOver() ? this.rows()?.find((one) => one.member.id === this.workTo())?.member.display_name : null;
      this.toasts.show(`Revoked. ${taker ? `${taker} holds ${possessive(row.member.display_name)} work; ` : ''}${this.first(row)} is told.`);
      this.reload();
    } catch (error) {
      this.revokeError.set(this.failed(error));
    } finally {
      this.busy.set(false);
    }
  }

  private failed(error: unknown): Said {
    return saidFor(toApiError(error), 'baton did not answer, so nothing changed. Try again in a moment.', {project: this.name()});
  }
}
