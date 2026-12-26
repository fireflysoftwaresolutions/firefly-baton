import type {DataRequest} from '../../../projects/baton-ui/src/lib/api/index.ts';
import {at, ref, type Person} from '../world.ts';

/**
 * Data requests at the moment: Lea's export ready to download once, Cara's erasure waiting for an admin, Ana's export
 * being prepared, and Ben's export that failed 5 passes in a row (D647), so he may ask again.
 */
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
    {id: 'dtr_ben_export', kind: 'export', member: ref('ben'), state: 'failed', due_at: at(-4 * 60), completed_at: null, created_at: at(-5 * 60)},
  ];
  return reader === 'lea' ? requests : requests.filter((request) => request.member.id === ref(reader).id);
}
