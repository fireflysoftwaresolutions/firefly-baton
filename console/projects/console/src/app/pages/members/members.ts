import {Component, DestroyRef, ElementRef, Injector, afterNextRender, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Avatar,
  CopyDetails,
  Banner,
  Command,
  Icon,
  PageHeader,
  Rows,
  Skeleton,
  Clock,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Toasts,
  absoluteTime,
  capitalize,
  count,
  firstName,
  problemSentence,
  problemSlug,
  type Member,
  type MemberMergePreview,
  type Session,
  type Team, type Trail} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {
  type MemberAgents,
  type RemoveFacts,
  devicesAndAgents,
  memberAgents,
  memberTeams,
  membersContext,
  teamsContext,
  mergeLines,
  mergeToast,
  placeholderLine,
  removeLines,
  roleWord,
  workingWords,
} from './members-model';

interface Counts {
  /** Active machines (not connectors or cloud runners); null when baton could not list the devices. */
  readonly devices: number | null;
  readonly agents: MemberAgents;
}

/**
 * Members and Remove a member (console.md): who is in the organization, how to offboard someone without losing
 * their work (one handoff accepted at once by the successor), and how to merge an import placeholder into a member.
 * The console does not invite people in v1: under the list, admins get the commands that do it from a terminal.
 */
@Component({
  selector: 'bt-members-page',
  imports: [CopyDetails, Avatar, Banner, Command, Icon, PageHeader, ReasonDialog, RouterLink, Rows, Skeleton],
  templateUrl: './members.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/members.css',
})
export class MembersPage {
  /** ?placeholder=<member>: the import placeholder the inbox asks an admin to merge; its row opens selected. */
  readonly placeholder = input<string | undefined>(undefined);
  /** `?role=admin`: only the people with that organization role, as the surfaces section's link asks. */
  readonly role = input<string | undefined>(undefined);
  private readonly injector = inject(Injector);
  private focusedPlaceholder: string | null = null;
  protected readonly orgTrail = computed<Trail>(() => [{label: `${this.session.me()?.organization.name ?? 'Organization'} organization`, icon: 'building-2'}]);
  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly stepUp = inject(StepUp);
  private readonly removeDialog = viewChild.required<ReasonDialog>('removeDialog');
  private readonly mergeDialog = viewChild.required<ReasonDialog>('mergeDialog');
  private readonly host = inject<ElementRef<HTMLElement>>(ElementRef);

