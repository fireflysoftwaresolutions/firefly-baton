import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Banner, Icon, type GroupMapping, type GroupMappings, type IdentityProvider, type Team} from 'baton-ui';
import {BatonApi, type ApiError, toApiError} from '../../core/api';
import {SignInChanges} from './sign-in-changes';

interface Row {
  readonly key: string;
  readonly group: string;
  readonly group_name: string | null;
  readonly team: {readonly id: string; readonly name: string};
  readonly role: GroupMapping['role'];
}

const rowOf = (mapping: GroupMapping): Row => ({key: mapping.id, group: mapping.group, group_name: mapping.group_name ?? null, team: mapping.team, role: mapping.role});

/**
 * The mappings read again after a save: the ones this admin removed stay removed, the ones they added and nobody
 * saved yet stay added, and the rest is what was read now, another admin's change included.
 */
function keptRows(before: readonly GroupMapping[], now: readonly GroupMapping[], rows: readonly Row[]): Row[] {
  const removed = new Set(before.filter((one) => !rows.some((row) => row.key === one.id)).map((one) => one.id));
  const saved = (row: Row) => now.some((one) => one.group === row.group && one.team.id === row.team.id);
  const added = rows.filter((row) => !before.some((one) => one.id === row.key) && !saved(row));
  return [...now.filter((one) => !removed.has(one.id)).map(rowOf), ...added];
}

/**
 * Teams from groups (R61.7, ADR 0049 decision 6): a group value the provider sends (an Entra group object id or app
 * role, a string of another provider's groups claim) maps to one team as member or lead. Mappings target teams only.
 * The admin edits the whole set here and saves it once, with a reason, against the version read.
 */
@Component({
  selector: 'bt-sign-in-groups',
  styleUrl: '../../../../../baton-ui/src/styles/screens/sign-in-settings.css',
  imports: [CopyDetails, Banner, Icon],
  template: `
    <section class="signin-part groups" aria-labelledby="sp-groups-title">
      <h2 class="part-title" id="sp-groups-title">Teams from groups</h2>
      @if (failed()) {
        <bt-banner tone="danger" live="alert" heading="baton could not load the group mappings">
          Teams keep their people as they are.
          <button actions type="button" class="btn" (click)="load()">Retry</button>
          <bt-copy-details actions [failure]="failed()" />
        </bt-banner>
      } @else if (mappings(); as loaded) {
        @if (!loaded.groups_supported) {
          <p class="part-lead">{{ loaded.note ?? provider().name + ' sends no groups at sign-in, so teams are set in baton.' }}</p>
        } @else {
          <p class="part-lead">At each sign-in through {{ provider().name }}, people join the mapped teams of the groups they are in and leave those of groups they left. Teams set by hand never change, and a team’s last lead is never taken out.</p>
          @if (rows().length) {
            <ul class="card list mapping-list" aria-labelledby="sp-groups-title">
              @for (row of rows(); track row.key) {
                <li class="mapping">
                  <span class="mapping-group">
                    <span class="group-name strong">{{ row.group_name || 'Unnamed group' }}</span>
                    <code class="group-value">{{ row.group }}</code>
                  </span>
                  <span class="mapping-team">{{ row.team.name }}, as {{ row.role }}</span>
                  <button type="button" class="btn quiet icon" [attr.aria-label]="'Remove the mapping of ' + (row.group_name || row.group)" data-tip="Remove" (click)="remove(row.key)"><bt-icon name="x" /></button>
                </li>
              }
            </ul>
          } @else {
            <p class="muted">No group maps to a team yet.</p>
          }
          <form class="add-mapping" novalidate (submit)="add($event)">
            <div class="field">
              <label for="sp-group-value">{{ valueLabel() }}</label>
              <input id="sp-group-value" type="text" autocomplete="off" spellcheck="false" [value]="draftGroup()" [attr.aria-invalid]="!!draftError()" [attr.aria-describedby]="draftError() ? 'sp-group-error' : null" (input)="draftGroup.set($any($event.target).value); draftError.set(null)" />
            </div>
            <div class="field">
              <label for="sp-group-name">Name shown here (optional)</label>
              <input id="sp-group-name" type="text" autocomplete="off" [value]="draftName()" (input)="draftName.set($any($event.target).value)" />
            </div>
            <div class="row2">
              <label class="field" for="sp-group-team">Team
                <select id="sp-group-team" [value]="draftTeam()" (change)="draftTeam.set($any($event.target).value)">
                  <option value="" [selected]="!draftTeam()">Choose a team</option>
                  @for (team of teams(); track team.id) {
                    <option [value]="team.id" [selected]="draftTeam() === team.id">{{ team.name }}</option>
                  }
                </select>
              </label>
              <label class="field" for="sp-group-role">As
                <select id="sp-group-role" [value]="draftRole()" (change)="draftRole.set($any($event.target).value)">
                  <option value="member" [selected]="draftRole() === 'member'">Member</option>
                  <option value="lead" [selected]="draftRole() === 'lead'">Lead</option>
                </select>
              </label>
            </div>
            @if (draftError(); as error) {
              <span class="field"><span class="error" id="sp-group-error"><bt-icon name="circle-x" />{{ error }}</span></span>
            }
            <div><button type="submit" class="btn">Add the mapping</button></div>
          </form>
          @if (unsaved(); as words) {
            <div class="group-save">
              <span class="unsaved">{{ words }}</span>
              <button type="button" class="btn" (click)="discard()">Discard</button>
              <button type="button" class="btn" (click)="save()">Save the mappings</button>
            </div>
          }
        }
      }
    </section>
  `,
})
export class GroupsSection {
  readonly provider = input.required<IdentityProvider>();
  private readonly api = inject(BatonApi);
  private readonly changes = inject(SignInChanges);

