import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import {provideFixedClock} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {FakeHost} from '../../testing/fake-host';
import {NOW, ZONE, anaToLea, feesByCountry, paymentsChatOnly, type World} from '../../testing/worlds';
import {BRIDGE_TRANSPORT} from './bridge';
import {LiveBoardApp} from './live-board';

// Accepting a handoff on the chat board when the reader's only live session in the project is this chat: git paths
// cannot work in a chat, so by default they park for the reader's next coding session, and a mixed handoff splits.

const until = (check: () => void) => vi.waitFor(check, {timeout: 4000, interval: 20});

async function open(world: World) {
  const host = new FakeHost(world);
  TestBed.configureTestingModule({providers: [{provide: BRIDGE_TRANSPORT, useValue: host}, ...provideFixedClock(new Date(NOW), ZONE)]});
  const fixture = TestBed.createComponent(LiveBoardApp);
  const root = fixture.nativeElement as HTMLElement;
  document.body.append(root);
  await until(() => expect(root.querySelector('.fresh')?.textContent).toContain('Updated'));
  await fixture.whenStable();
  const card = () => root.querySelector('bt-handoff-card')!;
  const options = () => [...card().querySelectorAll('bt-session-pick label')].map((label) => ({text: visibleText(label), checked: label.querySelector<HTMLInputElement>('input')!.checked}));
  const outcome = () => visibleText(card().querySelector('.consequence'));
  const accept = () => [...card().querySelectorAll<HTMLButtonElement>('footer button')].find((button) => visibleText(button) === 'Accept handoff')!;
  return {host, fixture, root, card, options, outcome, accept};
}

afterEach(() => document.querySelectorAll('bt-live-board').forEach((element) => element.remove()));

describe('accepting a handoff in a chat', () => {
  it('parks git paths for the next coding session by default, with the hold’s end, and offers this chat with its lapse (AC-196)', async () => {
    // Ana's handoff carries src/api/** and docs/refunds.md, git paths of Payments; the reader's only live session in
    // Payments is this claude.ai chat, and Payments holds parked claims for 2 hours.
    const {host, fixture, options, outcome, accept} = await open(paymentsChatOnly);
    expect(options()).toEqual([
      {text: 'Your next Claude Code or Codex session in Payments baton parks them for you until 12:42 (Payments’ maximum hold of 2 hours).', checked: true},
      {text: 'Claude Cowork, active now A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.', checked: false},
    ]);
    expect(outcome()).toContain('baton parks src/api/** and docs/refunds.md for you');
    expect(outcome()).toContain('If none starts by 12:42 (Payments’ maximum hold of 2 hours), they expire.');

    // Chosen instead, the chat says when its claims would lapse; the reader goes back to the default and accepts.
    const radios = [...document.querySelectorAll<HTMLInputElement>('bt-handoff-card bt-session-pick input[type=radio]')];
    await userEvent.click(radios[1]);
    await fixture.whenStable();
    expect(outcome()).toMatch(/\b10:52\b/);
    await userEvent.click(radios[0]);
    await fixture.whenStable();
    await userEvent.click(accept());
    // No session is named, so baton parks the git paths for the reader (the server's default, R35.12).
    await until(() => expect(host.callsOf('baton_handoff_respond')).toHaveLength(1));
    expect(host.callsOf('baton_handoff_respond')[0].arguments).toEqual({session: 'ses_lea_paychat', handoff: 'hof_ana_to_lea', action: 'accept'});
  });

  it('splits a handoff of a git path and a section by default: the path parks, the section comes to this chat (AC-260)', async () => {
    const mixed: World = {...paymentsChatOnly, board: {...paymentsChatOnly.board, my_pending_handoffs: [{...anaToLea, claims: [anaToLea.claims[0], feesByCountry]}]}};
    const {host, options, outcome, accept} = await open(mixed);
    expect(options()[0]).toEqual({
      text: 'Split them: code waits for your next Claude Code or Codex session, the section goes to this chat src/api/** parks for your next Claude Code or Codex session in Payments, until 12:42. EU fee report.docx › 3 Fees by country goes to your claude.ai chat now.',
      checked: true,
    });
    // Before it runs, the accept says what happens to each claim.
    expect(outcome()).toBe(
      'When you accept, your claude.ai chat holds EU fee report.docx › 3 Fees by country with a new token, and baton parks src/api/** for your next Claude Code or Codex session in Payments until 12:42. Others see it as parked for you. You become the assignee of Refunds API and T-ih0ledger0001.',
    );
    await userEvent.click(accept());
    await until(() => expect(host.callsOf('baton_handoff_respond')).toHaveLength(1));
    // The split is baton's default: no session named, nothing parked on purpose.
    expect(host.callsOf('baton_handoff_respond')[0].arguments).toEqual({session: 'ses_lea_paychat', handoff: 'hof_ana_to_lea', action: 'accept'});
  });
});
