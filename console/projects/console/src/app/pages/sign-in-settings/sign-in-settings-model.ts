import {
  count,
  listOf,
  type IdentityLink,
  type IdentityProvider,
  type IdentityProviderCreate,
  type IdentityProviderKind,
  type IdentityProviderSettings,
  type IdentityProviderTest,
  type IdentityProviderUpdate,
  type MemberRef,
  type SecretSummary,
  type SignInNotice,
  type SignInPolicyPreview,
  type SignInProviderRef,
  type SignInSettings,
  type StateGroup,
  type VerifiedDomain,
} from 'baton-ui';

// The Organization › Sign-in page in words (ADR 0049, ADR 0051): what to do next, who signs in where, what a test
// found and would do, and what a shorter suspension window stops. Pure functions over the contract's records, so
// the page's sentences are tested without a browser.

/** The page's one primary action: the next step of setting up the provider, or nothing once it is on. */
export type NextStep = {readonly kind: 'add' | 'test' | 'turn-on'; readonly label: string} | null;

/** A state chip: a group of brand/tokens.json, one of its states, and the word it shows. */
export interface Chip {
  readonly group: StateGroup;
  readonly state: string;
  readonly label: string;
}

export interface ProviderForm {
  kind: IdentityProviderKind;
  name: string;
  tenant_id: string;
  workspace_domain: string;
  issuer: string;
  client_id: string;
  client_secret: string;
  client_secret_ends_on: string;
  groups_from: 'groups' | 'roles' | 'claim' | 'none';
  groups_claim: string;
  reason: string;
}

export type FormErrors = Partial<Record<keyof ProviderForm, string>>;

export const KINDS: readonly {readonly kind: IdentityProviderKind; readonly label: string; readonly explain: string}[] = [
  {kind: 'entra_id', label: 'Microsoft Entra ID', explain: 'Your Microsoft 365 or Azure directory: its directory id, an app registration’s client id and a client secret.'},
  {kind: 'google_workspace', label: 'Google Workspace', explain: 'Your Workspace domain, with an OAuth client id and secret from Google Cloud. Google sends no groups at sign-in.'},
  {kind: 'oidc', label: 'Another OpenID Connect provider', explain: 'Okta, Auth0, Keycloak or any provider that speaks OpenID Connect: its issuer address, a client id and a secret.'},
];

export function kindWords(kind: IdentityProviderKind | SignInProviderRef['kind']): string {
  if (kind === 'deployment') return 'the deployment’s provider';
  return KINDS.find((one) => one.kind === kind)?.label ?? kind;
}

export function nextStep(settings: SignInSettings, now: Date): NextStep {
  const provider = settings.provider;
  if (!provider) return {kind: 'add', label: 'Add a provider'};
  if (provider.staged) return {kind: 'test', label: 'Test the changes'};
  if (provider.status === 'on') return null;
  const until = provider.turn_on_until ? Date.parse(provider.turn_on_until) : 0;
  if (provider.last_test?.state === 'passed' && provider.last_test.of === 'live' && until > now.getTime()) return {kind: 'turn-on', label: `Turn on ${provider.name}`};
  return {kind: 'test', label: 'Test sign-in'};
}

export function contextLine(settings: SignInSettings, organization: string): string {
  const deployment = settings.deployment_provider.name;
  const provider = settings.provider;
  if (!provider) return `${deployment} signs in everyone at ${organization}`;
  if (provider.status !== 'on') return `${deployment} signs in everyone at ${organization}; ${provider.name} is off`;
  if (!settings.policy.required) return `${provider.name} signs in ${organization}’s people; ${deployment} still works`;
  return `Only ${provider.name} signs in ${organization}’s people, besides ${count(settings.policy.break_glass_admins.length, 'break-glass admin')}`;
}

