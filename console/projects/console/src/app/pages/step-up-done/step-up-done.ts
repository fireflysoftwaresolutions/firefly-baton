import {Component, OnInit, signal} from '@angular/core';
import {STEP_UP_CHANNEL} from '../../core/step-up';

/**
 * Where the step-up sign-in window lands: it tells the console tab that the reader signed in again, then closes.
 * When the browser keeps it open (it was not opened as a window), it says what to do.
 */
@Component({
  selector: 'bt-step-up-done',
  template: `
    <main class="done" id="main">
      <h1>Signed in again</h1>
      @if (stayed()) {
        <p>Go back to your baton tab: the action you were taking is waiting there with your reason. You can close this window.</p>
      } @else {
        <p>Going back to baton…</p>
      }
    </main>
  `,
  styles: `
    .done {
      max-width: 440px;
      margin: 0 auto;
      padding: var(--space-16) var(--space-6);
      display: grid;
      gap: var(--space-3);
    }
    h1 {
      font: var(--type-title-md);
    }
  `,
})
export class StepUpDone implements OnInit {
  protected readonly stayed = signal(false);

  ngOnInit(): void {
    const channel = new BroadcastChannel(STEP_UP_CHANNEL);
    channel.postMessage({signedIn: true});
    channel.close();
    window.close();
    setTimeout(() => this.stayed.set(true), 300);
  }
}
