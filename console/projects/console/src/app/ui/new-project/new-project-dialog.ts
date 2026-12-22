import {Component, ElementRef, Injector, ViewEncapsulation, afterNextRender, computed, inject, input, signal, viewChild} from '@angular/core';
import {Router} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Icon, Toasts, listOf, type ItemType, type Team} from 'baton-ui';
import {BatonApi, newIdempotencyKey, toApiError} from '../../core/api';
import {Directory} from '../../core/directory';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {creatableTeams, keyFromName, keyProblem, maintainersLine, timeZoneChoices} from './new-project-model';

let next = 0;

/**
 * New project (console.md, D186): a team's leads, for their team, and the organization's admins, for any team. It
 * names the work, its key, who sees it and the defaults its work starts from; it never asks for a repository,
 * because a repository is one kind of source and sources are added next, on the project's Sources page.
 */
@Component({
  selector: 'bt-new-project-dialog',
  imports: [Icon],
  templateUrl: './new-project-dialog.html',
  // Every rule is scoped by .new-project.
  styleUrl: './new-project-dialog.css',
  encapsulation: ViewEncapsulation.None,
})
export class NewProjectDialog {
  /** The team it is for (a team's page); null offers the reader's teams, or every team to an admin. */
  readonly team = input<Team | null>(null);

  private readonly api = inject(BatonApi);
  private readonly directory = inject(Directory);
  private readonly projects = inject(Projects);
  private readonly session = inject(ConsoleSession);
  private readonly router = inject(Router);
  private readonly toasts = inject(Toasts);
  private readonly injector = inject(Injector);
  private readonly dialog = viewChild.required<ElementRef<HTMLDialogElement>>('dialog');

  protected readonly id = `bt-new-project-${next++}`;
  protected readonly name = signal('');
  protected readonly key = signal('');
  /** The key follows the name until the person edits it. */
  private readonly keyEdited = signal(false);
  protected readonly keyLeft = signal(false);
  protected readonly keyRefusal = signal<string | null>(null);
  protected readonly chosenTeam = signal<string | null>(null);
  protected readonly visibility = signal<'organization' | 'team'>('organization');
  protected readonly timeZone = signal('UTC');
  protected readonly itemType = signal('task');
  protected readonly openToTake = signal(false);
  protected readonly types = signal<readonly ItemType[]>([]);
  protected readonly failure = signal<string | null>(null);
  protected readonly busy = signal(false);
  private attempt: {key: string; body: string} | null = null;

