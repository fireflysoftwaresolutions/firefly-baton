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
        <span class="where"><bt-icon [name]="icon()" [size]="14" /> {{ where }}</span>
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
    .where {
      display: inline-flex;
      align-items: center;
      gap: 4px;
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

  protected readonly where = computed(() => {
    const chain = this.chain();
    if ((chain as AttributionRecord).service_account) return null;
    if (!chain.agent && !chain.device) return null;
    const lane = (chain as AttributionRecord).lane?.label;
    return lane ? `${agentOnDevice(chain.agent, chain.device)} (lane ${lane})` : agentOnDevice(chain.agent, chain.device);
  });

  protected readonly started = computed(() => (this.showStart() || this.other() ? this.chain().session?.started_at ?? null : null));
}
