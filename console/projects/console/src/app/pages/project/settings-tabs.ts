import {ChangeDetectionStrategy, Component, computed, input} from '@angular/core';
import {PageTabs, type PageTab} from 'baton-ui';
import {settingsLink} from '../../core/routes';

export type SettingsPage = 'general' | 'members' | 'sources' | 'claim-rules' | 'lessons';

/** Project settings' five pages (console.md, Project settings): General, Members, Sources, Claim rules, Agent lessons. */
@Component({
  selector: 'bt-settings-tabs',
  imports: [PageTabs],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<bt-page-tabs label="Project settings" [tabs]="tabs()" [current]="current()" />`,
})
export class SettingsTabs {
  readonly project = input.required<string>();
  readonly current = input.required<SettingsPage>();
  protected readonly tabs = computed<PageTab[]>(() => {
    const key = this.project();
    return [
      {key: 'general', label: 'General', link: settingsLink(key)},
      {key: 'members', label: 'Members', link: settingsLink(key, 'members')},
      {key: 'sources', label: 'Sources', link: settingsLink(key, 'sources')},
      {key: 'claim-rules', label: 'Claim rules', link: settingsLink(key, 'claim-rules')},
      {key: 'lessons', label: 'Agent lessons', link: settingsLink(key, 'lessons')},
    ];
  });
}
