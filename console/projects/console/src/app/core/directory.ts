import {Injectable, computed, inject, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {isDirect, type Agent, type Member, type Team} from 'baton-ui/core';
import {BatonApi} from './api';

/**
 * The organization's people, their agents and its teams, read once per console session for the words a picker
 * shows ("Research, writing; 4 of 5 open") and the teams a reader belongs to. A failed read leaves the lists empty:
 * the screens still work, with fewer words.
 */
@Injectable({providedIn: 'root'})
export class Directory {
  private readonly api = inject(BatonApi);
  private readonly memberList = signal<readonly Member[]>([]);
  private readonly agentList = signal<readonly Agent[]>([]);
  private readonly teamList = signal<readonly Team[]>([]);
  private loading: Promise<void> | null = null;

  readonly members = this.memberList.asReadonly();
  readonly agents = this.agentList.asReadonly();
  readonly teams = this.teamList.asReadonly();
  readonly memberById = computed(() => new Map(this.memberList().map((member) => [member.id, member])));
  readonly agentById = computed(() => new Map(this.agentList().map((agent) => [agent.id, agent])));

  /** Reads the lists the first time a screen needs them. */
  load(): Promise<void> {
    this.loading ??= Promise.all([
      firstValueFrom(this.api.get('/v1/members', {query: {limit: 200}})).then((page) => this.memberList.set(page.items)).catch(() => undefined),
      // The person herself (host_kind direct) is never an agent, so no picker offers her as one (D726).
      firstValueFrom(this.api.get('/v1/agents', {query: {limit: 200}})).then((page) => this.agentList.set(page.items.filter((agent) => !isDirect(agent)))).catch(() => undefined),
      firstValueFrom(this.api.get('/v1/teams', {query: {limit: 200}})).then((page) => this.teamList.set(page.items)).catch(() => undefined),
    ]).then(() => undefined);
    return this.loading;
  }

  /** The teams a member belongs to. */
  teamsOf(memberId: string | null): ReadonlySet<string> {
    if (!memberId) return new Set();
    return new Set(this.teamList().filter((team) => (team.members ?? []).some((one) => one.member.id === memberId)).map((team) => team.id));
  }
}
