import {Component, DestroyRef, computed, effect, inject, input, signal, untracked, viewChild} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {
  Banner,
  Clock,
  Command,
  Empty,
  Icon,
  LiveAnnouncer,
  READER_TIME_ZONE,
  ReasonDialog,
  type ReasonDialogResult,
  Sheet,
  Time,
  Toasts,
  absoluteTime,
  agentOnDevice,
  count,
  deviceIcon,
  firstName,
  possessive,
  problemSentence,
  problemSlug,
  type Claim,
  type Device,
  type Handoff,
  type Member,
  type Organization,
  type Session,
  type Token,
} from 'baton-ui';
import {ApiError, BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {LiveStream} from '../../core/live-stream';
import {ConsoleSession} from '../../core/session';
import {SheetRoute} from '../../core/sheet-route';
import {StepUp} from '../../core/step-up';
import {PageHead} from '../../ui/page-head';
import {
  CONNECTOR_SCOPES,
  type ConnectorScope,
  SCOPE_WORDS,
  type SessionClaims,
  connectorLine,
  connectorToken,
  deviceLine,
  everyoneAnswer,
  ownAnswer,
  pasteSteps,
  platformWords,
  revokeSessionsLine,
} from './devices-model';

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
  imports: [Banner, Command, Empty, Icon, PageHead, ReasonDialog, RouterLink, Sheet, Time],
  templateUrl: './devices.html',
  styleUrl: './devices.css',
})
export class DevicesPage {
  /** Query parameters. */
  readonly view = input<string | undefined>(undefined);
  readonly device = input<string | undefined>(undefined);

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

  protected readonly devices = signal<readonly Device[] | null>(null);
  protected readonly tokens = signal<readonly Token[]>([]);
  protected readonly sessions = signal<readonly Session[]>([]);
  protected readonly organization = signal<Organization | null>(null);
  protected readonly admins = signal<readonly Member[]>([]);
  protected readonly failure = signal<ApiError | null>(null);
  protected readonly tokenForm = signal(false);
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
  protected readonly everyone = computed(() => this.view() === 'everyone' && this.session.isAdmin());
  protected readonly own = computed(() => (this.devices() ?? []).filter((device) => device.member?.id === this.readerId() && device.status === 'active'));
  protected readonly ownMachines = computed(() => this.own().filter((device) => device.kind !== 'connector'));
  protected readonly ownConnectors = computed(() => this.own().filter((device) => device.kind === 'connector'));
  protected readonly liveOn = (device: Device) => this.sessions().filter((session) => session.device.id === device.id && session.state !== 'ended');
  protected readonly connectorsOn = computed(() => this.organization()?.surfaces.claude_connectors ?? true);
  protected readonly mcpUrl = computed(() => this.session.meta()?.auth.mcp_resource ?? `${location.origin}/mcp`);
  protected readonly answer = computed(() => {
    if (this.failure() && !this.devices()) return 'baton could not load your devices.';
    if (!this.devices()) return 'Loading your devices…';
    if (this.everyone()) {
      const active = (this.devices() ?? []).filter((device) => device.status === 'active');
      return everyoneAnswer(this.orgName(), active, this.sessions().filter((session) => session.state !== 'ended').length);
    }
    const activeNames = this.ownMachines().filter((device) => this.liveOn(device).some((session) => session.state === 'active')).map((device) => device.name);
    return ownAnswer(this.own(), activeNames);
  });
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
    return `${list}, ${possessive(this.orgName())} admin${names.length > 1 ? 's' : ''}${names.length > 3 ? `, or another ${this.orgName()} admin` : ''}`;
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
  protected readonly line = (device: Device) => deviceLine(device, this.liveOn(device).length, this.clock.now(), this.zone);
  /** "soon" from 7 days before the token's end, "expired" after it; null for OAuth and healthy tokens. */
  protected readonly tokenState = computed(() => {
    const token = this.connector()?.token;
    return token?.kind === 'token' && token.state !== 'ok' ? token.state : null;
  });
  protected readonly connectorText = computed(() => {
    const connector = this.connector();
    return connector ? connectorLine(connector.token, this.clock.now(), this.zone) : '';
  });
  protected readonly time = (at: string) => absoluteTime(new Date(at), this.clock.now(), this.zone);
  protected readonly sessionWhere = (session: Session) => agentOnDevice(session.agent, session.device);
  protected readonly scopeLabel = (scope: string) => SCOPE_WORDS[scope] ?? scope;
  protected readonly possessiveOf = (name: string | undefined) => possessive(name ?? 'this member');

  constructor() {
    effect(() => {
      this.everyone();
      untracked(() => void this.load());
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
    inject(DestroyRef).onDestroy(() => subscription.unsubscribe());
  }

  protected async load(): Promise<void> {
    const everyone = this.everyone();
    try {
      const [devices, tokens, sessions, organization] = await Promise.all([
        firstValueFrom(this.api.get('/v1/devices', {query: {member: everyone ? undefined : 'me', limit: 500}})),
        firstValueFrom(this.api.get('/v1/tokens', {query: {limit: 500}})).catch(() => ({items: [] as Token[], next_cursor: null})),
        firstValueFrom(this.api.get('/v1/sessions', {query: {member: everyone ? undefined : 'me', live: true, limit: 500}})).catch(() => ({items: [] as Session[], next_cursor: null})),
        firstValueFrom(this.api.get('/v1/organization')).catch(() => null),
      ]);
      this.devices.set(devices.items);
      this.tokens.set(tokens.items);
      this.sessions.set(sessions.items);
      this.organization.set(organization);
      this.failure.set(null);
      if (organization && !organization.surfaces.claude_connectors) {
        const members = await firstValueFrom(this.api.get('/v1/members', {query: {status: 'active', limit: 500}})).catch(() => null);
        this.admins.set((members?.items ?? []).filter((member) => member.org_role === 'admin').sort((a, b) => a.display_name.localeCompare(b.display_name)));
      }
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  protected setView(everyone: boolean): void {
    this.sheets.close('device');
    this.sheets.open('view', everyone ? 'everyone' : '');
  }

  protected manage(device: Device): void {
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
    this.secret.set(null);
  }

  protected readonly pasteSteps = computed(() => pasteSteps(this.mcpUrl()));
  protected readonly secretEnds = computed(() => {
    const secret = this.secret();
    if (!secret) return '';
    const ends = new Date(secret.ends);
    return `The token ends on ${absoluteTime(ends, this.clock.now(), this.zone)}, in ${count(Math.max(1, Math.round((ends.getTime() - this.clock.now().getTime()) / 86_400_000)), 'day')}. baton reminds you here and in your inbox 7 days before. If you lose it, revoke the connector and make a new token.`;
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
      revoking.own ? 'To use it again, sign in again with baton login.' : `${owner} is told in the inbox, with your reason. To use it again, ${owner} signs it in with baton login.`,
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
      this.toasts.show(`${revoking.device.name} revoked. Its tokens stop working within 5 seconds${revoking.own ? '.' : `; ${owner} is told in the inbox.`}`);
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
