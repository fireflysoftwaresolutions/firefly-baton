import {TestBed} from '@angular/core/testing';
import {Router} from '@angular/router';
import {expectNoAxeViolations, visibleText} from 'baton-ui/testing';
import {consoleProviders} from '../../../testing/console-testing';
import {PROVIDER_TEST_CHANNEL} from './sign-in-changes';
import {TestedPage} from './tested';

const TEST = 'ipt_01jfb0q4z6x8n2m4k6h8g0f2d4';

async function render(url: string) {
  TestBed.configureTestingModule({providers: consoleProviders([{path: 'org/sign-in/tested', component: TestedPage}])});
  await TestBed.inject(Router).navigateByUrl(url);
  const fixture = TestBed.createComponent(TestedPage);
  await fixture.whenStable();
  await new Promise((resolve) => setTimeout(resolve, 350));
  await fixture.whenStable();
  return fixture.nativeElement as HTMLElement;
}

describe('TestedPage', () => {
  it('tells the Sign-in page’s tab the test ended, and says the result is there (D346)', async () => {
    const heard: unknown[] = [];
    const channel = new BroadcastChannel(PROVIDER_TEST_CHANNEL);
    channel.onmessage = (event) => heard.push(event.data);
    vi.spyOn(window, 'close').mockImplementation(() => undefined);
    const element = await render(`/org/sign-in/tested?test=${TEST}`);
    await new Promise((resolve) => setTimeout(resolve, 50));
    channel.close();
    expect(heard).toEqual([{test: TEST}]);
    expect(visibleText(element.querySelector('h1'))).toBe('Test sign-in finished');
    expect(visibleText(element.querySelector('p'))).toBe('The result is on the Sign-in page in your other tab. The test signed nobody in. You can close this window.');
    expect(element.querySelector('a')?.getAttribute('href')).toBe('/org/sign-in');
    await expectNoAxeViolations(element);
  });

  it('says the test was not recorded when its attempt had ended', async () => {
    vi.spyOn(window, 'close').mockImplementation(() => undefined);
    const element = await render('/org/sign-in/tested?problem=expired-token');
    expect(visibleText(element.querySelector('h1'))).toBe('This test sign-in was not recorded');
    expect(visibleText(element.querySelector('p'))).toBe('It took longer than 10 minutes, or this window was opened again. Start a new test from the Sign-in page.');
  });
});
