import {Component} from '@angular/core';
import {RouterOutlet} from '@angular/router';
import {LiveRegion, ToastOutlet} from 'baton-ui/core';

@Component({
  selector: 'bt-root',
  imports: [RouterOutlet, LiveRegion, ToastOutlet],
  template: `
    <router-outlet />
    <bt-toasts />
    <bt-live-region />
  `,
})
export class App {}
