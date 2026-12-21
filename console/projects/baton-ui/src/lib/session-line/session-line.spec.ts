import {Component, signal} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {ana, claim, expectNoAxeViolations, session, spokenText, visibleText} from '../../../testing';
import type {Claim, Session} from '../api';
import {provideFixedClock} from '../time/clock';
import {SessionLine, doneLine} from './session-line';

@Component({
  imports: [SessionLine],
  template: `<bt-session-line [session]="session()" [step]="step()" [claims]="claims()" [claimsFailed]="failed()" (openSession)="opened.push($event.id)" (openClaim)="opened.push($event.id)" (retryClaims)="opened.push('retry')" />`,
})
class Host {
  readonly session = signal<Session>(session({latest_status: {id: 'stb_1', session: 'ses_1', text: {text: '**Done:** split the refund handler into three services\n**Next:** tests', author: ana}, posted_at: '2026-12-21T09:31:00Z'}}));
  readonly step = signal<string | null>('Write tests (step 3 of 5)');
  readonly claims = signal<Claim[]>([claim()]);
  readonly failed = signal(false);
  readonly opened: string[] = [];
}

async function render(change: (host: Host) => void = () => undefined) {
  const fixture = TestBed.createComponent(Host);
  change(fixture.componentInstance);
  await fixture.whenStable();
  const line: HTMLButtonElement = fixture.nativeElement.querySelector('button.session');
  return {fixture, line};
}

describe('SessionLine', () => {
  beforeEach(() => TestBed.configureTestingModule({providers: provideFixedClock(new Date('2026-12-21T10:42:00+01:00'))}));

  it('reads the first Done line of a status block without its Markdown', () => {
    expect(doneLine('- **Done:** merged the fix\n- **Check:** ✓ 214 tests')).toBe('merged the fix');
    expect(doneLine('No done here')).toBeNull();
  });

  it('shows state, agent and device, branch, step and the latest Done', async () => {
    const {line} = await render();
    expect(visibleText(line)).toBe('Active Claude Code on ana-mbp feat/refunds Write tests (step 3 of 5) · Done: split the refund handler into three services');
    expect(spokenText(line)).toMatch(/^Active, Claude Code on ana-mbp, feat\/refunds, Write tests/);
  });

  it('writes missing values as words', async () => {
    const {line} = await render((host) => {
      host.session.set(session({branch: null, state: 'idle', turn_started_at: '2026-12-21T09:24:00Z'}));
      host.step.set(null);
      host.claims.set([]);
    });
    expect(visibleText(line)).toBe('Idle Claude Code on ana-mbp No activity for 18 min');
  });

  it('says when a stale session’s claims lapse, and warns about hooks that are off or advise only', async () => {
    const {line} = await render((host) =>
      host.session.set(session({state: 'stale', last_seen_at: '2026-12-21T09:39:00Z', lease_end: {at: '2026-12-21T09:50:00Z', seconds_remaining: 480}, hooks_state: 'inactive', enforcement_cap: 'advise'})),
    );
    const notes = [...line.querySelectorAll('.note')].map((note) => visibleText(note));
    expect(notes).toEqual(['no heartbeat for 3 min; claims lapse at 10:50', 'hooks off: edits are not checked', 'warnings only (no runner identity)']);
  });

  it('opens the session from the line and a claim from its baton, outside the line', async () => {
    const {fixture, line} = await render();
    line.click();
    const bar = fixture.nativeElement.querySelector('bt-claim-bar button') as HTMLButtonElement;
    expect(line.contains(bar)).toBe(false);
    bar.click();
    expect(fixture.componentInstance.opened).toEqual(['ses_1', 'clm_1']);
    await expectNoAxeViolations(fixture.nativeElement);
  });

  it('says in place when the claims could not load, with a retry', async () => {
    const {fixture} = await render((host) => host.failed.set(true));
    const failed = fixture.nativeElement.querySelector('.claims-failed');
    expect(visibleText(failed)).toBe('Claims could not load. Retry');
    (failed.querySelector('button') as HTMLButtonElement).click();
    expect(fixture.componentInstance.opened).toEqual(['retry']);
  });
});