  protected readonly members = signal<readonly Member[] | null>(null);
  protected readonly teams = signal<readonly Team[]>([]);
  protected readonly counts = signal<ReadonlyMap<string, Counts>>(new Map());
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly removing = signal<Member | null>(null);
  protected readonly successorId = signal<string>('');
  protected readonly facts = signal<RemoveFacts | null>(null);
  protected readonly merging = signal<Member | null>(null);
  protected readonly intoId = signal<string>('');
  protected readonly preview = signal<MemberMergePreview | null>(null);
  protected readonly busy = signal(false);
  /** The member whose More menu is open; one menu serves every row. */
  protected readonly menuMember = signal<Member | null>(null);
  /** Imported records per placeholder, from its merge preview. */
  protected readonly records = signal<ReadonlyMap<string, number>>(new Map());
  protected readonly dialogError = signal<string | null>(null);
  protected readonly dialogNotice = signal<string | null>(null);
  private actionKey = newIdempotencyKey();

  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly admin = computed(() => this.session.isAdmin());
  /** Admins and auditors list every member's devices and agents; anyone else is given only her own (D703). */
  private readonly overseer = computed(() => this.session.isAdmin() || this.session.isAuditor());
  /**
   * Whether the reader may not see this person's devices and agents: their two cells stay empty, never "No agent" or
   * "none", which would say something false, and a phone leaves them out rather than show a label with no value.
   */
  protected readonly unseen = (member: Member) => !this.overseer() && member.id !== this.readerId();
  /** The reader's own teams: a member who oversees nothing reads only their people (console.md, People). */
  private readonly readerTeams = computed(() => this.teams().filter((team) => !team.archived && (team.members ?? []).some((one) => one.member.id === this.readerId())));
  private readonly scoped = computed(() => !this.overseer());
  /** The role the list keeps, when the link names a known one. */
  protected readonly filtered = computed(() => {
    const role = this.role();
    return role === 'admin' || role === 'auditor' || role === 'member' ? role : null;
  });
  /** People in name order: everyone active, and for admins also those removed; a member's own teams' people only. */
  protected readonly people = computed(() => {
    const mates = new Set(this.readerTeams().flatMap((team) => (team.members ?? []).map((one) => one.member.id)));
    return (this.members() ?? [])
      .filter((member) => member.kind === 'person' && (member.status === 'active' || (this.admin() && member.status === 'deactivated')))
      .filter((member) => !this.scoped() || mates.has(member.id) || member.id === this.readerId())
      .filter((member) => !this.filtered() || member.org_role === this.filtered())
      .sort((a, b) => a.display_name.localeCompare(b.display_name));
  });
  protected readonly placeholders = computed(() => (this.members() ?? []).filter((member) => member.kind === 'placeholder' && member.status === 'active'));
  protected readonly erased = computed(() => (this.members() ?? []).filter((member) => member.status === 'erased'));
  protected readonly context = computed(() => {
    if (this.failure() && !this.members()) return 'baton could not load the members';
    if (!this.members()) return 'Loading the members…';
    if (this.filtered()) return `${count(this.people().length, this.filtered()!)} in ${this.organization()}`;
    if (this.scoped()) return teamsContext(this.readerTeams(), this.people().length, this.organization(), (this.members() ?? []).filter((member) => member.kind === 'person' && member.status === 'active').length);
    return membersContext(this.organization(), this.members() ?? []);
  });
  protected readonly successors = computed(() =>
    (this.members() ?? []).filter((member) => member.kind === 'person' && member.status === 'active' && member.id !== this.removing()?.id),
  );
  protected readonly mergeTargets = computed(() => (this.members() ?? []).filter((member) => member.kind === 'person' && member.status === 'active'));
  protected readonly removeConsequences = computed(() => {
    const facts = this.facts();
    return facts ? removeLines(facts) : [];
  });
  protected readonly mergeConsequences = computed(() => {
    const preview = this.preview();
    return preview ? mergeLines(preview) : [];
  });
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly roleOf = roleWord;
  protected readonly capitalize = capitalize;
  protected readonly placeholderLine = (member: Member) => placeholderLine(member, this.zone);
  protected readonly placeholderName = (member: Member) => member.placeholder_identity ?? member.display_name;
  protected readonly removingFirst = computed(() => firstName(this.removing()?.display_name ?? 'the member'));
  /** The first team that lists the member: their row opens it, where their sheet and team changes are. */
  /** Each team of a member, linked to its page from the Teams column. */
  protected readonly teamLinks = (member: Member) => memberTeams(member, this.teams());
  /** Empty until the counts are read, and for a person whose devices and agents the reader may not see. */
  protected readonly devicesOf = (member: Member) => {
    const counts = this.counts().get(member.id);
    return counts ? devicesAndAgents(counts.devices, counts.agents.count) : '';
  };
  /** The person's agents by name, for the cell's tooltip and accessible name: "Claude Code on lea-mbp, Claude Cowork". */
  protected readonly agentNamesOf = (member: Member) => this.counts().get(member.id)?.agents.names.join(', ') ?? '';
  /** Working now: the agents with a live session, active or idle; never the sessions (R46.9). Empty as devicesOf is. */
  protected readonly workingOf = (member: Member) => {
    const counts = this.counts().get(member.id);
    return counts ? workingWords(counts.agents.working) : '';
  };
  /** "Jan 6" when the person is away now, from their availability. */
  protected readonly awayUntil = (member: Member) => {
    const availability = member.availability;
    if (!availability?.away) return null;
    return availability.until ? new Intl.DateTimeFormat('en-US', {month: 'short', day: 'numeric', timeZone: 'UTC'}).format(new Date(`${availability.until}T12:00:00Z`)) : 'further notice';
  };
  /** "7" for "Former member 7", the pseudonym's number as its mark. */
  protected readonly formerNumber = (member: Member) => /(\d+)$/.exec(member.display_name)?.[1] ?? '?';
  /** "1,204 imported records", from the placeholder's merge preview. */
  protected readonly recordsOf = (member: Member) => {
    const records = this.records().get(member.id);
    return records === undefined ? 'imported records' : count(records, 'imported record');
  };
  protected readonly successorLabel = (member: Member) => {
    const lead = this.teams().find((team) => team.members?.some((one) => one.member.id === member.id && one.role === 'lead'));
    return lead ? `${member.display_name}, lead of ${lead.name}` : member.display_name;
  };

