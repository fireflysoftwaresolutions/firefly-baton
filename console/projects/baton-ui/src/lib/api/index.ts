// The REST API's types, generated from contracts/openapi.yaml: `paths` and `operations` for the typed client,
// and a plain name for every schema (models.ts). Nothing here is written by hand.
export type {components, operations, paths} from './schema';
// models.ts holds only type declarations; a plain re-export, which every TypeScript parser reads (Semgrep's too).
export * from './models';
export {EVENT_TYPES, EVENT_TYPE_PREFIX, type EventType} from './events';
