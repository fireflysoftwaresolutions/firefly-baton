import type {DataRequest} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

/** Data requests at the moment: Lea's export ready to download once, and Cara's erasure waiting for an admin. */
export function buildDataRequests(reader: Person): DataRequest[] {
  const requests: DataRequest[] = [
    {
      id: 'dtr_lea_export',
      kind: 'export',
      member: ref('lea'),
      state: 'completed',
      due_at: at(-1),
      completed_at: at(-2),
      download_until: at(24 * 60 - 2),
      downloaded_at: null,
      created_at: at(-62),
    },
    {id: 'dtr_cara_erasure', kind: 'erasure', member: ref('cara'), state: 'requested', due_at: '2027-01-18T09:00:00Z', created_at: '2026-12-19T09:00:00Z'},
    {id: 'dtr_ana_export', kind: 'export', member: ref('ana'), state: 'running', due_at: at(50), created_at: at(-10)},
  ];
  return reader === 'lea' ? requests : requests.filter((request) => request.member.id === ref(reader).id);
}
