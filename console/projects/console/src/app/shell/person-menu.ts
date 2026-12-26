import {Component, ElementRef, computed, inject, output, signal, viewChild} from '@angular/core';
import {Icon} from 'baton-ui/core';
import {Preferences, type ThemeChoice} from '../core/preferences';
import {ConsoleSession} from '../core/session';

const ROLES = {admin: 'Organization admin', auditor: 'Auditor', member: 'Member'} as const;

/** The person menu: who is signed in and their role, the theme, character shortcuts on or off, and Sign out. */
@Component({
  selector: 'bt-person-menu',
  imports: [Icon],
  template: `
    <button
      #trigger
      type="button"
      class="iconbtn person"
      [attr.commandfor]="panelId"
      command="toggle-popover"
      [attr.aria-expanded]="open()"
    >
      <span class="avatar" aria-hidden="true">{{ initials() }}</span>
      <span class="vh">{{ name() }}, person menu</span>
    </button>
    <dialog #panel class="panel-pop" popover="auto" [id]="panelId" [attr.aria-label]="'Person menu for ' + name()" (toggle)="onToggle($event)">
      <div class="who">
        <p class="name"><bdi>{{ name() }}</bdi></p>
        <p class="role">{{ role() }} · {{ organization() }}</p>
      </div>
      <fieldset class="theme">
        <legend>Theme</legend>
        <div class="seg">
          @for (choice of themes; track choice.value) {
            <label>
              <input type="radio" [name]="panelId + '-theme'" [value]="choice.value" [checked]="preferences.theme() === choice.value" (change)="preferences.theme.set(choice.value)" />
              <span>{{ choice.label }}</span>
            </label>
          }
        </div>
      </fieldset>
      <label class="check shortcuts">
        <input type="checkbox" [checked]="preferences.shortcuts()" (change)="preferences.shortcuts.set(!preferences.shortcuts())" />
        <span>Keyboard shortcuts</span>
      </label>
      <div class="menu-actions">
        <button type="button" class="btn quiet" (click)="showShortcuts()">Show keyboard shortcuts</button>
        <button type="button" class="btn" (click)="signOut()"><bt-icon name="log-out" /> Sign out</button>
      </div>
    </dialog>
  `,
  styleUrls: ['./popover.css', './person-menu.css'],
})
export class PersonMenu {
  private static next = 0;
  protected readonly preferences = inject(Preferences);
  private readonly session = inject(ConsoleSession);
  readonly shortcutsRequested = output<void>();
  protected readonly panelId = `bt-person-${PersonMenu.next++}`;
  protected readonly open = signal(false);
  protected readonly themes: {value: ThemeChoice; label: string}[] = [
    {value: 'light', label: 'Light'},
    {value: 'dark', label: 'Dark'},
    {value: 'system', label: 'System'},
  ];
  protected readonly name = computed(() => this.session.me()?.member.display_name ?? '');
  protected readonly initials = computed(() =>
    this.name()
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((part) => part[0]?.toUpperCase())
      .join(''),
  );
  protected readonly role = computed(() => ROLES[this.session.me()?.member.org_role ?? 'member']);
  protected readonly organization = computed(() => this.session.me()?.organization.name ?? '');
  private readonly panel = viewChild.required<ElementRef<HTMLElement>>('panel');
  private readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');

  protected onToggle(event: Event): void {
    this.open.set((event as ToggleEvent).newState === 'open');
  }

  protected showShortcuts(): void {
    this.panel().nativeElement.hidePopover();
    this.trigger().nativeElement.focus();
    this.shortcutsRequested.emit();
  }

  protected async signOut(): Promise<void> {
    this.panel().nativeElement.hidePopover();
    await this.session.signOut();
  }
}
