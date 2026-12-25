import {Component, viewChild} from '@angular/core';
import {TestBed} from '@angular/core/testing';
import {type TestRequest} from '@angular/common/http/testing';
import {Router} from '@angular/router';
import {type SearchHit} from 'baton-ui';
import {consoleProviders, http} from '../../testing/console-testing';
import {CommandPalette} from './command-palette';

// The palette's search (console.md, Search or jump to): GET /v1/search answers a comment's hit with its item's id, #
// and the comment's id (SearchHit.ref), and the palette opens that item at the comment.

@Component({imports: [CommandPalette], template: `<bt-command-palette />`})
class Host {
  readonly palette = viewChild.required(CommandPalette);
}

const comment = (ref: string, title: string): SearchHit => ({kind: 'comment', ref, title, snippet: 'rounding differs for JPY', project: 'prj_01jfb0q4z6x8n2m4k6h8g0f2d4', rank: 0.9});
const plan = (ref: string, title: string): SearchHit => ({kind: 'plan', ref, title, snippet: 'fee caps hold in the tests', project: 'prj_01jfb0q4z6x8n2m4k6h8g0f2d4', rank: 0.8});

/** Opens the palette, types the query, answers its search with `hits`, and returns the Work options and a way to choose one. */
async function searchFor(query: string, hits: SearchHit[]) {
  TestBed.configureTestingModule({providers: consoleProviders()});
  const router = TestBed.inject(Router);
  const opened: string[] = [];
  vi.spyOn(router, 'navigateByUrl').mockImplementation(async (url) => {
    opened.push(String(url));
    return true;
  });
  const fixture = TestBed.createComponent(Host);
  await fixture.whenStable();
  fixture.componentInstance.palette().open();
  await fixture.whenStable();
  const dialog = (fixture.nativeElement as HTMLElement).querySelector('dialog.palette') as HTMLDialogElement;
  const field = dialog.querySelector('input')!;
  field.value = query;
  field.dispatchEvent(new Event('input'));
  // The palette asks baton 200 ms after the last key: wait for that request, up to 2 seconds, not for a fixed time.
  let asked: TestRequest[] = [];
  for (let round = 0; round < 80 && !asked.length; round++) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    asked = http().match((request) => request.url === '/v1/search');
  }
  expect(asked).toHaveLength(1);
  const [sent] = asked;
  expect(sent.request.params.get('q')).toBe(query);
  sent.flush({items: hits, next_cursor: null});
  // The answer lands a task later, as baton's would.
  await new Promise((resolve) => setTimeout(resolve));
  await fixture.whenStable();
  const work = [...dialog.querySelectorAll('[role=group][aria-label=Work] [role=option]')] as HTMLElement[];
  const choose = async (label: string) => {
    work.find((option) => option.querySelector('.trunc')?.textContent === label)!.click();
    await fixture.whenStable();
  };
  return {work: work.map((option) => [option.querySelector('.trunc')?.textContent, option.querySelector('.hint')?.textContent]), choose, opened};
}

describe('CommandPalette', () => {
  it('offers a comment the search finds under Work and opens its item at the comment (AC-149)', async () => {
    const {work, choose, opened} = await searchFor('JPY', [comment('T-ihu5cyodam75#cmt_01jfb0q4z6x8n2m4k6h8g0f2d4', 'Comment on T-ihu5cyodam75')]);
    expect(work).toEqual([['Comment on T-ihu5cyodam75 · comment', 'T-ihu5cyodam75']]);
    await choose('Comment on T-ihu5cyodam75 · comment');
    expect(opened).toEqual(['/items/T-ihu5cyodam75#cmt_01jfb0q4z6x8n2m4k6h8g0f2d4']);
  });

  it('opens a comment on an item of any type, whatever its prefix', async () => {
    const {work, choose, opened} = await searchFor('JPY', [
      comment('DOC-ii8w0c8hd2lm#cmt_01jfb0q4z6x8n2m4k6h8g0f2d5', 'Comment on DOC-ii8w0c8hd2lm'),
      comment('RS-ii8w0a1mzk3d#cmt_01jfb0q4z6x8n2m4k6h8g0f2d6', 'Comment on RS-ii8w0a1mzk3d'),
    ]);
    expect(work.map(([label]) => label)).toEqual(['Comment on DOC-ii8w0c8hd2lm · comment', 'Comment on RS-ii8w0a1mzk3d · comment']);
    await choose('Comment on RS-ii8w0a1mzk3d · comment');
    expect(opened).toEqual(['/items/RS-ii8w0a1mzk3d#cmt_01jfb0q4z6x8n2m4k6h8g0f2d6']);
  });

  it('opens a requirement the search finds in its plan’s text, where its anchor is, and a plan at its own page', async () => {
    const {choose, opened} = await searchFor('fee caps', [plan('P-ii8w0plan01#R2.1', 'R2.1 The fee caps hold'), plan('P-ii8w0plan01', 'EU fee launch plan')]);
    await choose('R2.1 The fee caps hold · plan');
    await choose('EU fee launch plan · plan');
    expect(opened).toEqual(['/plans/P-ii8w0plan01/text#R2.1', '/plans/P-ii8w0plan01']);
  });
});
