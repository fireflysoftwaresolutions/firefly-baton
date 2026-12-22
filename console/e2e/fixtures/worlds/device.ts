import type {DeviceApprovalView} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

/** Sign-ins waiting for approval, by user code: a new device, admin rights, a device signed in before, an expired one. */
export function deviceRequests(reader: Person): Map<string, DeviceApprovalView> {
  const mbp = {id: 'dev_lea_mbp', member: ref(reader), kind: 'local' as const, name: 'lea-mbp', platform: 'macos' as const, os_version: '15', status: 'active' as const, created_at: '2026-11-02T09:00:00Z', version: 1};
  const request = (code: string, extra: Partial<DeviceApprovalView>): DeviceApprovalView => ({
    user_code: code,
    device_name: 'lea-studio',
    platform: 'macos 15 on arm64',
    ip_country: 'Spain',
    created_at: at(-1),
    expires_at: at(9),
    reuses_device: null,
    purpose: 'device',
    ...extra,
  });
  return new Map([
    ['WDJB-MJHT', request('WDJB-MJHT', {})],
    ['SAME-DEVC', request('SAME-DEVC', {device_name: 'lea-mbp', reuses_device: mbp})],
    ['KRTN-PWQL', request('KRTN-PWQL', {device_name: 'lea-mbp', purpose: 'admin', reuses_device: mbp})],
    ['NOAD-DEVC', request('NOAD-DEVC', {device_name: 'lea-tablet', purpose: 'admin', reuses_device: null})],
    ['XPRD-OLDC', request('XPRD-OLDC', {created_at: at(-12), expires_at: at(-2)})],
    // A code that signed a device in at 10:43; the request says so itself (state and used_at).
    ['USED-NOTE', request('USED-NOTE', {state: 'used', used_at: '2026-12-21T09:43:00Z'})],
  ]);
}

/** Codes the server refuses outright: locked after 5 tries, already used. */
export const LOCKED = new Set(['LOCK-EDTR']);
export const USED = new Set(['USED-CODE']);
