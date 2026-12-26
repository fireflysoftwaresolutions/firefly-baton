import {TestBed} from '@angular/core/testing';
import type {Claim} from 'baton-ui';
import {claim, session, visibleText} from 'baton-ui/testing';
import {answer, consoleProviders, http, me, project} from '../../testing/console-testing';
import {ConsoleSession} from '../core/session';
import {ClaimSheet} from './claim-sheet';

async function settle(fixture: {whenStable(): Promise<unknown>}): Promise<void> {
  for (let round = 0; round < 4; round++) {
    await fixture.whenStable();
    await new Promise((resolve) => setTimeout(resolve));
  }
}

async function open(record: Claim) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const signedIn = TestBed.inject(ConsoleSession).load();
  answer('/v1/me', me('admin'));
  await signedIn;
  const fixture = TestBed.createComponent(ClaimSheet);
  fixture.componentRef.setInput('claimId', record.id);
  fixture.componentRef.setInput('project', project('acme/eu-fee-launch', 'EU fee launch'));
  await settle(fixture);
  answer(`/v1/claims/${record.id}`, record);
  await settle(fixture);
  answer('/v1/sessions/ses_1', session({state: 'active'}));
  answer('/v1/projects/prj_payments/policy', {project: 'prj_payments', version: 1, document: {}, effective: {enforcement: 'advise', exempt_paths: [], shared_paths: []}, overrides: [], created_at: '2026-12-18T09:00:00Z'});
  await settle(fixture);
  return fixture.nativeElement as HTMLElement;
}

describe('ClaimSheet', () => {
  afterEach(() => http().match(() => true));

  it('says a claim in a watched folder is files in that folder, never a path in a repository', async () => {
    const element = await open(
      claim({id: 'clm_drafts', resource: {kind: 'path', patterns: ['drafts/**'], branches: '**', source: 'src_share'}, source: {id: 'src_share', kind: 'folder', name: 'Pricing share'}, queue_length: 0}),
    );
    expect(visibleText(element.querySelector('[sheet-context]'))).toBe('Files in the folder Pricing share');
  });

  it('keeps the repository for a claim in a git source, named by the claim’s source', async () => {
    const element = await open(
      claim({id: 'clm_caps', resource: {kind: 'path', patterns: ['src/fees/caps/**'], branches: '**', source: 'src_engine'}, source: {id: 'src_engine', kind: 'git', name: 'github.com/acme/fee-engine'}, queue_length: 0}),
    );
    expect(visibleText(element.querySelector('[sheet-context]'))).toBe('Path in the repository acme/fee-engine');
  });
});
