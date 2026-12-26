import {Component, ElementRef, computed, inject, input, output, signal, viewChild} from '@angular/core';
import {firstValueFrom} from 'rxjs';
import {BusyButton, FailureLine, Icon, Toasts, saidFor, type Milestone, type Plan, type PlanWork, type Said} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {shortDate} from '../work/work-model';

/**
 * Plan settings (console.md): a popover with Open to take, the accountable for new work and the milestone. They
 * never change the plan's text or its approval.
 */
@Component({
  selector: 'bt-plan-settings',
  imports: [BusyButton, FailureLine, Icon],
  template: `
    <button class="btn" type="button" popovertarget="plan-settings" (click)="reset()"><bt-icon name="settings" />Plan settings</button>
    <div #pop id="plan-settings" class="pop" popover role="dialog" aria-labelledby="plan-settings-t">
      <header>
        <div class="t"><h3 id="plan-settings-t">Plan settings</h3><p class="meta">They never change the plan’s text or its approval</p></div>
        <button type="button" class="btn quiet icon pop-close" aria-label="Close" popovertarget="plan-settings" popovertargetaction="hide"><bt-icon name="x" /></button>
      </header>
      <label class="check"><input type="checkbox" [checked]="openToTake()" (change)="openToTake.set($any($event.target).checked)" />Open to take: anyone in the project takes its unassigned work at once</label>
      <label class="field">Accountable for new work
        <select [value]="accountable()" (change)="accountable.set($any($event.target).value)">
          @for (person of people(); track person.id) {
            <option [value]="person.id" [selected]="person.id === accountable()">{{ person.name }}</option>
          }
        </select>
      </label>
      <label class="field">Milestone
        <select [value]="milestone()" (change)="milestone.set($any($event.target).value)">
          @for (one of milestoneOptions(); track one.id) {
            <option [value]="one.id" [selected]="one.id === milestone()">{{ one.name }}</option>
          }
          <option value="" [selected]="!milestone()">None</option>
        </select>
      </label>
      @if (error(); as error) {
        <p class="field"><span class="error"><bt-icon name="circle-x" /><bt-failure-line quiet [said]="error" /></span></p>
      }
      <footer><button class="btn" type="button" [btBusy]="busy()" (click)="save()">{{ busy() ? 'Saving…' : 'Save settings' }}</button></footer>
    </div>
  `,
})
export class PlanSettings {
  readonly plan = input.required<Plan>();
  readonly work = input<PlanWork | null>(null);
  readonly milestones = input<readonly Milestone[]>([]);
  readonly saved = output<void>();

  private readonly api = inject(BatonApi);
  private readonly toasts = inject(Toasts);
  private readonly pop = viewChild.required<ElementRef<HTMLElement>>('pop');
  protected readonly openToTake = signal(false);
  protected readonly accountable = signal('');
  protected readonly milestone = signal('');
  protected readonly busy = signal(false);
  protected readonly error = signal<Said | null>(null);

  /** The owner first, then the people on the plan, in name order. */
  protected readonly people = computed(() => {
    const owner = this.plan().owner;
    const others = (this.work()?.totals.load ?? []).map((one) => one.person).filter((person) => person.id !== owner?.id);
    const all = [...(owner ? [owner] : []), ...others.sort((a, b) => a.display_name.localeCompare(b.display_name))];
    return all.map((person) => ({id: person.id, name: person.id === owner?.id ? `${person.display_name}, the owner` : person.display_name}));
  });
  protected readonly milestoneOptions = computed(() =>
    this.milestones()
      .filter((one) => one.state === 'open')
      .map((one) => ({id: one.id, name: one.due_date ? `${one.name}, due ${shortDate(one.due_date)}` : one.name})),
  );

  protected reset(): void {
    const settings = this.plan().settings;
    this.openToTake.set(!!settings?.open_to_take);
    this.accountable.set(settings?.default_accountable?.id ?? this.plan().owner?.id ?? '');
    this.milestone.set(settings?.milestone?.id ?? '');
    this.error.set(null);
  }

  protected async save(): Promise<void> {
    const settings = this.plan().settings;
    if (!settings) return;
    this.busy.set(true);
    this.error.set(null);
    const owner = this.plan().owner?.id;
    try {
      await firstValueFrom(
        this.api.patch('/v1/plans/{planId}/settings', {
          path: {planId: this.plan().id},
          body: {open_to_take: this.openToTake(), default_accountable: this.accountable() && this.accountable() !== owner ? this.accountable() : null, milestone: this.milestone() || null},
          ifMatch: settings.version,
          idempotencyKey: newIdempotencyKey(),
        }),
      );
      const pop = this.pop().nativeElement;
      if (pop.matches(':popover-open')) pop.hidePopover();
      this.toasts.show('Saved. The plan’s text and approval are unchanged.');
      this.saved.emit();
    } catch (error) {
      const failure = toApiError(error);
      this.error.set(saidFor(failure, 'baton did not answer, so nothing changed. Try again in a moment.'));
    } finally {
      this.busy.set(false);
    }
  }
}
