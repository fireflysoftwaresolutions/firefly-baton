import {Location} from '@angular/common';
import {Injectable, inject} from '@angular/core';
import {Router} from '@angular/router';

/**
 * Sheets live in the URL (`/projects/acme/eu-fee-launch/live?session=ses_…`), so a sheet can be linked and the
 * browser's back closes it.
 * Opening pushes a history entry; closing goes back when this page pushed it, and otherwise drops the parameter.
 */
@Injectable({providedIn: 'root'})
export class SheetRoute {
  private readonly router = inject(Router);
  private readonly location = inject(Location);
  private pushed = new Set<string>();

  open(param: string, value: string, clear: readonly string[] = []): void {
    const queryParams: Record<string, string | null> = {[param]: value};
    for (const other of clear) queryParams[other] = null;
    this.pushed.add(param);
    void this.router.navigate([], {queryParams, queryParamsHandling: 'merge'});
  }

  close(param: string): void {
    if (this.pushed.has(param) && this.location.path().includes(`${param}=`)) {
      this.pushed.delete(param);
      this.location.back();
      return;
    }
    this.pushed.delete(param);
    void this.router.navigate([], {queryParams: {[param]: null}, queryParamsHandling: 'merge', replaceUrl: true});
  }
}
