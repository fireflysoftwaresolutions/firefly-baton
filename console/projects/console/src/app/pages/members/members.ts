import {Component, DestroyRef, ElementRef, computed, inject, signal, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  Avatar,
  Banner,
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
  type Team,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {StepUp} from '../../core/step-up';
import {
  type AgentCount,
  type RemoveFacts,
  devicesAndAgents,
  membersContext,
  mergeLines,
  mergeToast,
  placeholderLine,
  removeLines,
  roleWord,
  teamsOf,
} from './members-model';

interface Counts {
  /** Active machines (not connectors or cloud runners); null when the reader may not see the person's devices. */
  readonly devices: number | null;
  readonly agents: AgentCount;
}

/**
 * Members and Remove a member (console.md): who is in the organization, how to offboard someone without losing
 * their work (one handoff accepted at once by the successor), and how to merge an import placeholder into a member.
 */
@Component({
  selector: 'bt-members-page',
  imports: [Avatar, Banner, Icon, PageHeader, ReasonDialog, RouterLink, Rows, Skeleton],
  templateUrl: './members.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/members.css',
})
export class MembersPage {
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
  /** People in name order: everyone active, and for admins also those removed. */
  protected readonly people = computed(() =>
    (this.members() ?? [])
      .filter((member) => member.kind === 'person' && (member.status === 'active' || (this.admin() && member.status === 'deactivated')))
      .sort((a, b) => a.display_name.localeCompare(b.display_name)),
  );
  protected readonly placeholders = computed(() => (this.members() ?? []).filter((member) => member.kind === 'placeholder' && member.status === 'active'));
  protected readonly erased = computed(() => (this.members() ?? []).filter((member) => member.status === 'erased'));
  protected readonly context = computed(() => {
    if (this.failure() && !this.members()) return 'baton could not load the members';
    if (!this.members()) return 'Loading the members…';
    return membersContext(this.organization(), this.members() ?? [], this.admin());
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
  protected readonly role = roleWord;
  protected readonly capitalize = capitalize;
  protected readonly teamWords = (member: Member) => teamsOf(member, this.teams());
  protected readonly placeholderLine = (member: Member) => placeholderLine(member, this.zone);
  protected readonly placeholderName = (member: Member) => member.placeholder_identity ?? member.display_name;
  protected readonly removingFirst = computed(() => firstName(this.removing()?.display_name ?? 'the member'));
  /** The first team that lists the member: their row opens it, where their sheet and team changes are. */
  protected readonly teamOf = (member: Member) => this.teams().find((team) => !team.archived && team.members?.some((one) => one.member.id === member.id))?.id ?? null;
  protected readonly devicesOf = (member: Member) => {
    const counts = this.counts().get(member.id);
    return devicesAndAgents(counts ? counts.devices : null, counts?.agents ?? {agents: 0, cloud: 0});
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
   * Machines and agents per member, for the Devices and agents column. Admins see everyone's devices; others see
   * only their own, so another person's cell counts agents only. Agents come from the sessions they ran.
   */
  private async loadCounts(members: readonly Member[]): Promise<void> {
    const admin = this.admin();
    const [devices, sessions] = await Promise.all([
      firstValueFrom(this.api.get('/v1/devices', {query: {member: admin ? undefined : 'me', limit: 500}})).then((page) => page.items).catch(() => null),
      firstValueFrom(this.api.get('/v1/sessions', {query: {limit: 500}})).then((page) => page.items).catch(() => [] as Session[]),
    ]);
    const counts = new Map<string, Counts>();
    for (const member of members) {
      const agents = new Map<string, boolean>();
      for (const session of sessions) {
        if (session.member?.id !== member.id || !session.agent) continue;
        agents.set(session.agent.id, (agents.get(session.agent.id) ?? true) && session.device.kind === 'cloud');
      }
      const known = devices !== null && (admin || member.id === this.readerId());
      counts.set(member.id, {
        devices: known ? devices.filter((device) => device.member?.id === member.id && device.status === 'active' && device.kind === 'local').length : null,
        agents: {agents: agents.size, cloud: [...agents.values()].filter(Boolean).length},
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

  /** Invitations go out from the identity provider in v1; the button says so (R16.6). */
  protected invite(): void {
    this.toasts.show('Invitations go out from your identity provider; baton adds a member at their first sign-in.');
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
      devices: devices.length,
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