  protected readonly mappings = signal<GroupMappings | null>(null);
  protected readonly failed = signal<ApiError | null>(null);
  protected readonly teams = signal<readonly Team[]>([]);
  protected readonly rows = signal<readonly Row[]>([]);
  protected readonly draftGroup = signal('');
  protected readonly draftName = signal('');
  protected readonly draftTeam = signal('');
  protected readonly draftRole = signal<GroupMapping['role']>('member');
  protected readonly draftError = signal<string | null>(null);
  private nextKey = 0;

  protected readonly valueLabel = computed(() => {
    const provider = this.provider();
    if (provider.kind === 'entra_id') return provider.settings.groups_from === 'roles' ? 'App role value' : 'Group object id';
    return `Group, as the ${provider.settings.groups_claim ?? 'groups'} claim names it`;
  });
  protected readonly unsaved = computed(() => {
    const saved = this.mappings()?.items ?? [];
    const keys = new Set(this.rows().map((row) => row.key));
    const added = this.rows().filter((row) => !saved.some((one) => one.id === row.key)).length;
    const removed = saved.filter((one) => !keys.has(one.id)).length;
    if (!added && !removed) return null;
    const parts = [added ? `${added} added` : '', removed ? `${removed} removed` : ''].filter(Boolean);
    return `${parts.join(' and ')}, not saved`;
  });

  constructor() {
    effect(() => {
      // Read again for another provider, and after every accepted change of the page.
      if (this.provider().id && this.changes.saved() >= 0) untracked(() => void this.load());
    });
  }

  async load(): Promise<void> {
    this.failed.set(null);
    try {
      const [mappings, teams] = await Promise.all([
        firstValueFrom(this.api.get('/v1/organization/identity-providers/{providerId}/group-mappings', {path: {providerId: this.provider().id}})),
        firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}})).catch(() => ({items: [] as Team[], next_cursor: null})),
      ]);
      const before = this.mappings();
      this.mappings.set(mappings);
      this.rows.set(before ? keptRows(before.items, mappings.items, this.rows()) : mappings.items.map(rowOf));
      this.teams.set(teams.items.filter((team) => !team.archived).sort((a, b) => a.name.localeCompare(b.name)));
    } catch (error) {
      this.failed.set(toApiError(error));
    }
  }

  protected add(event: Event): void {
    event.preventDefault();
    const group = this.draftGroup().trim();
    const team = this.teams().find((one) => one.id === this.draftTeam());
    if (!group) return this.draftError.set('Write the group as the provider sends it.');
    if (!team) return this.draftError.set('Choose the team it maps to.');
    if (this.rows().some((row) => row.group === group && row.team.id === team.id)) return this.draftError.set(`This group already maps to ${team.name}.`);
    this.rows.update((rows) => [...rows, {key: `new-${this.nextKey++}`, group, group_name: this.draftName().trim() || null, team: {id: team.id, name: team.name}, role: this.draftRole()}]);
    this.draftGroup.set('');
    this.draftName.set('');
  }

  protected remove(key: string): void {
    this.rows.update((rows) => rows.filter((row) => row.key !== key));
  }

  protected discard(): void {
    this.rows.set((this.mappings()?.items ?? []).map(rowOf));
  }

  protected save(): void {
    const mappings = this.mappings();
    if (!mappings) return;
    const provider = this.provider();
    const items = this.rows().map((row) => ({group: row.group, group_name: row.group_name, team: row.team.id, role: row.role}));
    this.changes.ask({
      heading: 'Save the group mappings?',
      consequences: [
        `From the next sign-in through ${provider.name}, people join and leave the mapped teams with their groups.`,
        'Teams set by hand never change, and a team’s last lead is never taken out.',
      ],
      actionLabel: 'Save the mappings',
      busyLabel: 'Saving…',
      safeLabel: 'Keep editing',
      tone: 'primary',
      reason: true,
      fresh: true,
      send: (reason, key) => this.api.put('/v1/organization/identity-providers/{providerId}/group-mappings', {path: {providerId: provider.id}, body: {items, reason}, idempotencyKey: key, ifMatch: mappings.version}),
      done: () => 'Group mappings saved.',
    });
  }
}