  private readonly readerId = computed(() => this.session.me()?.member.id ?? null);
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'your organization');
  private readonly organizationKey = computed(() => this.session.me()?.organization.slug ?? 'org');
  /** The teams offered when the dialog is not for one team. */
  protected readonly teams = computed(() => creatableTeams(this.directory.teams(), this.readerId(), this.session.isAdmin()));
  protected readonly target = computed<Team | null>(() => this.team() ?? this.teams().find((one) => one.id === this.chosenTeam()) ?? null);
  /** A lead of several teams, and an admin, pick the team first; the title then names no team. */
  protected readonly picksTeam = computed(() => !this.team() && this.teams().length > 1);
  protected readonly heading = computed(() => (this.picksTeam() || !this.target() ? 'New project' : `New project for the ${this.target()!.name} team`));
  protected readonly zones = computed(() => {
    const zone = this.session.me()?.organization.time_zone || 'UTC';
    return timeZoneChoices(zone, this.organization(), typeof Intl.supportedValuesOf === 'function' ? Intl.supportedValuesOf('timeZone') : ['UTC']);
  });
  protected readonly offeredTypes = computed(() => this.types().filter((type) => !type.hidden));
  protected readonly maintainers = computed(() => {
    const team = this.target();
    return team ? maintainersLine(team, this.readerId()) : 'The leads of its team are its maintainers, and its members are contributors.';
  });
  protected readonly keyError = computed(() => this.keyRefusal() ?? (this.keyLeft() ? keyProblem(this.key()) : null));
  protected readonly ready = computed(() => !!this.name().trim() && this.name().length <= 200 && !keyProblem(this.key()) && !!this.target());

  get isOpen(): boolean {
    return this.dialog().nativeElement.open;
  }

  /** Opens the dialog on a fresh form, with the organization's time zone and Task, and reads the kinds of work. */
  open(): void {
    this.name.set('');
    this.key.set(`${this.organizationKey()}/`);
    this.keyEdited.set(false);
    this.keyLeft.set(false);
    this.keyRefusal.set(null);
    this.visibility.set('organization');
    this.timeZone.set(this.zones()[0].value);
    this.itemType.set('task');
    this.openToTake.set(false);
    this.failure.set(null);
    this.busy.set(false);
    this.attempt = null;
    this.chosenTeam.set(this.team()?.id ?? null);
    this.dialog().nativeElement.showModal();
    void this.directory.load().then(() => {
      if (!this.chosenTeam()) this.chosenTeam.set(this.teams()[0]?.id ?? null);
    });
    void firstValueFrom(this.api.get('/v1/item-types', {}))
      .then((types) => this.types.set(types))
      .catch(() => this.types.set([]));
  }

  close(): void {
    this.dialog().nativeElement.close();
  }

  protected setName(value: string): void {
    this.name.set(value);
    if (!this.keyEdited()) {
      this.key.set(keyFromName(this.organizationKey(), value));
      this.keyRefusal.set(null);
    }
    this.failure.set(null);
  }

  protected setKey(value: string): void {
    this.key.set(value.trim());
    this.keyEdited.set(true);
    this.keyRefusal.set(null);
    this.failure.set(null);
  }

  protected onCancel(event: Event): void {
    if (this.busy()) event.preventDefault();
  }

  protected async submit(event: Event): Promise<void> {
    event.preventDefault();
    const team = this.target();
    if (!this.ready() || !team || this.busy()) {
      this.keyLeft.set(true);
      return;
    }
    const body = {
      key: this.key(),
      name: this.name().trim(),
      team: team.id,
      visibility: this.visibility(),
      time_zone: this.timeZone(),
      default_item_type: this.itemType(),
      open_to_take_default: this.openToTake(),
    };
    // The same request retried keeps its key, so baton creates the project once; a changed one is a new request.
    const json = JSON.stringify(body);
    const idempotencyKey = this.attempt?.body === json ? this.attempt.key : newIdempotencyKey();
    this.attempt = {key: idempotencyKey, body: json};
    this.busy.set(true);
    this.failure.set(null);
    try {
      const project = await firstValueFrom(this.api.post('/v1/projects', {body, idempotencyKey}));
      this.busy.set(false);
      this.close();
      await this.projects.load(true);
      this.toasts.show(`Created ${project.name}. Add its sources next, on its Sources page.`);
      const parts = project.key.split('/');
      // The console's project pages are named by an owner and a name; a deeper key opens the board of the project.
      await this.router.navigate(parts.length === 2 ? ['/p', ...parts] : ['/board'], parts.length === 2 ? {} : {queryParams: {project: project.key}});
    } catch (error) {
      this.busy.set(false);
      const failure = toApiError(error);
      if (failure.status === 409) {
        this.keyRefusal.set(`${body.key} is taken by another project. Pick another key.`);
        afterNextRender(() => this.dialog().nativeElement.querySelector<HTMLInputElement>(`#${this.id}-key`)?.focus(), {injector: this.injector});
      } else if (failure.status === 403) {
        const leads = (team.members ?? []).filter((one) => one.role === 'lead').map((one) => one.member.display_name);
        this.failure.set(`Only a team’s leads and ${this.organization()}’s admins create projects.${leads.length ? ` Ask ${listOf(leads)}, who ${leads.length === 1 ? 'leads' : 'lead'} the ${team.name} team.` : ''}`);
      } else if (failure.status === 422 && failure.problem?.errors?.some((one) => one.pointer === '/key')) {
        this.keyLeft.set(true);
        this.keyRefusal.set(keyProblem(''));
      } else {
        this.failure.set('baton did not answer, so no project was created. Try again.');
      }
    }
  }
}
