import {Component, computed, input} from '@angular/core';
import type {Attribution as AttributionRecord, HolderSummary} from '../api';
import {Icon} from '../icon/icon';
import {Time} from '../time/time';
import {agentOnDevice, deviceIcon} from './agents';

type Chain = AttributionRecord | HolderSummary;

/**
 * Who did it, in one line, most human first: "Ana Ruiz · Claude Code on ana-mbp · session started 09:58".
 * Covers devices, connectors, cloud sessions, people in the console, service accounts acting for a member, an
 * agent's lane after its session's line ("Ben Okafor · Claude Code on ben-xps (lane review)"), the reader's other
 * session and erased members ("Former member 7"), whose pseudonym the server sends in lowercase.
 */
@Component({
  selector: 'bt-attribution',
  imports: [Icon, Time],
  template: `
    <span class="line">
      @if (other()) {
        <span>Your other session</span>
      } @else {
        <bdi class="who">{{ who() }}</bdi>
      }
      @if (where(); as where) {
        <span class="sep" aria-hidden="true"> · </span><span class="vh">, </span>
        <span class="where" [attr.title]="where.lane === where.wholeLane ? null : where.agent + ' ' + where.wholeLane">
          <span class="agent"><bt-icon [name]="icon()" [size]="14" /> {{ where.agent }}</span>
          @if (where.lane === where.wholeLane) {
            @if (where.lane) {
              {{ ' ' }}<span class="lane">{{ where.lane }}</span>
            }
          } @else {
            {{ ' ' }}<span class="lane" aria-hidden="true">{{ where.lane }}</span><span class="vh">{{ where.wholeLane }}</span>
          }
        </span>
      }
      @if (started(); as started) {
        <span class="sep" aria-hidden="true">{{ other() ? ', ' : ' · ' }}</span><span class="vh">, </span>
        <span>{{ other() ? 'started' : 'session started' }} <bt-time [at]="started" /></span>
      }
    </span>
  `,
  styles: `
    .who {
      font-weight: 600;
    }
    /* The agent on its device never breaks inside; its lane follows as text, so what comes after the line keeps to
       the lane's row: a comma never starts a row. */
    .agent {
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }
    .lane {
      white-space: nowrap;
    }
  `,
})
export class AttributionLine {
  readonly chain = input.required<Chain>();
  readonly showStart = input(false);

  protected readonly other = computed(() => 'your_other_session' in this.chain() && (this.chain() as HolderSummary).your_other_session);
  protected readonly icon = computed(() => deviceIcon(this.chain().device));

  protected readonly who = computed(() => {
    const chain = this.chain();
    const record = chain as AttributionRecord;
    if (record.service_account) {
      const forWhom = record.on_behalf_of ?? record.member;
      return forWhom ? `${record.service_account.name}, for ${forWhom.display_name}` : record.service_account.name;
    }
    const member = chain.member;
    if (!member) return 'Someone outside baton';
    return member.former ? member.display_name.replace(/^\p{Ll}/u, (first) => first.toUpperCase()) : member.display_name;
  });

  /** The agent on its device, and its lane as the line shows it and whole, for the tooltip and spoken words. */
  protected readonly where = computed<{readonly agent: string; readonly lane: string; readonly wholeLane: string} | null>(() => {
    const chain = this.chain();
    if ((chain as AttributionRecord).service_account) return null;
    if (!chain.agent && !chain.device) return null;
    const agent = agentOnDevice(chain.agent, chain.device);
    const label = (chain as AttributionRecord).lane?.label;
    if (!label) return {agent, lane: '', wholeLane: ''};
    // A label longer than 32 characters shows its first 30 and an ellipsis: "(lane Review the ledger export pagin…)".
    const letters = [...label];
    return {agent, lane: `(lane ${letters.length > 32 ? `${letters.slice(0, 30).join('')}…` : label})`, wholeLane: `(lane ${label})`};
  });

  protected readonly started = computed(() => (this.showStart() || this.other() ? this.chain().session?.started_at ?? null : null));
}
