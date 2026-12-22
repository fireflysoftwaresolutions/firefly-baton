import type {Device, Handoff, Token} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import {agentsOn, connectorToken, devicesContext, everyoneContext, kindWords, nowWords, platformWords, revokeSessionsLine, tokenFact} from './devices-model';

const now = new Date('2026-12-21T09:42:00Z');
const zone = 'Europe/Madrid';
const device = (extra: Partial<Device>): Device => ({id: 'dev_1', member: lea, kind: 'local', name: 'lea-mbp', platform: 'macos', os_version: '15', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1, ...extra});
const token = (extra: Partial<Token>): Token => ({id: 'tok_1', kind: 'connector', scopes: ['read'], device: 'dev_c', created_at: '2026-12-01T09:00:00Z', expires_at: '2027-01-20T09:42:00Z', ...extra});

describe('devices model', () => {
  it('writes platforms and the kind of a device in words', () => {
    expect(platformWords(device({}))).toBe('macOS 15');
    expect(platformWords(device({kind: 'connector', connector_host: 'claude.ai'}))).toBe('claude.ai');
    expect(kindWords(device({}), null, now, zone)).toBe('macOS 15');
    expect(kindWords(device({kind: 'cloud', platform: 'cloud', os_version: null}), null, now, zone)).toBe('Cloud environment');
    expect(kindWords(device({kind: 'connector'}), {kind: 'oauth'}, now, zone)).toBe('Connector, signed in through Claude');
    expect(kindWords(device({kind: 'connector'}), {kind: 'token', ends: new Date('2027-01-20T09:42:00Z'), state: 'ok'}, now, zone)).toBe('Connector, token until Jan 20');
  });

  it('says what runs on a device now, by the liveliest session, and when it last worked', () => {
    const on = (state: 'active' | 'idle' | 'stale' | 'ended') => session({id: state, state});
    expect(nowWords(device({}), [on('active'), on('idle')], now, zone)).toEqual({state: 'active', text: '2 live sessions', warn: false});
    expect(nowWords(device({}), [on('idle')], now, zone)).toEqual({state: 'idle', text: '1 idle session', warn: false});
    expect(nowWords(device({}), [on('stale')], now, zone)).toEqual({state: 'stale', text: '1 stale session', warn: true});
    expect(nowWords(device({last_seen_at: '2026-12-18T15:00:00Z'}), [on('ended')], now, zone)).toEqual({state: null, text: 'Last session Dec 18', warn: false});
    expect(nowWords(device({kind: 'connector', last_seen_at: null}), [], now, zone)).toEqual({state: null, text: 'No call yet', warn: false});
  });

  it('names the agents that worked on a device, once each', () => {
    const claude = {id: 'agt_1', host_kind: 'claude_code', label: 'Claude Code'};
    expect(agentsOn([session({id: 'a', agent: claude}), session({id: 'b', agent: claude}), session({id: 'c', agent: {id: 'agt_2', host_kind: 'codex', label: 'Codex'}})])).toEqual(['Claude Code', 'Codex']);
    expect(agentsOn([])).toEqual([]);
  });

  it('answers what acts for the reader, and what the organization has', () => {
    const studio = device({id: 'dev_2', name: 'lea-studio'});
    const connector = device({id: 'c', kind: 'connector', name: 'Claude'});
    expect(devicesContext([device({}), studio, connector], ['lea-mbp'])).toBe('2 machines and 1 chat connector act for you; lea-mbp is active now');
    expect(devicesContext([device({}), studio], [])).toBe('2 machines act for you; no chat connector');
    expect(devicesContext([connector], [])).toBe('1 chat connector acts for you; no machine yet');
    expect(devicesContext([], [])).toBe('Nothing acts for you yet');
    expect(everyoneContext('Acme', [device({}), connector, device({id: 'x', status: 'revoked'})], 1)).toBe('2 devices and connectors in Acme, 1 with live sessions');
  });

  it('says when a token ends and when it was last used', () => {
    expect(tokenFact(token({expires_at: '2027-03-18T09:00:00Z', last_used_at: '2026-12-18T09:00:00Z'}), now, zone)).toBe('Ends Mar 18; last used Dec 18');
    expect(tokenFact(token({expires_at: '2027-03-18T09:00:00Z', last_used_at: null}), now, zone)).toBe('Ends Mar 18; never used');
  });

  it('tells a connector that signed in through Claude from one with a token that ends', () => {
    expect(connectorToken([], now)).toEqual({kind: 'oauth'});
    expect(connectorToken([token({})], now)).toEqual({kind: 'token', ends: new Date('2027-01-20T09:42:00Z'), state: 'ok'});
    expect(connectorToken([token({expires_at: '2026-12-26T09:42:00Z'})], now)).toMatchObject({state: 'soon'});
    expect(connectorToken([token({expires_at: '2026-12-20T09:42:00Z'})], now)).toMatchObject({state: 'expired'});
    expect(connectorToken([token({revoked_at: '2026-12-20T09:00:00Z'})], now)).toEqual({kind: 'oauth'});
  });

  it('computes what revoking a device does to its sessions (F6, C13)', () => {
    expect(revokeSessionsLine([], 'mem_lea')).toBe('No session runs on it now, so no claim is released.');
    const handoff = {sender: {member: ana}, receiver: {kind: 'member', member: lea}} as unknown as Handoff;
    const carried = [claim({id: 'a', carried_by: 'hof_1'}), claim({id: 'b', carried_by: 'hof_1', resource: {kind: 'path', patterns: ['docs/refunds.md'], branches: '**'}})];
    expect(revokeSessionsLine([{session: session({}), claims: carried, queues: new Map(), handoffs: new Map([['hof_1', handoff]])}], 'mem_lea')).toBe(
      'Its 1 live session ends. src/api/** and docs/refunds.md stay in Ana’s handoff to you.',
    );
    const waiter = claim({id: 'w', state: 'waiting', queue_position: 1, holder: holder(ben), resource: {kind: 'path', patterns: ['src/api/users.py'], branches: '**'}});
    expect(revokeSessionsLine([{session: session({}), claims: [claim({})], queues: new Map([['clm_1', [waiter]]]), handoffs: new Map()}, {session: session({id: 's2'}), claims: [], queues: new Map(), handoffs: new Map()}], null)).toBe(
      'Its 2 live sessions end. src/api/** is released, and Ben Okafor, 1st waiting, gets src/api/users.py.',
    );
  });
});