  constructor() {
    void this.load();
    effect(() => {
      // The inbox's link to a placeholder: once its row is listed, bring it into view and focus its Merge… (once).
      const id = this.placeholder();
      const listed = this.placeholders().some((one) => one.id === id);
      if (!id || !listed || this.focusedPlaceholder === id) return;
      untracked(() =>
        afterNextRender(
          () => {
            const row = this.host.nativeElement.querySelector<HTMLElement>(`#placeholder-${CSS.escape(id)}`);
            if (!row) return;
            this.focusedPlaceholder = id;
            row.scrollIntoView({block: 'center'});
            row.querySelector<HTMLButtonElement>('button')?.focus({preventScroll: true});
          },
          {injector: this.injector},
        ),
      );
    });
    const subscription = inject(LiveStream)
      .on('member.', 'team.', 'device.', 'session.')
      .subscribe(() => void this.load());
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  protected async load(): Promise<void> {
    try {
      const [members, teams] = await Promise.all([
        firstValueFrom(this.api.get('/v1/members', {query: {limit: 500}})),
        firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}})).catch(() => ({items: [] as Team[], next_cursor: null})),
      ]);
      this.members.set(members.items);
      this.teams.set(teams.items);
      this.failure.set(null);
      await this.loadCounts(members.items);
      if (this.admin()) void this.loadRecords(members.items);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  /**
   * Machines and agents per member, for the Devices and agents and Working now columns (R46.9, AC-435). Admins and
   * auditors are given everyone's devices and agents; anyone else only her own (D703), so only her own row is counted.
   * Agents come from listAgents, the same agents My agents and a team's page count; their sessions say which work now.
   */
  private async loadCounts(members: readonly Member[]): Promise<void> {
    const overseer = this.overseer();
    const reader = this.readerId();
    const [devices, sessions, agents] = await Promise.all([
      // listDevices takes a member id only, never "me" (D702); left out, an overseer is given everyone's.
      firstValueFrom(this.api.get('/v1/devices', {query: {member: overseer ? undefined : (reader ?? undefined), limit: 500}})).then((page) => page.items).catch(() => null),
      firstValueFrom(this.api.get('/v1/sessions', {query: {limit: 500}})).then((page) => page.items).catch(() => [] as Session[]),
      firstValueFrom(this.api.get('/v1/agents', {query: {limit: 500}})).then((page) => page.items).catch(() => null),
    ]);
    const counts = new Map<string, Counts>();
    for (const member of members) {
      if (!overseer && member.id !== reader) continue;
      counts.set(member.id, {
        devices: devices ? devices.filter((device) => device.member?.id === member.id && device.status === 'active' && device.kind === 'local').length : null,
        agents: memberAgents(member.id, agents, sessions),
      });
    }
    this.counts.set(counts);
  }

  /** The imported records each placeholder names, from its merge preview, for the banner and its row. */
  private async loadRecords(members: readonly Member[]): Promise<void> {
    const into = members.find((member) => member.kind === 'person' && member.status === 'active');
    if (!into) return;
    const found = new Map<string, number>();
    await Promise.all(
      members
        .filter((member) => member.kind === 'placeholder' && member.status === 'active')
        .map(async (member) => {
          const preview = await firstValueFrom(this.api.get('/v1/members/{memberId}:merge-preview', {path: {memberId: member.id}, query: {into: into.id}})).catch(() => null);
          if (preview) found.set(member.id, preview.counts.imported_records);
        }),
    );
    this.records.set(found);
  }

  private menuInvoker: HTMLElement | null = null;

  protected openMenu(member: Member, event: Event): void {
    this.menuMember.set(member);
    this.menuInvoker = event.currentTarget instanceof HTMLElement ? event.currentTarget : null;
  }

  /**
   * Closes the More menu before a dialog opens. Focus leaves the menu first, so hiding it restores no focus inside
   * the popover operation; then it goes back to the row's More button, which the dialog returns to when it closes.
   */
  protected closeMenu(): void {
    const menu = this.host.nativeElement.querySelector<HTMLElement>('#member-menu');
    const active = this.host.nativeElement.ownerDocument.activeElement;
    if (menu && active instanceof HTMLElement && menu.contains(active)) active.blur();
    if (menu?.matches(':popover-open')) menu.hidePopover();
    this.menuInvoker?.focus();
  }

  protected async openRemove(member: Member): Promise<void> {
    this.removing.set(member);
    const lead = this.successors().find((one) => this.teams().some((team) => team.members?.some((entry) => entry.member.id === one.id && entry.role === 'lead')));
    this.successorId.set((lead ?? this.successors()[0])?.id ?? '');
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.actionKey = newIdempotencyKey();
    await this.computeFacts();
    this.removeDialog().open();
  }

  protected async pickSuccessor(id: string): Promise<void> {
    this.successorId.set(id);
    await this.computeFacts();
  }

  /** What removing the member does, from their devices, tokens, sessions, claims and open items. */
  private async computeFacts(): Promise<void> {
    const member = this.removing();
    if (!member) return;
    const successor = this.successors().find((one) => one.id === this.successorId()) ?? null;
    const project = this.projects.current();
    const [devices, tokens, sessions, claims, items, successorSessions, policy] = await Promise.all([
      firstValueFrom(this.api.get('/v1/devices', {query: {member: member.id, limit: 200}})).then((page) => page.items.filter((device) => device.status === 'active')).catch(() => []),
      firstValueFrom(this.api.get('/v1/tokens', {query: {limit: 500}})).then((page) => page.items).catch(() => []),
      firstValueFrom(this.api.get('/v1/sessions', {query: {member: member.id, live: true, limit: 200}})).then((page) => page.items).catch(() => []),
      firstValueFrom(this.api.get('/v1/claims', {query: {holder: member.id, live: true, limit: 200}})).then((page) => page.items).catch(() => []),
      firstValueFrom(this.api.get('/v1/items', {query: {assignee: member.id, open: true, limit: 500}})).then((page) => page.items).catch(() => []),
      successor ? firstValueFrom(this.api.get('/v1/sessions', {query: {member: successor.id, live: true, limit: 200}})).then((page) => page.items).catch(() => []) : Promise.resolve([]),
      project ? firstValueFrom(this.api.get('/v1/projects/{projectId}/policy', {path: {projectId: project.id}})).catch(() => null) : Promise.resolve(null),
    ]);
    const deviceIds = new Set(devices.map((device) => device.id));
    const hold = policy?.effective.max_hold_minutes;
    const now = this.clock.now();
    const live = claims.filter((claim) => claim.state === 'granted');
    // Work item locks the member holds: on the items assigned to them (WorkItem.lock), and any item claim beyond those.
    const lockedHere = items.filter((item) => item.lock?.holder.id === member.id);
    const otherLocks = live.filter((claim) => claim.resource.kind === 'item' && claim.resource.item && !lockedHere.some((item) => item.id === claim.resource.item));
    const [lockedOther, handoffs] = await Promise.all([
      Promise.all(
        otherLocks.map((claim) => firstValueFrom(this.api.get('/v1/items/{itemId}', {path: {itemId: claim.resource.item!}})).then((item) => item.title).catch(() => claim.resource.item!)),
      ),
      Promise.all(
        [...new Set(live.map((claim) => claim.carried_by).filter((id): id is string => !!id))].map((handoffId) =>
          firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId}})).catch(() => null),
        ),
      ),
    ]);
    const handoffToSuccessor = !!successor && handoffs.some((handoff) => !!handoff && handoff.receiver.member?.id === successor.id && (handoff.state === 'proposed' || handoff.state === 'acknowledged'));
    this.facts.set({
      member,
      successor,
      liveSessions: sessions.filter((session) => session.state !== 'ended').length,
      // A chat connector is not a device (R46.9): its tokens stop with the others, and only machines are counted.
      devices: devices.filter((device) => device.kind !== 'connector').length,
      tokens: tokens.filter((token) => token.device && deviceIds.has(token.device) && !token.revoked_at).length,
      claims,
      openItems: items.length,
      successorSessions: successor ? successorSessions.filter((session) => session.member?.id === successor.id) : [],
      parkedUntil: hold ? absoluteTime(new Date(now.getTime() + hold * 60_000), now, this.zone) : null,
      lockedItems: [...lockedHere.map((item) => item.title), ...lockedOther],
      handoffToSuccessor,
      project: project?.name ?? 'the project',
    });
  }

  protected async remove(result: ReasonDialogResult): Promise<void> {
    const member = this.removing();
    const facts = this.facts();
    if (!member) return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/members/{memberId}:deactivate', {
          path: {memberId: member.id},
          body: {successor: this.successorId() || undefined, reason: result.reason},
          idempotencyKey: this.actionKey,
        }),
      );
      this.removeDialog().close();
      const successor = facts?.successor?.display_name;
      const held = facts?.claims.filter((claim) => claim.state === 'granted').length ?? 0;
      this.toasts.show(successor && held ? `${member.display_name} removed. ${successor} holds ${firstName(member.display_name)}’s ${count(held, 'claim')}.` : `${member.display_name} removed.`);
      await this.load();
    } catch (error) {
      this.failed(toApiError(error), this.removeDialog(), 'baton did not answer, so nothing changed. Try again in a moment.');
    } finally {
      this.busy.set(false);
    }
  }

  protected async openMerge(member: Member): Promise<void> {
    this.merging.set(member);
    this.intoId.set(this.mergeTargets()[0]?.id ?? '');
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.actionKey = newIdempotencyKey();
    await this.loadPreview();
    this.mergeDialog().open();
  }

  protected async pickInto(id: string): Promise<void> {
    this.intoId.set(id);
    await this.loadPreview();
  }

  private async loadPreview(): Promise<void> {
    const member = this.merging();
    if (!member || !this.intoId()) return this.preview.set(null);
    try {
      this.preview.set(await firstValueFrom(this.api.get('/v1/members/{memberId}:merge-preview', {path: {memberId: member.id}, query: {into: this.intoId()}})));
    } catch (error) {
      this.preview.set(null);
      this.dialogError.set(problemSentence(toApiError(error).problem ?? {type: 'unavailable', title: '', status: 503}));
    }
  }

  protected async merge(result: ReasonDialogResult): Promise<void> {
    const member = this.merging();
    const preview = this.preview();
    if (!member || !preview) return;
    this.busy.set(true);
    this.dialogError.set(null);
    try {
      await firstValueFrom(this.api.post('/v1/members/{memberId}:merge', {path: {memberId: member.id}, body: {into: this.intoId(), reason: result.reason}, idempotencyKey: this.actionKey}));
      this.mergeDialog().close();
      this.toasts.show(mergeToast(preview));
      await this.load();
    } catch (error) {
      this.failed(toApiError(error), this.mergeDialog(), 'baton did not answer, so nothing was merged. Try again in a moment.');
    } finally {
      this.busy.set(false);
    }
  }

  private failed(failure: ApiError, dialog: ReasonDialog, fallback: string): void {
    if (failure.problem && problemSlug(failure.problem) === 'recent-sign-in-required') {
      dialog.showStepUp();
      return;
    }
    this.dialogError.set(failure.unreachable || !failure.problem ? fallback : problemSentence(failure.problem, {organization: this.organization()}));
  }

  protected async signInAgain(which: 'remove' | 'merge'): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.dialogError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    const verb = which === 'remove' ? 'remove' : 'merge';
    this.dialogNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your reason is kept; check it and ${verb} when ready.`);
    (which === 'remove' ? this.removeDialog() : this.mergeDialog()).hideStepUp();
  }
}
