import type {Routes} from '@angular/router';
import {withIcons} from '../../core/icons';

/**
 * Work types' pages under org/work-types: the lists, a type's or playbook's page and the editor. They load with the
 * first Work types page, not in the first bundle; each page still waits for the icon table.
 */
export const DEFINITIONS_ROUTES: Routes = withIcons([
  {path: '', title: 'Work types · baton', data: {tab: 'types'}, loadComponent: () => import('./definitions').then((m) => m.DefinitionsPage)},
  {path: 'playbooks', title: 'Work types · baton', data: {tab: 'playbooks'}, loadComponent: () => import('./definitions').then((m) => m.DefinitionsPage)},
  // The editor's routes before :key and the playbook's page, which would read new as a key or a namespace.
  {path: 'new', title: 'Add a type · baton', data: {kind: 'new-type'}, loadComponent: () => import('./editor').then((m) => m.DefinitionEditor)},
  {path: 'playbooks/new', title: 'Publish a playbook · baton', data: {kind: 'new-playbook'}, loadComponent: () => import('./editor').then((m) => m.DefinitionEditor)},
  {path: 'playbooks/:namespace/:name/publish', title: 'Publish a playbook version · baton', data: {kind: 'playbook'}, loadComponent: () => import('./editor').then((m) => m.DefinitionEditor)},
  {path: ':key/publish', title: 'Publish a template version · baton', data: {kind: 'type'}, loadComponent: () => import('./editor').then((m) => m.DefinitionEditor)},
  // Before :key, which would read registry as a work type.
  {path: 'registry', title: 'Work types · baton', data: {tab: 'registry'}, loadComponent: () => import('./definitions').then((m) => m.DefinitionsPage)},
  {path: 'playbooks/:namespace/:name', title: 'Playbook · baton', data: {kind: 'playbook'}, loadComponent: () => import('./definition').then((m) => m.DefinitionPage)},
  {path: ':key', title: 'Work type · baton', data: {kind: 'type'}, loadComponent: () => import('./definition').then((m) => m.DefinitionPage)},
]);
