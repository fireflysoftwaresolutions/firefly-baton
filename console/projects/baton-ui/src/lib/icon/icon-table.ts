import {InjectionToken, signal, type Signal} from '@angular/core';
import type {IconName, IconShape} from '../../brand/icons';

/** The brand's icons by name, as brand/icons.ts writes them. */
export type IconTable = Readonly<Record<IconName, readonly IconShape[]>>;

const registered = signal<IconTable | null>(null);

/**
 * Registers the brand's icon table for bt-icon. The live board and the unit tests register it before anything draws;
 * the console loads it beside each page it opens, so its first bundle carries no icon data.
 */
export function registerIcons(icons: IconTable): void {
  registered.set(icons);
}

/** Where bt-icon reads the table: the one registerIcons fills, or null before it. */
export const ICON_TABLE = new InjectionToken<Signal<IconTable | null>>('ICON_TABLE', {providedIn: 'root', factory: () => registered.asReadonly()});
