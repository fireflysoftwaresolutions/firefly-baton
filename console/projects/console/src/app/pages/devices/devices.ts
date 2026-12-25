import {Component, DestroyRef, ElementRef, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  CopyDetails,
  AgentMark,
  Avatar,
  Banner,
  Clock,
  Command,
  Icon,
  LiveAnnouncer,
  PageHeader,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Rows,
  SessionMark,
  Sheet,
  Skeleton,
  Toasts,
  absoluteTime,
  count,
  deviceIcon,
  firstName,
  possessive,
  problemSentence,
  problemSlug,
  relativeTime,
  type Claim,
  type Agent,
  type Device,
  type Handoff,
  type Member,
  type Organization,
  type Session,
  type Token,
  type Trail,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {ConsoleSession} from '../../core/session';
import {SheetRoute} from '../../core/sheet-route';
import {StepUp} from '../../core/step-up';
import {liveLink} from '../../core/routes';
import {
  CONNECTOR_SCOPES,
  type ConnectorScope,
  SCOPE_WORDS,
  type SessionClaims,
  agentGroups,
  agentsContext,
  agentsOn,
  sessionAgentName,
  connectorToken,
  everyoneContext,
  kindWords,
  nowWords,
  platformWords,
  revokeSessionsLine,
  signInWords,
  tokenFact,
} from './devices-model';
import {SurfacesSection} from './surfaces-section';
import {bannerWhom, firstAdmins, offSurfaces} from './surfaces-model';

interface Revoking {
  readonly device: Device;
  readonly own: boolean;
  readonly live: readonly SessionClaims[];
  readonly tokens: number;
}

interface RevokingToken {
  readonly token: Token;
  readonly device: Device;
  readonly own: boolean;
}

/**
 * Devices, tokens, and connectors (console.md): which machines and chat apps act for the reader, how to connect
 * Claude (OAuth, or a connector token shown once), and how to cut one off, with what that does to its sessions.
 */
@Component({
  selector: 'bt-devices-page',
  imports: [CopyDetails, AgentMark, Avatar, Banner, Command, Icon, PageHeader, ReasonDialog, RouterLink, Rows, SessionMark, Sheet, Skeleton, SurfacesSection],
  templateUrl: './devices.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/devices.css',
})
export class DevicesPage {
  protected readonly liveOf = (session: {readonly project?: {readonly key: string} | null}) => liveLink(session.project?.key ?? null);
  /** My agents (the reader's own) or the organization's Agents and devices, from the route (console.md, D245). */
  readonly scope = input<'mine' | 'everyone'>('mine');
  /** Query parameters. */
  readonly device = input<string | undefined>(undefined);
  /** `chats` or `computer` opens the Connect an agent sheet on that path, as Live's Connect in your chats does. */
  readonly connect = input<string | undefined>(undefined);
  /** Where the agent works, in the Connect an agent sheet: in the reader's chats, or on a computer (D262). */
  protected readonly connectPath = signal<'chats' | 'computer'>('chats');
  /** Which chat app the chats path gives the steps of: Claude first, or ChatGPT (D784). */
  protected readonly chatApp = signal<'claude' | 'chatgpt'>('claude');
  protected readonly trail = computed<Trail>(() =>
    this.everyone() ? [{label: `${this.orgName()} organization`, icon: 'building-2'}] : [{label: 'You', icon: 'user'}],
  );

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly toasts = inject(Toasts);
  private readonly announcer = inject(LiveAnnouncer);
  private readonly sheets = inject(SheetRoute);
  private readonly stepUp = inject(StepUp);
  private readonly revokeDialog = viewChild.required<ReasonDialog>('revokeDialog');
  private readonly tokenDialog = viewChild.required<ReasonDialog>('tokenDialog');
  private readonly surfacesSection = viewChild(SurfacesSection);
  private readonly leaveDialog = viewChild<ElementRef<HTMLDialogElement>>('leaveDialog');
  private leaveResolve: ((leave: boolean) => void) | null = null;

  protected readonly devices = signal<readonly Device[] | null>(null);
  /** The reader's agents (listAgents): what My agents lists and counts, never its devices (R46.9). */
  protected readonly agents = signal<readonly Agent[]>([]);
  /** True when the agents could not be read: the page says so and claims no empty place, as for the sessions. */
  protected readonly agentsFailed = signal<ApiError | null>(null);
  protected readonly tokens = signal<readonly Token[]>([]);
  protected readonly sessions = signal<readonly Session[]>([]);
  /** True when the sessions could not be read: where an agent runs and whether it works now are not known. */
  protected readonly sessionsFailed = signal<ApiError | null>(null);
  protected readonly organization = signal<Organization | null>(null);
  /** True when the organization could not be read: its surfaces and whom to ask are not known. */
  protected readonly organizationFailed = signal<ApiError | null>(null);
  /** The organization's active admins, by display name (whom a refused agent names, R38.25). */
  protected readonly admins = signal<readonly Member[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly tokenForm = signal(false);
  /** The Connect Claude sheet: the steps, what Claude receives, and the token path. */
  protected readonly connectOpen = signal(false);
  protected readonly tokenName = signal('Claude');
  protected readonly tokenScopes = signal<ReadonlySet<ConnectorScope>>(new Set(CONNECTOR_SCOPES.filter((one) => one.on).map((one) => one.scope)));
  protected readonly secret = signal<{token: string; ends: string} | null>(null);
  protected readonly tokenError = signal<string | null>(null);
  protected readonly busy = signal<string | null>(null);
  protected readonly renaming = signal(false);
  protected readonly newName = signal('');
  protected readonly renameError = signal<string | null>(null);
  protected readonly revoking = signal<Revoking | null>(null);
  protected readonly revokingToken = signal<RevokingToken | null>(null);
  protected readonly lost = signal(true);
  protected readonly compromised = signal(false);
  protected readonly usableFrom = signal('');
  protected readonly dialogError = signal<string | null>(null);
  protected readonly dialogNotice = signal<string | null>(null);
  private makeKey = newIdempotencyKey();
  private revokeKey = newIdempotencyKey();

  protected readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly orgName = computed(() => this.session.me()?.organization.name ?? 'your organization');
  protected readonly everyone = computed(() => this.scope() === 'everyone');
  /** Everyone's agents and devices are the admins' view (console.md, Organization); a member keeps My agents. */
  protected readonly closed = computed(() => this.everyone() && !!this.session.me() && !this.session.isAdmin());
  protected readonly own = computed(() => (this.devices() ?? []).filter((device) => device.member?.id === this.readerId() && device.status === 'active'));
  protected readonly ownMachines = computed(() => this.own().filter((device) => device.kind !== 'connector'));
  protected readonly ownConnectors = computed(() => this.own().filter((device) => device.kind === 'connector'));
  protected readonly liveOn = (device: Device) => this.sessions().filter((session) => session.device.id === device.id && session.state !== 'ended');
  protected readonly connectorsOn = computed(() => this.organization()?.surfaces.claude_connectors ?? true);
  /** The ChatGPT app surface: while it is off, the ChatGPT path shows whom to ask in place of its steps. */
  protected readonly chatgptOn = computed(() => this.organization()?.surfaces.chatgpt_app ?? true);
  /** Surfaces in Acme shows on My agents only while a surface is off (D571). */
  protected readonly anySurfaceOff = computed(() => {
    const organization = this.organization();
    return !!organization && offSurfaces(organization.surfaces).length > 0;
  });
  /** Whom the Claude connectors banner tells a member to ask, as the whom-to-ask setting says (D568). */
  protected readonly connectorsWhom = computed(() =>
    bannerWhom(this.organization()?.surface_contact ?? {setting: 'nobody', text: null}, this.orgName(), firstAdmins(this.admins())),
  );
  /** Whom the ChatGPT app banner tells a member to ask, by the same setting. */
  protected readonly chatgptWhom = computed(() =>
    bannerWhom(this.organization()?.surface_contact ?? {setting: 'nobody', text: null}, this.orgName(), firstAdmins(this.admins()), 'it'),
  );
  protected readonly mcpUrl = computed(() => this.session.meta()?.auth.mcp_resource ?? `${location.origin}/mcp`);
  /** This server's address, which baton login asks of a computer that has not signed in to it yet. */
  protected readonly serverUrl = computed(() => this.mcpUrl().replace(/\/mcp\/?$/, ''));
  /** The full tool set's address (D209): the same server, with every tool listed in a chat. */
  protected readonly mcpAllUrl = computed(() => `${this.mcpUrl().replace(/\/+$/, '')}/all`);
  protected readonly active = computed(() =>
    (this.devices() ?? []).filter((device) => device.status === 'active').sort((a, b) => (a.member?.display_name ?? '').localeCompare(b.member?.display_name ?? '') || a.name.localeCompare(b.name)),
  );
  protected readonly readerName = computed(() => this.session.me()?.member.display_name ?? 'You');
  protected readonly context = computed(() => {
    if (this.closed()) return `Only ${this.orgName()} admins see everyone’s agents and devices`;
    if (this.failure() && !this.devices()) return 'baton could not load your devices';
    if (!this.devices()) return 'Loading your devices…';
    if (this.everyone()) return everyoneContext(this.orgName(), this.active(), this.active().filter((device) => this.liveOn(device).length).length);
    if (this.agentsFailed()) return 'baton could not load your agents';
    return agentsContext(this.groups());
  });
  /** The reader's agents under where each runs, chats first (console.md, My agents). */
  protected readonly groups = computed(() => agentGroups(this.own(), this.agents(), this.sessionsFailed() ? null : this.sessions(), this.readerId(), this.clock.now(), this.zone));
  protected readonly hasAgent = computed(() => this.groups().some((group) => group.agents.length));
  /** My agents, read, with no agent of the reader's: the state table's No agent yet. */
  protected readonly noAgentYet = computed(() => !this.everyone() && !!this.devices() && !this.agentsFailed() && !this.hasAgent());
  /** The reader's connector and how it signed in, for its row and the ending-soon banner. */
  protected readonly connector = computed(() => {
    const device = this.ownConnectors()[0];
    if (!device) return null;
    return {device, token: connectorToken(this.tokens().filter((token) => token.device === device.id), this.clock.now())};
  });
  protected readonly adminNames = computed(() => {
    const names = this.admins().map((member) => member.display_name);
    if (!names.length) return `an ${this.orgName()} admin`;
    const shown = names.slice(0, 3);
    const list = shown.length > 1 ? `${shown.slice(0, -1).join(', ')} or ${shown[shown.length - 1]}` : shown[0];
    // An appositive closes with its own comma, so the phrase reads inside "Ask … to turn them on."
    return `${list}, ${possessive(this.orgName())} admin${names.length > 1 ? 's' : ''}${names.length > 3 ? `, or another ${this.orgName()} admin` : ''},`;
  });
  protected readonly sheetDevice = computed(() => (this.devices() ?? []).find((device) => device.id === this.device()) ?? null);
  protected readonly sheetTokens = computed(() => {
    const device = this.sheetDevice();
    return device ? this.tokens().filter((token) => token.device === device.id && !token.revoked_at) : [];
  });
  protected readonly lastSignIn = computed(() => {
    const at = this.session.signedInAt();
    return at ? absoluteTime(at, this.clock.now(), this.zone) : null;
  });
  protected readonly provider = computed(() => this.session.meta()?.auth.identity_provider_name ?? null);
  protected readonly scopeList = CONNECTOR_SCOPES;
  protected readonly scopeWords = SCOPE_WORDS;
  protected readonly platform = platformWords;
  protected readonly icon = (device: Device) => deviceIcon({name: device.name, kind: device.kind});
  /** Sessions that ran on a device, live or ended, for the agents on it. */
  private readonly sessionsOn = (device: Device) => this.sessions().filter((session) => session.device.id === device.id);
  protected readonly agentsOf = (device: Device) => agentsOn(this.sessionsOn(device));
  protected readonly now = (device: Device) => nowWords(device, this.sessionsOn(device), this.clock.now(), this.zone);
  /** How the reader's chats signed in, for the In your chats heading. */
  protected readonly signIn = computed(() => signInWords(this.connector()?.token ?? null, this.clock.now(), this.zone));
  protected readonly kind = (device: Device) => kindWords(device, device.kind === 'connector' && this.connector()?.device.id === device.id ? this.connector()!.token : null, this.clock.now(), this.zone);
  /** Each agent that ran on a device, with its live session there when there is one. */
  protected readonly agentSessions = (device: Device) =>
    this.agentsOf(device).map((name) => ({name, live: this.liveOn(device).find((session) => sessionAgentName(session) === name) ?? null}));
  protected readonly connectorEnds = computed(() => {
    const token = this.connector()?.token;
    return token?.kind === 'token' ? token.ends : null;
  });
  protected readonly day = (at: Date) => absoluteTime(at, this.clock.now(), this.zone).replace(/, \d\d:\d\d$/, '');
  protected readonly relative = (at: Date) => relativeTime(at, this.clock.now());
  protected readonly tokenFact = (token: Token) => tokenFact(token, this.clock.now(), this.zone);
  protected readonly tokenKind = (token: Token) => ({device: 'Device', session: 'Session', connector: 'Connector'})[token.kind as 'device' | 'session' | 'connector'] ?? 'Other';
  protected readonly firstOf = (name: string | undefined) => firstName(name ?? 'the member');
  /** "Mac Studio, macOS 15 on arm64; signed in Oct 4" */
  protected readonly sheetContext = (device: Device) => {
    const kind = device.kind === 'connector' ? `Connector in ${device.connector_host ?? 'a chat app'}` : device.kind === 'cloud' ? 'Cloud environment' : platformWords(device);
    const owner = device.member && device.member.id !== this.readerId() ? `${device.member.display_name}’s; ` : '';
    return device.created_at ? `${owner}${kind}; signed in ${this.day(new Date(device.created_at))}` : `${owner}${kind}`;
  };
  /** "soon" from 7 days before the token's end, "expired" after it; null for OAuth and healthy tokens. */
  protected readonly tokenState = computed(() => {
    const token = this.connector()?.token;
    return token?.kind === 'token' && token.state !== 'ok' ? token.state : null;
  });
  protected readonly possessiveOf = (name: string | undefined) => possessive(name ?? 'this member');

  constructor() {
    effect(() => {
      this.everyone();
      untracked(() => void this.load());
    });
    effect(() => {
      // A link from Live or the palette opens the steps at once, on its path.
      const path = this.connect();
      if (path === 'chats' || path === 'claude') untracked(() => this.openConnect(false, 'chats'));
      else if (path === 'computer') untracked(() => this.openConnect(false, 'computer'));
    });
    effect(() => {
      // A new device sheet starts without a rename in progress.
      this.device();
      untracked(() => {
        this.renaming.set(false);
        this.renameError.set(null);
      });
    });
    const subscription = inject(LiveStream)
      .on('device.', 'token.', 'session.')
      .subscribe(() => void this.load());
    const beforeUnload = (event: BeforeUnloadEvent) => {
      if (this.surfacesSection()?.hasChanges()) event.preventDefault();
    };
    window.addEventListener('beforeunload', beforeUnload);
    inject(DestroyRef).onDestroy(() => {
      subscription.unsubscribe();
      window.removeEventListener('beforeunload', beforeUnload);
    });
  }

  protected async load(): Promise<void> {
    if (this.closed()) return;
    const everyone = this.everyone();
    // The failure each part's read met, for its banner's Copy details.
    const met: {sessions?: ApiError; organization?: ApiError; agents?: ApiError} = {};
    try {
      const me = this.readerId();
      const [devices, tokens, sessions, organization, agents] = await Promise.all([
        // listDevices takes a member id only, never "me" (D702); left out, an admin would be given everyone's.
        firstValueFrom(this.api.get('/v1/devices', {query: {member: everyone ? undefined : (me ?? undefined), limit: 500}})),
        firstValueFrom(this.api.get('/v1/tokens', {query: {limit: 500}})).catch(() => ({items: [] as Token[], next_cursor: null})),
        // A failed sessions read is said, never shown as agents with no session (D597).
        firstValueFrom(this.api.get('/v1/sessions', {query: {member: everyone ? undefined : 'me', limit: 500}})).catch((error: unknown) => {
          met.sessions = toApiError(error);
          return null;
        }),
        firstValueFrom(this.api.get('/v1/organization')).catch((error: unknown) => {
          met.organization = toApiError(error);
          return undefined;
        }),
        // A failed agents read is said, never shown as a page with no agent.
        everyone || !me ? Promise.resolve({items: [] as Agent[]}) : firstValueFrom(this.api.get('/v1/agents', {query: {member: me, limit: 500}})).catch((error: unknown) => {
              met.agents = toApiError(error);
              return null;
            }),
      ]);
      this.devices.set(devices.items);
      this.agents.set(agents?.items ?? []);
      this.agentsFailed.set(agents ? null : (met.agents ?? null));
      this.tokens.set(tokens.items);
      this.sessions.set(sessions?.items ?? []);
      this.sessionsFailed.set(sessions ? null : (met.sessions ?? null));
      this.organization.set(organization ?? null);
      this.organizationFailed.set(organization === undefined ? (met.organization ?? null) : null);
      this.failure.set(null);
      // The admins name whom to ask: in Whom to ask's preview, and on My agents while a surface is off.
      if (organization && (everyone || offSurfaces(organization.surfaces).length)) {
        const members = await firstValueFrom(this.api.get('/v1/members', {query: {status: 'active', limit: 500}})).catch(() => null);
        this.admins.set((members?.items ?? []).filter((member) => member.org_role === 'admin').sort((a, b) => a.display_name.localeCompare(b.display_name)));
      }
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  /** Reads the organization again: after a save another admin's save made stale, or Retry. */
  protected async reloadOrganization(): Promise<void> {
    let failure: ApiError | null = null;
    const organization = await firstValueFrom(this.api.get('/v1/organization')).catch((error: unknown) => {
      failure = toApiError(error);
      return undefined;
    });
    if (organization) this.organization.set(organization);
    this.organizationFailed.set(organization === undefined && !this.organization() ? failure : null);
  }

  /** Leaving with whom to ask changed asks first (the router's canDeactivate and the window's beforeunload). */
  confirmLeave(): Promise<boolean> | boolean {
    if (!this.surfacesSection()?.hasChanges()) return true;
    this.leaveDialog()?.nativeElement.showModal();
    return new Promise((resolve) => (this.leaveResolve = resolve));
  }

  protected leave(answer: boolean): void {
    this.leaveDialog()?.nativeElement.close();
    this.leaveResolve?.(answer);
    this.leaveResolve = null;
  }

  protected setView(everyone: boolean): void {
    this.sheets.close('device');
    this.sheets.open('view', everyone ? 'everyone' : '');
  }

  protected manage(device: Device): void {
    this.connectOpen.set(false);
    this.sheets.open('device', device.id);
  }

  protected toggleScope(scope: ConnectorScope, on: boolean): void {
    this.tokenScopes.update((set) => {
      const next = new Set(set);
      if (on) next.add(scope);
      else next.delete(scope);
      return next;
    });
  }

  /** Opens Connect an agent on one path, the chats path on its token form when the reader needs a new token. */
  protected openConnect(token = false, path: 'chats' | 'computer' = 'chats'): void {
    this.sheets.close('device');
    this.connectPath.set(path);
    this.chatApp.set('claude');
    this.secret.set(null);
    this.tokenForm.set(false);
    if (token) this.openTokenForm();
    this.connectOpen.set(true);
  }

  protected closeConnect(): void {
    if (this.connect()) this.sheets.close('connect');
    this.connectOpen.set(false);
    this.tokenForm.set(false);
    this.secret.set(null);
  }

  protected openTokenForm(): void {
    this.makeKey = newIdempotencyKey();
    this.tokenError.set(null);
    this.tokenForm.set(true);
  }

  protected async makeToken(): Promise<void> {
    const name = this.tokenName().trim();
    const scopes = CONNECTOR_SCOPES.map((one) => one.scope).filter((scope) => this.tokenScopes().has(scope));
    if (!name) return this.tokenError.set('Name the connector, so you can tell it apart in this list.');
    if (!scopes.length) return this.tokenError.set('Choose at least one thing Claude may do for you.');
    this.busy.set('token');
    this.tokenError.set(null);
    try {
      const made = await firstValueFrom(this.api.post('/v1/connector-tokens', {body: {name, scopes}, idempotencyKey: this.makeKey}));
      this.secret.set({token: made.token, ends: made.token_info.expires_at});
      this.tokenForm.set(false);
      this.announcer.announce('Token made. Copy it now: baton shows it once.');
      await this.load();
    } catch (error) {
      const failure = toApiError(error);
      this.tokenError.set(
        failure.problem && problemSlug(failure.problem) === 'surface-disabled'
          ? `Claude connectors are off for ${this.orgName()}. Ask ${this.adminNames()} to turn on Claude connectors.`
          : failure.problem
            ? problemSentence(failure.problem, {organization: this.orgName()})
            : 'baton did not answer, so no token was made. Try again in a moment.',
      );
    } finally {
      this.busy.set(null);
    }
  }

  protected async copySecret(): Promise<void> {
    const secret = this.secret();
    if (!secret) return;
    try {
      await navigator.clipboard.writeText(`Bearer ${secret.token}`);
      this.announcer.announce('Copied Bearer and the token. Paste it as the Authorization header in Claude.');
    } catch {
      this.announcer.announce('Copying did not work here. Select the token and copy it.');
    }
  }

  protected doneWithSecret(): void {
    this.closeConnect();
  }

  /** "It ends on Jan 20, in 30 days; baton reminds you 7 days before." */
  protected readonly secretEnds = computed(() => {
    const secret = this.secret();
    if (!secret) return '';
    const ends = new Date(secret.ends);
    const days = Math.max(1, Math.round((ends.getTime() - this.clock.now().getTime()) / 86_400_000));
    return `It ends on ${this.day(ends)}, in ${count(days, 'day')}; baton reminds you 7 days before.`;
  });

  protected startRename(device: Device): void {
    this.newName.set(device.name);
    this.renameError.set(null);
    this.renaming.set(true);
  }

  protected async rename(device: Device): Promise<void> {
    const name = this.newName().trim();
    if (!name || name.length > 120) return this.renameError.set('Write a name of 1 to 120 characters.');
    this.busy.set('rename');
    try {
      await firstValueFrom(this.api.patch('/v1/devices/{deviceId}', {path: {deviceId: device.id}, body: {name}, ifMatch: device.version, idempotencyKey: newIdempotencyKey()}));
      this.renaming.set(false);
      this.toasts.show(`Renamed to ${name}.`);
      await this.load();
    } catch (error) {
      const failure = toApiError(error);
      this.renameError.set(failure.problem ? problemSentence(failure.problem) : 'baton did not answer, so the name is unchanged. Try again in a moment.');
    } finally {
      this.busy.set(null);
    }
  }

  /** Reads what revoking a device does to its live sessions, then opens the dialog. */
  protected async openRevoke(device: Device): Promise<void> {
    const own = device.member?.id === this.readerId();
    const sessions = this.liveOn(device);
    const live = await Promise.all(sessions.map((session) => this.claimsOf(session)));
    this.revoking.set({device, own, live, tokens: this.tokens().filter((token) => token.device === device.id && !token.revoked_at).length});
    this.lost.set(true);
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.revokeKey = newIdempotencyKey();
    queueMicrotask(() => this.revokeDialog().open());
  }

  private async claimsOf(session: Session): Promise<SessionClaims> {
    const claims = await firstValueFrom(this.api.get('/v1/claims', {query: {holder: session.id, live: true, limit: 200}}))
      .then((page) => page.items)
      .catch(() => [] as Claim[]);
    const queues = new Map<string, readonly Claim[]>();
    const handoffs = new Map<string, Handoff>();
    await Promise.all([
      ...claims
        .filter((claim) => claim.queue_length > 0)
        .map(async (claim) => queues.set(claim.id, await firstValueFrom(this.api.get('/v1/claims/{claimId}/queue', {path: {claimId: claim.id}})).catch(() => []))),
      ...[...new Set(claims.map((claim) => claim.carried_by).filter((id): id is string => !!id))].map(async (handoffId) => {
        const handoff = await firstValueFrom(this.api.get('/v1/handoffs/{handoffId}', {path: {handoffId}})).catch(() => null);
        if (handoff && (handoff.state === 'proposed' || handoff.state === 'acknowledged')) handoffs.set(handoffId, handoff);
      }),
    ]);
    return {session, claims, queues, handoffs};
  }

  protected revokeHeading(): string {
    const revoking = this.revoking();
    if (!revoking) return '';
    if (revoking.device.kind === 'connector') return revoking.own ? `Revoke your ${revoking.device.name} connector?` : `Revoke ${possessive(revoking.device.member?.display_name ?? 'this member')} ${revoking.device.name} connector?`;
    return revoking.own ? `Revoke ${revoking.device.name}?` : `Revoke ${possessive(revoking.device.member?.display_name ?? 'this member')} ${revoking.device.name}?`;
  }

  protected revokeLines(): string[] {
    const revoking = this.revoking();
    if (!revoking) return [];
    const owner = firstName(revoking.device.member?.display_name ?? 'The owner');
    if (revoking.device.kind === 'connector') {
      return [
        revoking.own ? 'Claude stops reaching baton for you within 5 seconds. Your chats keep working without baton until you connect again.' : `Claude stops reaching baton for ${owner} within 5 seconds.`,
        revokeSessionsLine(revoking.live, this.readerId()),
        ...(revoking.own ? [] : [`${owner} is told in the inbox, with your reason.`]),
      ];
    }
    return [
      revoking.own ? `Every token of ${revoking.device.name} stops working within 5 seconds.` : `Its ${count(revoking.tokens, 'token')} ${revoking.tokens === 1 ? 'stops' : 'stop'} working within 5 seconds.`,
      revokeSessionsLine(revoking.live, this.readerId()),
      revoking.own ? 'To use it again, sign in with baton login.' : `${owner} is told in the inbox, with your reason.`,
    ];
  }

  protected async revoke(result: ReasonDialogResult): Promise<void> {
    const revoking = this.revoking();
    if (!revoking) return;
    this.busy.set('revoke');
    this.dialogError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/devices/{deviceId}:revoke', {path: {deviceId: revoking.device.id}, body: {lost: this.lost(), reason: result.reason}, idempotencyKey: this.revokeKey}),
      );
      this.revokeDialog().close();
      const owner = firstName(revoking.device.member?.display_name ?? 'the owner');
      this.toasts.show(`${revoking.device.name} revoked. Its tokens stop working within 5 seconds${revoking.own ? '.' : `; ${owner} is told.`}`);
      if (this.device() === revoking.device.id) this.sheets.close('device');
      await this.load();
    } catch (error) {
      this.handleDialogFailure(toApiError(error), this.revokeDialog(), 'baton did not answer, so the device still works. Try again in a moment.');
    } finally {
      this.busy.set(null);
    }
  }

  protected openRevokeToken(token: Token, device: Device): void {
    this.revokingToken.set({token, device, own: device.member?.id === this.readerId()});
    this.compromised.set(false);
    this.usableFrom.set('');
    this.dialogError.set(null);
    this.dialogNotice.set(null);
    this.revokeKey = newIdempotencyKey();
    queueMicrotask(() => this.tokenDialog().open());
  }

  protected async revokeToken(result: ReasonDialogResult): Promise<void> {
    const revoking = this.revokingToken();
    if (!revoking) return;
    if (this.compromised() && !this.usableFrom()) return this.dialogError.set('Say since when it may have been usable by someone else.');
    this.busy.set('revoke-token');
    this.dialogError.set(null);
    try {
      await firstValueFrom(
        this.api.post('/v1/tokens/{tokenId}:revoke', {
          path: {tokenId: revoking.token.id},
          body: {reason: result.reason, ...(this.compromised() ? {compromised: true, usable_from: new Date(this.usableFrom()).toISOString()} : {})},
          idempotencyKey: this.revokeKey,
        }),
      );
      this.tokenDialog().close();
      this.toasts.show(`Token revoked. It stops working within 5 seconds.`);
      await this.load();
    } catch (error) {
      this.handleDialogFailure(toApiError(error), this.tokenDialog(), 'baton did not answer, so the token still works. Try again in a moment.');
    } finally {
      this.busy.set(null);
    }
  }

  private handleDialogFailure(failure: ApiError, dialog: ReasonDialog, fallback: string): void {
    if (failure.problem && problemSlug(failure.problem) === 'recent-sign-in-required') {
      dialog.showStepUp();
      return;
    }
    this.dialogError.set(failure.unreachable || !failure.problem ? fallback : problemSentence(failure.problem, {organization: this.orgName()}));
  }

  /** Step-up for revoking another member's device or token (ADR 0024), keeping the dialog as typed. */
  protected async signInAgain(dialog: 'device' | 'token'): Promise<void> {
    const outcome = await this.stepUp.start();
    if (outcome === 'blocked') {
      this.dialogError.set('Your browser blocked the sign-in window. Allow pop-ups for baton, then press the button again.');
      return;
    }
    const at = this.session.signedInAt();
    this.dialogNotice.set(`Signed in again${at ? ` at ${absoluteTime(at, this.clock.now(), this.zone)}` : ''}. Your reason is kept; check it and revoke when ready.`);
    (dialog === 'device' ? this.revokeDialog() : this.tokenDialog()).hideStepUp();
  }

  protected closeSheet(): void {
    this.sheets.close('device');
  }

  protected readonly count = count;
}
