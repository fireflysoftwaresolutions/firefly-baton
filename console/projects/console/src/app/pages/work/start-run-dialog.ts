import {Component, ElementRef, inject, input, signal, viewChild} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Icon, Toasts, problemSlug, said, saidFor, type Project, type Said} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError, type ApiError} from '../../core/api';
import {ConsoleSession} from '../../core/session';

/**
 * Start a run… (docs/design/run-view.md, Start a run…; D1122, D1123): a run with its goal and no steps yet, in the
 * project Work shows, through the person's console sign-in session, which works in no project (D654). The run's
 * page opens with its banner, where she carries it into a session of the project for her agent.
 */
@Component({
  selector: 'bt-start-run-dialog',
  imports: [CopyDetails, Icon, RouterLink],
  template: `
    <dialog #dialog aria-labelledby="start-run-title" (cancel)="busy() && $event.preventDefault()">
      <form class="dlg" novalidate (submit)="submit($event)">
        <h1 id="start-run-title">Start a run in {{ project().name }}?</h1>
        @if (refusal(); as refusal) {
          <!-- Copy details stays outside the alert, which is read whole whenever it changes. -->
          <div class="error-line">
            <bt-icon name="circle-x" />
            <div class="said">
              <p role="alert">
                {{ refusal.text }}
                @if (running(); as running) {
                  <a [routerLink]="['/runs', running.id]" (click)="close()">Open {{ running.goal }}</a>
                }
              </p>
              <bt-copy-details [failure]="refusal.failure" />
            </div>
          </div>
        }
        <div class="field">
          <label for="start-run-goal">What is it for?</label>
          <input #goalField id="start-run-goal" type="text" autofocus maxlength="2000" [value]="goal()" (input)="goal.set($any($event.target).value)" [attr.aria-invalid]="empty() ? 'true' : null" [attr.aria-describedby]="empty() ? 'start-run-empty' : null" />
          @if (empty()) {
            <span class="error" id="start-run-empty"><bt-icon name="circle-x" /> Write what the run is for.</span>
          }
        </div>
        <ul class="consequences">
          <li>You own it, and it starts in your console session, with no steps yet.</li>
          <li>Carry it into a session of {{ project().name }} for your agent to add its steps and run them.</li>
        </ul>
        <div class="actions">
          <button type="button" class="btn" (click)="close()">Cancel</button>
          <button type="submit" class="btn primary" [attr.aria-disabled]="busy() ? 'true' : null">{{ busy() ? 'Starting the run…' : 'Start the run' }}</button>
        </div>
      </form>
    </dialog>
  `,
  styles: `
    .error-line {
      display: flex;
      gap: var(--space-2);
      align-items: flex-start;
      color: var(--danger-ink);
      background: var(--danger-bg);
      border-radius: var(--radius-sm);
      padding: var(--space-2) var(--space-3);
    }
    .error-line .said {
      display: flex;
      flex: 1;
      flex-wrap: wrap;
      align-items: center;
      gap: var(--space-2);
      min-width: 0;
    }
    .error-line [role='alert'] {
      flex-basis: 100%;
      margin: 0;
    }
    .error-line a {
      margin-left: var(--space-1);
      color: inherit;
    }
  `,
})
export class StartRunDialog {
  /** The project Work shows: the run starts in it. */
  readonly project = input.required<Project>();

  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly toasts = inject(Toasts);
  private readonly session = inject(ConsoleSession);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly goal = signal('');
  protected readonly empty = signal(false);
  protected readonly busy = signal(false);
  protected readonly refusal = signal<Said | null>(null);
  /** The run her console session runs already, when baton refused a second one. */
  protected readonly running = signal<{id: string; goal: string} | null>(null);

  open(): void {
    this.goal.set('');
    this.empty.set(false);
    this.refusal.set(null);
    this.running.set(null);
    this.dialog().nativeElement.showModal();
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  protected async submit(event: Event): Promise<void> {
    event.preventDefault();
    if (this.busy()) return;
    const goal = this.goal().trim();
    this.empty.set(!goal);
    if (!goal) return;
    const project = this.project();
    this.busy.set(true);
    this.refusal.set(null);
    this.running.set(null);
    try {
      const started = await firstValueFrom(this.api.post('/v1/runs', {body: {goal, project: project.id}, idempotencyKey: newIdempotencyKey()}));
      this.close();
      this.toasts.show(`Started ${goal} in ${project.name}.`);
      await this.router.navigate(['/runs', started.id]);
    } catch (error) {
      const failure = toApiError(error);
      const already = failure.problem && problemSlug(failure.problem) === 'transition-not-allowed' ? await this.consoleRun() : null;
      this.running.set(already);
      this.refusal.set(startRunRefusal(failure, project.name, already?.goal));
    } finally {
      this.busy.set(false);
    }
  }

  /** The live run of her console sign-in session, read from the session: its id and goal. */
  private async consoleRun(): Promise<{id: string; goal: string} | null> {
    const id = this.session.me()?.principal.session?.id;
    if (!id) return null;
    const read = await firstValueFrom(this.api.get('/v1/sessions/{sessionId}', {path: {sessionId: id}})).catch(() => null);
    return read?.run?.goal ? {id: read.run.id, goal: read.run.goal} : null;
  }
}

/**
 * A refused Start a run…, in its dialog; `running` names the run her console session runs already. It keeps the
 * failure, so Copy details shows beside the generic sentence for a problem the console has no words for.
 */
export function startRunRefusal(failure: ApiError, project: string, running?: string): Said {
  const fallback = saidFor(failure, 'baton did not answer, so nothing changed. Try again in a moment.');
  const problem = failure.problem;
  if (!problem) return fallback;
  switch (problemSlug(problem)) {
    case 'transition-not-allowed':
      return said(`Your console session already runs ${running ?? 'a run'}. Carry it into a session of ${project} first, then start this one.`, failure);
    case 'forbidden':
      return said(`You view ${project}, so you cannot start runs in it.`, failure);
    case 'archived-project':
      return said(`${project} is archived: it takes no new runs.`, failure);
    default:
      return fallback;
  }
}
