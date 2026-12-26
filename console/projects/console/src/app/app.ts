import {Component, inject} from '@angular/core';
import {RouterOutlet} from '@angular/router';
import {LiveRegion, ToastOutlet} from 'baton-ui/core';
import {FirstPaint, ShellFrame} from './shell/shell-frame';

@Component({
  selector: 'bt-root',
  imports: [RouterOutlet, LiveRegion, ShellFrame, ToastOutlet],
  template: `
    <!-- While the sign-in check runs, the shell's frame, so the first paint is never an empty page. -->
    @if (firstPaint.target(); as url) {
      <bt-shell-frame [url]="url" />
    }
    <router-outlet />
    <bt-toasts />
    <bt-live-region />
  `,
})
export class App {
  protected readonly firstPaint = inject(FirstPaint);
}
