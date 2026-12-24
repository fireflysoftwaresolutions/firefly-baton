import {askedBy, confirmWords, isConfirmationId, operationWords, visibleState} from './confirm-model';

const NOW = new Date('2026-12-21T09:42:05Z');

describe('person confirmation model', () => {
  it('accepts only a pcf_ id as the contract writes it', () => {
    expect(isConfirmationId('pcf_01jfc4m8k2p6r0t4v8x2z6b0d4')).toBe(true);
    expect(isConfirmationId('pcf_01JFC4M8K2P6R0T4V8X2Z6B0D4')).toBe(false);
    expect(isConfirmationId('pcf_01jfc4m8k2p6r0t4v8x2z6b0d')).toBe(false);
    // i, l, o and u are not in the id alphabet
    expect(isConfirmationId('pcf_01jfc4m8k2p6r0t4v8x2z6b0di')).toBe(false);
    expect(isConfirmationId('dev_01jfc4m8k2p6r0t4v8x2z6b0d4')).toBe(false);
    expect(isConfirmationId(undefined)).toBe(false);
  });

  it('names the operation in plain words, and an unknown one by its parts', () => {
    expect(operationWords('applyDistribution')).toBe('Apply a plan’s distribution');
    expect(operationWords('setMemberWork')).toBe('Set capacity and skills');
    expect(operationWords('transitionMilestone')).toBe('Close, cancel or reopen a milestone');
    expect(operationWords('archiveSomethingNew')).toBe('Archive something new');
    // A device asks its person for these too (M1824): verdicts and removing someone's role in a project.
    expect(operationWords('approvePlan')).toBe('Approve a plan');
    expect(operationWords('approveStep')).toBe('Approve a step');
    expect(operationWords('approveResult')).toBe('Approve a result');
    expect(operationWords('rejectResult')).toBe('Reject a result');
    expect(operationWords('deleteProjectGrant')).toBe('Remove someone’s role in a project');
  });

  it('shows a pending confirmation past its end as expired, whatever the last answer said', () => {
    expect(visibleState({state: 'pending', expires_at: '2026-12-21T09:46:05Z'}, NOW)).toBe('pending');
    expect(visibleState({state: 'pending', expires_at: '2026-12-21T09:42:05Z'}, NOW)).toBe('expired');
    expect(visibleState({state: 'approved', expires_at: '2026-12-21T09:40:00Z'}, NOW)).toBe('approved');
    expect(visibleState({state: 'used', expires_at: '2026-12-21T09:40:00Z'}, NOW)).toBe('used');
  });

  it('names who asks with the person first, then the CLI and its device', () => {
    expect(askedBy('Lea Park', {id: 'dev_lea_mbp', name: 'lea-mbp', kind: 'local', platform: 'macos'})).toBe('Lea Park · baton CLI on lea-mbp');
  });

  it('asks to confirm a verdict as a verdict, so Approve never approves a rejection', () => {
    expect(confirmWords('rejectResult')).toEqual({question: 'Give this verdict as you?', asks: 'asks to give this verdict as you. Confirm', approve: 'Confirm', approving: 'Confirming…', approved: 'Verdict confirmed'});
    expect(confirmWords('approvePlan').approve).toBe('Confirm');
    expect(confirmWords('deleteProjectGrant')).toEqual({question: 'Approve this change?', asks: 'asks to make this change as you. Approve', approve: 'Approve', approving: 'Approving…', approved: 'Change approved'});
  });
});
