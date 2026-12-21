import {Component, computed, inject, input, output} from '@angular/core';
import type {Claim, Session} from '../api';
import {agentOnDevice, deviceIcon} from '../attribution/agents';
import {ClaimBar} from '../claim-bar/claim-bar';
import {Icon} from '../icon/icon';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {absoluteTime, shortSpan} from '../time/format';
import {STATES} from '../../brand/states';

/** The first "Done:" line of a status block, without its Markdown: "split the refund handler…". */
export function doneLine(status: string | null | undefined): string | null {
  if (!status) return null;
  for (const line of status.split('\n')) {
    const clean = line.replace(/[*_`>#-]/g, '').trim();
    const match = /^Done:\s*(.+)$/i.exec(clean);
    if (match) return match[1].trim();
  }
  return null;
}

/**
 * One session on the board: its state (dot or ring and the word), the agent and device, the branch, what it does
 * now, the first line of its latest Done, and the warnings that change how its edits are checked. The line opens
 * the session; its claims follow as batons, each opening the claim.
 */
@Component({
  selector: 'bt-session-line',
  imports: [ClaimBar, Icon],
  templateUrl: './session-line.html',
  styleUrl: './session-line.css',
})
export class SessionLine {
  readonly session = input.required<Session>();
  /** What the session does now, as the who report words it ("Write tests (step 3 of 5)"). */
  readonly step = input<string | null | undefined>(undefined);
  readonly claims = input<readonly Claim[]>([]);
  /** The claims of this session could not load: the line says so in place of the batons. */
  readonly claimsFailed = input(false);
  /** How many hold a shared claim, so the baton reads "3 holders". */
  readonly holdersOf = input<(claim: Claim) => number | undefined>(() => undefined);
  /** The pending handoff a claim is in, so its baton reads "in a handoff to Lea Park until 02:00". */
  readonly handoffOf = input<(claim: Claim) => {readonly to: string; readonly until: string} | null>(() => null);
  readonly openSession = output<Session>();
  readonly openClaim = output<Claim>();
  readonly retryClaims = output<void>();

  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);

  protected readonly state = computed(() => this.session().state);
  protected readonly stateLabel = computed(() => {
    const state = this.state();
    return state === 'ended' ? 'Ended' : STATES.sessions[state].label;
  });
  protected readonly where = computed(() => agentOnDevice(this.session().agent, this.session().device));
  protected readonly icon = computed(() => deviceIcon(this.session().device));
  protected readonly doing = computed(() => {
    const session = this.session();
    const step = this.step() ?? session.current_activity?.title ?? null;
    if (step) return {text: step, quiet: false};
    const since = new Date(session.turn_started_at ?? session.started_at);
    const seconds = Math.max(0, Math.round((this.clock.now().getTime() - since.getTime()) / 1000));
    return {text: `No activity for ${shortSpan(seconds)}`, quiet: true};
  });
  protected readonly done = computed(() => doneLine(this.session().latest_status?.text.text));
  protected readonly staleNote = computed(() => {
    const session = this.session();
    if (session.state !== 'stale') return null;
    const seconds = Math.max(0, Math.round((this.clock.now().getTime() - new Date(session.last_seen_at).getTime()) / 1000));
    const silence = session.liveness === 'calls' ? `no call for ${shortSpan(seconds)}` : `no heartbeat for ${shortSpan(seconds)}`;
    const lapse = session.claims_held > 0 ? `; claims lapse at ${absoluteTime(new Date(session.lease_end.at), this.clock.now(), this.zone)}` : '';
    return silence + lapse;
  });
  protected readonly hooksOff = computed(() => this.session().hooks_state === 'inactive');
  protected readonly adviseOnly = computed(() => this.session().enforcement_cap === 'advise');
}
