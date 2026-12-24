import {TestBed} from '@angular/core/testing';
import {userEvent} from 'vitest/browser';
import type {Me, Organization} from 'baton-ui';
import {visibleText} from 'baton-ui/testing';
import {ConsoleSession} from '../../core/session';
import {answer, consoleProviders, http, me} from '../../../testing/console-testing';
import {DevicesPage} from './devices';

// Connect Claude for a member on any individual plan (R38.20): a custom connector is added in the member's own Claude
// account, so the steps never send anyone to a Team or Enterprise owner or admin.

const acme: Organization = {...me().organization, surfaces: {claude_connectors: true, chatgpt_app: false, api_tokens: true}};

async function openConnectClaude() {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const session = TestBed.inject(ConsoleSession);
  const signedIn = session.load();
  const base = me('member');
  answer('/v1/me', {...base, member: {...base.member!, id: 'mbr_cara', display_name: 'Cara Lind'}} satisfies Me);
  await signedIn;
  const fixture = TestBed.createComponent(DevicesPage);
  fixture.componentRef.setInput('connect', 'claude');
  for (let round = 0; round < 5; round++) {
    await fixture.whenStable();
    answer('/v1/organization', acme);
    for (const request of http().match(() => true)) request.flush({items: [], next_cursor: null});
    await new Promise((resolve) => setTimeout(resolve));
  }
  await fixture.whenStable();
  return {fixture, sheet: (fixture.nativeElement as HTMLElement).querySelector('bt-sheet')!};
}

describe('Connect Claude', () => {
  it('says where to add the connector in the member’s own Claude, gives the address and the token path, and the Free plan’s limit, with no admin step (AC-262)', async () => {
    const {fixture, sheet} = await openConnectClaude();
    expect(sheet.querySelector('dialog')!.open).toBe(true);
    const claude = sheet.querySelector('section[aria-labelledby="in-claude-t"]')!;
    expect([...claude.querySelectorAll('ol > li')].map((step) => visibleText(step))).toEqual([
      'Open Customize, then Connectors, then Add custom connector.',
      `Name it baton and paste this address: ${location.origin}/mcp Copy`,
      'Select Connect and sign in with your Acme account.',
      'In a chat, ask “what is on the baton board?” Claude shows on this page within a minute.',
    ]);
    // The address to copy, with its copy button.
    expect(visibleText(claude.querySelector('bt-command code'))).toBe(`${location.origin}/mcp`);
    expect(claude.querySelector('bt-command button')).not.toBeNull();
    expect(visibleText(claude.querySelector('.plan-note'))).toBe('It works in claude.ai, the desktop app, Cowork and on your phone. On Claude’s Free plan you can add one custom connector.');
    // Nothing asks an owner or an admin of a Team or Enterprise plan to do anything.
    expect(visibleText(sheet)).not.toMatch(/\b(owner|admin|administrator|Team plan|Enterprise)\b/i);

    // The token path (R16.7): when signing in through Claude fails, a connector token instead.
    const fails = sheet.querySelector('section[aria-labelledby="fails-t"]')!;
    expect(visibleText(fails)).toContain('Connect with a baton token instead. It lasts 30 days; you paste it into Claude once.');
    await userEvent.click([...fails.querySelectorAll<HTMLButtonElement>('button')].find((button) => visibleText(button) === 'Use a token instead')!);
    await fixture.whenStable();
    expect(visibleText(sheet.querySelector('#tf-t'))).toBe('Make a connector token');
  });
});