const DATE = new Intl.DateTimeFormat('en-US', {year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC'});
/** "2027-03-01" → "Mar 1, 2027": a date without a time, read as the calendar day it names. */
export function dayWords(date: string): string {
  return DATE.format(new Date(`${date}T12:00:00Z`));
}

/** Calendar days from today in the reader's time zone to a date: 0 today, negative once it is past. */
export function daysUntil(date: string, now: Date, zone: string): number {
  const today = new Intl.DateTimeFormat('en-CA', {year: 'numeric', month: '2-digit', day: '2-digit', timeZone: zone}).format(now);
  return Math.round((Date.parse(`${date}T00:00:00Z`) - Date.parse(`${today}T00:00:00Z`)) / 86_400_000);
}

/** What baton shows of a client secret (D292): its last 4 characters and when it ends, never the secret. */
export function secretWords(secret: SecretSummary, now: Date, zone: string): string {
  const head = `Ends in ${secret.last4}`;
  if (!secret.ends_on) return `${head}; no end date given`;
  const left = daysUntil(secret.ends_on, now, zone);
  if (left < 0) return `${head}; it expired on ${dayWords(secret.ends_on)}, so sign-in through it fails`;
  if (secret.ending) return `${head}; it expires on ${dayWords(secret.ends_on)}, ${left === 0 ? 'today' : `in ${count(left, 'day')}`}`;
  return `${head}; it expires on ${dayWords(secret.ends_on)}`;
}

const FIELD_WORDS: Record<string, string> = {
  issuer: 'the issuer',
  tenant_id: 'the directory id',
  workspace_domain: 'the Workspace domain',
  client_id: 'the client id',
  client_secret: 'the client secret',
  groups_from: 'where groups come from',
  groups_claim: 'the groups claim',
};

/** The settings a staged change alters (R61.4): sign-in keeps the live ones until a test of these passes. */
export function stagedFields(provider: IdentityProvider): string[] {
  const staged = provider.staged;
  if (!staged) return [];
  const live = provider.settings;
  const changed: string[] = [];
  for (const key of ['issuer', 'tenant_id', 'workspace_domain', 'client_id', 'client_secret', 'groups_from', 'groups_claim'] as const) {
    const before = key === 'client_secret' ? live.client_secret.set_at + live.client_secret.last4 : (live[key] ?? null);
    const after = key === 'client_secret' ? staged.client_secret.set_at + staged.client_secret.last4 : (staged[key] ?? null);
    // The issuer of Entra ID and Google follows from the tenant or is fixed; it changes with the tenant.
    if (key === 'issuer' && provider.kind !== 'oidc') continue;
    if (before !== after) changed.push(FIELD_WORDS[key]);
  }
  return changed;
}

type Step = IdentityProviderTest['steps'][number]['step'];

export function stepWords(step: Step, provider: string): string {
  switch (step) {
    case 'discovery':
      return 'Read the discovery document';
    case 'keys':
      return 'Read the signing keys';
    case 'sign_in':
      return `Sign in at ${provider}`;
    case 'token':
      return 'Exchange the code for tokens';
    case 'id_token':
      return 'Check the ID token';
    case 'claims':
      return `Check what ${provider} sent`;
  }
}

export function testChip(state: IdentityProviderTest['state']): Chip {
  switch (state) {
    case 'waiting_for_sign_in':
      return {group: 'steps', state: 'pending', label: 'Waiting for your sign-in'};
    case 'passed':
      return {group: 'results', state: 'passed', label: 'Passed'};
    case 'failed':
      return {group: 'results', state: 'failed', label: 'Failed'};
    case 'expired':
      return {group: 'requests', state: 'expired', label: 'Ran out'};
  }
}

export function stepChip(outcome: IdentityProviderTest['steps'][number]['outcome']): Chip {
  if (outcome === 'passed') return {group: 'results', state: 'passed', label: 'Passed'};
  if (outcome === 'failed') return {group: 'results', state: 'failed', label: 'Failed'};
  return {group: 'steps', state: 'skipped', label: 'Not run'};
}

const JOIN_WORDS: Record<'invitation' | 'domain' | 'group', string> = {
  invitation: 'through an invitation to this email',
  domain: 'through a verified domain that lets people join',
  group: 'through a mapped group',
};

/**
 * What a sign-in with the tested account would do (ADR 0049 decision 7, D320): the member it reaches, else how it
 * would join or that it joins nobody, then the teams its groups map to. A test signs nobody in and links nobody.
 */
export function wouldLines(test: IdentityProviderTest, organization: string): string[] {
  const would = test.would;
  if (!would) return ['The test signed nobody in and linked nobody.'];
  const lines: string[] = [];
  if (would.link_to) lines.push(`Signs in as ${would.link_to.display_name}, the member this account is linked to.`);
  else if (would.join === 'link_required') {
    // ADR 0052, D352: the email belongs to a member who signs in another way, so this sign-in joins nobody.
    lines.push(`Would be refused: an ${organization} member already has this account’s verified email, so it would read “Ask an ${organization} admin for a link.” Send that member a link instead.`);
  } else if (would.join && would.join !== 'nobody') lines.push(`Joins ${organization} as a new member, ${JOIN_WORDS[would.join]}.`);
  else lines.push(`Joins nobody: nothing lets this account into ${organization}, so it would read “Ask an ${organization} admin for an invitation.”`);
  if (would.teams.length) lines.push(`Teams from groups: ${listOf(would.teams.map(({team, role}) => `${team.name} as ${role}`))}.`);
  else lines.push('No team changes: no mapped group arrived.');
  lines.push('The test signed nobody in and linked nobody.');
  return lines;
}

export function domainChip(status: VerifiedDomain['status']): Chip {
  switch (status) {
    case 'pending':
      return {group: 'steps', state: 'pending', label: 'Waiting for the record'};
    case 'verified':
      return {group: 'results', state: 'passed', label: 'Verified'};
    case 'failing':
      return {group: 'results', state: 'partial', label: 'Record missing'};
    case 'lapsed':
      return {group: 'claims', state: 'expired', label: 'Lapsed'};
  }
}

export function linkChip(state: IdentityLink['state']): Chip {
  switch (state) {
    case 'open':
      return {group: 'requests', state: 'open', label: 'Open'};
    case 'used':
      return {group: 'requests', state: 'answered', label: 'Used'};
    case 'revoked':
      return {group: 'requests', state: 'withdrawn', label: 'Revoked'};
    case 'expired':
      return {group: 'requests', state: 'expired', label: 'Ran out'};
  }
}

/** A notice's banner tone: what already stopped sign-in is danger, what will is a warning, the rest information. */
export function noticeTone(kind: SignInNotice['kind']): 'danger' | 'warning' | 'info' {
  if (kind === 'secret_ended' || kind === 'domain_lapsed') return 'danger';
  if (kind === 'break_glass_used') return 'info';
  return 'warning';
}

const GUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const SHARED_TENANTS = new Set(['common', 'organizations', 'consumers']);
const PERSONAL_TENANT = '9188040d-6c67-4c5b-b112-36a304b66dad';
const DOMAIN = /^(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i;

/** The form's problem per field, in the words the page shows under the field. */
export function formErrors(form: ProviderForm, mode: 'create' | 'change'): FormErrors {
  const errors: FormErrors = {};
  if (!form.name.trim()) errors.name = 'Write the name people see on the sign-in button.';
  if (form.kind === 'entra_id') {
    const tenant = form.tenant_id.trim().toLowerCase();
    if (SHARED_TENANTS.has(tenant)) errors.tenant_id = 'Use your own directory id: common, organizations and consumers sign in people of any organization.';
    else if (tenant === PERSONAL_TENANT) errors.tenant_id = 'This is the tenant of personal Microsoft accounts. Use your organization’s directory id.';
    else if (!GUID.test(tenant)) errors.tenant_id = 'A directory id looks like 0f6a3c52-4b1d-4e8e-9a35-6a1c2b3d4e5f.';
  }
  if (form.kind === 'google_workspace' && !DOMAIN.test(form.workspace_domain.trim())) errors.workspace_domain = 'Write the domain your Workspace accounts use, such as acme.example.';
  if (form.kind === 'oidc') {
    const issuer = form.issuer.trim();
    if (!/^https?:\/\/[^\s/]+/.test(issuer)) errors.issuer = 'Write the issuer as an address that starts with https://.';
    if (form.groups_from === 'claim' && !form.groups_claim.trim()) errors.groups_claim = 'Write the name of the claim that lists the groups, such as groups.';
  }
  if (!form.client_id.trim()) errors.client_id = 'Paste the client id.';
  if (mode === 'create' && !form.client_secret.trim()) errors.client_secret = 'Paste the client secret.';
  // The reason is asked by the dialog that confirms the change.
  return errors;
}

/** The groups setting each kind allows: Entra ID groups or app roles, a claim of another provider, none for Google. */
function groupsOf(form: ProviderForm): Pick<IdentityProviderCreate, 'groups_from' | 'groups_claim'> {
  if (form.kind === 'google_workspace') return {groups_from: 'none'};
  if (form.kind === 'entra_id') return {groups_from: form.groups_from === 'roles' ? 'roles' : 'groups'};
  if (form.groups_from === 'none') return {groups_from: 'none'};
  return {groups_from: 'claim', groups_claim: form.groups_claim.trim() || 'groups'};
}

/** createIdentityProvider's body: only the fields of the chosen kind, so a field left from another kind is not sent. */
export function createPayload(form: ProviderForm): IdentityProviderCreate {
  return {
    kind: form.kind,
    name: form.name.trim(),
    ...(form.kind === 'entra_id' ? {tenant_id: form.tenant_id.trim().toLowerCase()} : {}),
    ...(form.kind === 'google_workspace' ? {workspace_domain: form.workspace_domain.trim().toLowerCase()} : {}),
    ...(form.kind === 'oidc' ? {issuer: form.issuer.trim()} : {}),
    client_id: form.client_id.trim(),
    client_secret: form.client_secret.trim(),
    client_secret_ends_on: form.client_secret_ends_on || null,
    ...groupsOf(form),
    reason: form.reason.trim(),
  };
}

/** The form a provider's current settings fill, for Change settings; the secret stays empty unless replaced. */
export function formOf(provider: IdentityProvider): ProviderForm {
  const settings: IdentityProviderSettings = provider.staged ?? provider.settings;
  return {
    kind: provider.kind,
    name: provider.name,
    tenant_id: settings.tenant_id ?? '',
    workspace_domain: settings.workspace_domain ?? '',
    issuer: provider.kind === 'oidc' ? settings.issuer : '',
    client_id: settings.client_id,
    client_secret: '',
    client_secret_ends_on: settings.client_secret.ends_on ?? '',
    groups_from: settings.groups_from,
    groups_claim: settings.groups_claim ?? 'groups',
    reason: '',
  };
}

/** updateIdentityProvider's body: the fields that differ from the provider's settings, the secret only when pasted. */
export function updatePayload(form: ProviderForm, provider: IdentityProvider): IdentityProviderUpdate {
  const before = formOf(provider);
  const created = createPayload(form);
  const was = createPayload({...before, client_secret: '', reason: form.reason});
  const body: IdentityProviderUpdate = {reason: created.reason};
  if (created.name !== was.name) body.name = created.name;
  if (created.tenant_id !== undefined && created.tenant_id !== was.tenant_id) body.tenant_id = created.tenant_id;
  if (created.workspace_domain !== undefined && created.workspace_domain !== was.workspace_domain) body.workspace_domain = created.workspace_domain;
  if (created.issuer !== undefined && created.issuer !== was.issuer) body.issuer = created.issuer;
  if (created.client_id !== was.client_id) body.client_id = created.client_id;
  if (created.client_secret) body.client_secret = created.client_secret;
  if ((created.client_secret_ends_on ?? null) !== (was.client_secret_ends_on ?? null)) body.client_secret_ends_on = created.client_secret_ends_on;
  if (created.groups_from !== was.groups_from) body.groups_from = created.groups_from;
  if ((created.groups_claim ?? null) !== (was.groups_claim ?? null)) body.groups_claim = created.groups_claim ?? null;
  // The reason last, as the API documents the body.
  const {reason, ...rest} = body;
  return {...rest, reason};
}

/**
 * A form read again after another admin saved: each field this admin changed from `before` keeps their value, and
 * every other field takes the value read `now`, so saving again sends only this admin's edits and never undoes the
 * other admin's change.
 */
export function keepEdits<T extends object>(before: T, now: T, edited: T): T {
  const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);
  const kept = {...now};
  for (const key of Object.keys(edited) as (keyof T)[]) {
    if (!same(edited[key], before[key])) kept[key] = edited[key];
  }
  return kept;
}

/** What the Sign-in page says under a window the admin typed but has not saved (R61.10, AC-398, AC-407 to AC-411). */
export interface WindowLine {
  /** The line, or null when there is none to show (a longer window, or a count still loading). */
  readonly text: string | null;
  /** The count did not load: Try again reads it again. */
  readonly retry: boolean;
  /** Whether Save may be offered: a shorter window waits for its count. */
  readonly ready: boolean;
}

/**
 * What a new suspension window stops (ADR 0051 decision 3, D328, D347), from previewSignInPolicy, in R61.10's
 * words: with the provider off nobody stops; a longer window shows no line; a shorter one names the members it stops
 * at once (up to 20, then how many more) and counts who gets the 2-day notice at once. Save waits for that count.
 */
export function windowLine(input: {
  readonly saved: number;
  readonly chosen: number;
  readonly on: boolean;
  /** The provider as R61.10 names it when off: "Entra ID", "Google Workspace". */
  readonly provider: string;
  readonly preview: SignInPolicyPreview | null;
  readonly failed: boolean;
}): WindowLine {
  if (!input.on) return {text: `This window stops nobody now: ${input.provider} is off`, retry: false, ready: true};
  if (input.chosen >= input.saved) return {text: null, retry: false, ready: true};
  if (input.failed) return {text: 'baton could not count who this stops. Nothing is saved.', retry: true, ready: false};
  const preview = input.preview;
  if (!preview || preview.suspend_after_days !== input.chosen) return {text: null, retry: false, ready: false};
  const warned = preview.warned_at_once;
  if (!preview.stopped_at_once) {
    const notice = warned ? `; ${count(warned, 'member')} ${warned === 1 ? 'gets' : 'get'} the 2-day notice` : '';
    return {text: `Stops nobody at once${notice}`, retry: false, ready: true};
  }
  const stopped = preview.stopped_at_once;
  const names = preview.members.map((member) => member.display_name);
  const more = stopped - names.length;
  const who = more > 0 ? `${names.join(', ')} and ${more} more` : listOf(names);
  const whose = stopped === 1 ? '1 member’s' : `${stopped} members’`;
  const head = `A ${preview.suspend_after_days}-day window stops ${whose} agents and devices at once: ${who}.`;
  const tail = warned ? ` ${warned} more ${warned === 1 ? 'member gets' : 'members get'} the 2-day notice.` : '';
  return {text: head + tail, retry: false, ready: true};
}

/** The provider as R61.10's window line names it: its kind, or the name an admin gave another provider. */
export function providerWord(provider: Pick<IdentityProvider, 'kind' | 'name'>): string {
  if (provider.kind === 'entra_id') return 'Entra ID';
  if (provider.kind === 'google_workspace') return 'Google Workspace';
  return provider.name;
}

/**
 * Why Require cannot be chosen yet (putSignInPolicy's 409 transition-not-allowed, R61.8): the provider is off, no
 * break-glass admin is chosen, or the admin's own session did not come through the provider.
 */
export function requireBlockers(settings: SignInSettings, breakGlass: readonly MemberRef[], through: SignInProviderRef | null): string[] {
  const provider = settings.provider;
  if (!provider || provider.status !== 'on') return [`Turn ${provider?.name ?? 'a provider'} on first.`];
  const blockers: string[] = [];
  if (breakGlass.length < 1 || breakGlass.length > 2) blockers.push('Choose 1 or 2 break-glass admins.');
  if (!through || through.id !== provider.id) {
    blockers.push(`You signed in with ${through?.name ?? settings.deployment_provider.name}. Sign in with ${provider.name} to require it, so you know it works for you.`);
  }
  return blockers;
}
