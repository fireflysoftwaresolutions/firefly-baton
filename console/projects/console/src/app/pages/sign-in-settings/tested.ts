import {Component, OnInit, ViewEncapsulation, inject} from '@angular/core';
import {toSignal} from '@angular/core/rxjs-interop';
import {ActivatedRoute, RouterLink} from '@angular/router';
import {map} from 'rxjs';
import {PROVIDER_TEST_CHANNEL} from './sign-in-changes';

/**
 * Where a test sign-in's window lands (D346): /auth/callback recorded the result and signed nobody in. The page tells
 * the Sign-in page's tab over a same-origin channel, so it shows the result at once, then tries to close; when the
 * browser keeps it open it says where the result is. A test whose attempt had ended comes with ?problem=.
 */
@Component({
  selector: 'bt-tested',
  imports: [RouterLink],
  template: `
    <main class="gate" id="main">
      <div class="gate-card">
        @if (problem()) {
          <h1 class="page">This test sign-in was not recorded</h1>
          <p>It took longer than 10 minutes, or this window was opened again. Start a new test from the Sign-in page.</p>
        } @else {
          <h1 class="page">Test sign-in finished</h1>
          <p>The result is on the Sign-in page in your other tab. The test signed nobody in. You can close this window.</p>
        }
        <a class="btn" routerLink="/org/sign-in">Open the Sign-in page</a>
      </div>
    </main>
  `,
  styleUrl: '../../../../../baton-ui/src/styles/screens/gates.css',
  encapsulation: ViewEncapsulation.None,
})
export class TestedPage implements OnInit {
  private readonly route = inject(ActivatedRoute);
  private readonly params = toSignal(this.route.queryParamMap.pipe(map((params) => params)));
  protected readonly problem = () => this.params()?.get('problem') ?? null;

  ngOnInit(): void {
    const test = this.route.snapshot.queryParamMap.get('test');
    if (test && /^ipt_[0-9a-hjkmnp-tv-z]{26}$/.test(test)) {
      const channel = new BroadcastChannel(PROVIDER_TEST_CHANNEL);
      channel.postMessage({test});
      channel.close();
      // A window the Sign-in page opened closes itself; any other stays with the words above.
      setTimeout(() => window.close(), 300);
    }
  }
}
