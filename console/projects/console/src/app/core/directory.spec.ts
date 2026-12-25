import {TestBed} from '@angular/core/testing';
import type {Agent} from 'baton-ui';
import {answer, consoleProviders} from '../../testing/console-testing';
import {Directory} from './directory';

describe('Directory', () => {
  it('keeps no agent for a person herself in the console or a terminal, so no picker offers one (host_kind direct, D726)', async () => {
    TestBed.configureTestingModule({providers: consoleProviders()});
    const directory = TestBed.inject(Directory);
    const loading = directory.load();
    const lea = {id: 'mbr_lea', display_name: 'Lea Park'};
    const agents: Agent[] = [
      {id: 'agt_lea_code', member: lea, host_kind: 'claude-code', label: 'Claude Code', version: 1},
      {id: 'agt_lea_direct', member: lea, host_kind: 'direct', label: '', version: 1},
    ];
    answer('/v1/members', {items: [], next_cursor: null});
    answer('/v1/agents', {items: agents, next_cursor: null});
    answer('/v1/teams', {items: [], next_cursor: null});
    await loading;
    expect(directory.agents().map((agent) => agent.id)).toEqual(['agt_lea_code']);
    expect(directory.agentById().has('agt_lea_direct')).toBe(false);
  });
});
