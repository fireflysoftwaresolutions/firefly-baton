import type {Device, Handoff, Token} from 'baton-ui';
import {ana, ben, claim, holder, lea, session} from 'baton-ui/testing';
import {connectorLine, connectorToken, deviceLine, everyoneAnswer, ownAnswer, platformWords, revokeSessionsLine} from './devices-model';

const now = new Date('2026-12-21T09:42:00Z');
const zone = 'Europe/Madrid';
const device = (extra: Partial<Device>): Device => ({id: 'dev_1', member: lea, kind: 'local', name: 'lea-mbp', platform: 'macos', os_version: '15', status: 'active', created_at: '2026-11-02T09:00:00Z', version: 1, ...extra});
const token = (extra: Partial<Token>): Token => ({id: 'tok_1', kind: 'connector', scopes: ['read'], device: 'dev_c', created_at: '2026-12-01T09:00:00Z', expires_at: '2027-01-20T09:42:00Z', ...extra});

describe('devices model', () => {
  it('writes platforms and the device line in words', () => {
    expect(platformWords(device({}))).toBe('macOS 15');
    expect(platformWords(device({kind: 'connector', connector_host: 'claude.ai'}))).toBe('claude.ai');
    expect(deviceLine(device({}), 1, now, zone)).toBe('1 live session · signed in Nov 2, 10:00');
    expect(deviceLine(device({last_seen_at: '2026-12-18T15:00:00Z'}), 0, now, zone)).toBe('no live session · last session Dec 18, 16:00');
  });

  it('answers what the reader has, and what the organization has', () => {
    expect(ownAnswer([device({}), device({id: 'dev_2', name: 'lea-studio'})], ['lea-mbp'])).toBe('You have 2 devices and no connector yet. lea-mbp is active now.');
    expect(ownAnswer([device({}), device({id: 'c', kind: 'connector'})], [])).toBe('You have 1 device and 1 connector.');
    expect(ownAnswer([], [])).toBe('No devices yet.');
    expect(everyoneAnswer('Acme', [device({}), device({id: 'c', kind: 'connector'}), device({id: 'x', status: 'revoked'})], 1)).toBe('Acme has 1 device and 1 connector. 1 session runs on them now.');
  });

  it('tells a connector that signed in through Claude from one with a token that ends', () => {
    expect(connectorToken([], now)).toEqual({kind: 'oauth'});
    expect(connectorLine(connectorToken([], now), now, zone)).toBe('signed in through Claude');
    const healthy = connectorToken([token({})], now);
    expect(connectorLine(healthy, now, zone)).toBe('token · ends Jan 20, 10:42 (in 30 days)');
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
