import {Component, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {Banner, PageHeader, Skeleton, type Trail} from 'baton-ui';
import {ApiError, BatonApi, toApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {ConsoleSession} from '../../core/session';
import {playbooksInOrder, refParts, typesInOrder} from './definitions-model';
import {editableText, type DefinitionKind} from './editor-model';

/** What the editor starts from: the version it publishes after, or for a new definition the one it copies. */
interface Base {
  readonly kind: DefinitionKind;
  /** The definition's name in words: "Research", "Vendor due diligence". */
  readonly title: string;
  /** Its registry name, the path's {name}: "research", "vendor-due-diligence". */
  readonly name: string;
  readonly namespace: 'baton' | 'org';
  /** The version it starts from; null for a new definition. */
  readonly version: number | null;
  /** The document of that version, which What changes compares with. */
  readonly document: Record<string, unknown>;
  /** The meta-schema the check validates against: "baton:meta/item-type@1". */
  readonly meta: string;
  /** A project playbook's project. */
  readonly project: string | null;
}

type Route = 'type' | 'playbook' | 'new-type' | 'new-playbook';

/**
 * The definition editor (console.md, Publish a new version; D106: no form builder in v1): the JSON document of a
 * type's template or a playbook, prefilled from the version it starts from, or for a new type or a project's new
 * playbook from the one the reader picks under Start from.
 */
@Component({
  selector: 'bt-definition-editor',
  imports: [Banner, PageHeader, RouterLink, Skeleton],
  templateUrl: './editor.html',
  styleUrl: '../../../../../baton-ui/src/styles/screens/definitions.css',
})
export class DefinitionEditor {
  /** Route data: what the editor publishes. */
  readonly kind = input<Route>('type');
  /** Route parameters: a type's key, a playbook's namespace and name; for a new type, its name, key and prefix. */
  readonly key = input<string | undefined>(undefined);
  readonly namespace = input<string | undefined>(undefined);
  readonly name = input<string | undefined>(undefined);
  readonly prefix = input<string | undefined>(undefined);
  /** A new playbook's project (prj_…). */
  readonly project = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  protected readonly session = inject(ConsoleSession);
  private readonly projects = inject(Projects);
  protected readonly base = signal<Base | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  /** The document as the reader types it. */
  protected readonly text = signal('');
  /** Start from, for a new definition: the types' keys or the playbooks' references, with their names. */
  protected readonly starts = signal<readonly {readonly value: string; readonly label: string}[]>([]);
  protected readonly startFrom = signal('');
  /** A new type's Start from: each type's current template reference, by its key. */
  private templates = new Map<string, string>();

  protected readonly organization = computed(() => this.session.me()?.organization.name ?? 'Your organization');
  protected readonly isNew = computed(() => this.kind() === 'new-type' || this.kind() === 'new-playbook');
  /** The version this publishes: the next one, or 1 for a new definition. */
  protected readonly next = computed(() => (this.base()?.version ?? 0) + 1);
  protected readonly projectKey = computed(() => {
    const id = this.base()?.project ?? this.project();
    const key = id ? this.projects.all().find((one) => one.id === id)?.key : null;
    return key ? (key.split('/').pop() ?? key) : 'the project';
  });
  protected readonly heading = computed(() => {
    const base = this.base();
    if (this.kind() === 'new-type') return `Add the type ${this.name() ?? ''}`;
    if (this.kind() === 'new-playbook') return `Publish a playbook for ${this.projectKey()}`;
    return base ? `Publish version ${this.next()} of ${base.title}` : this.kind() === 'type' ? 'Publish a new version' : 'Publish a playbook version';
  });
  protected readonly context = computed(() => {
    const base = this.base();
    if (this.failure()) return 'It could not open';
    if (!base) return 'Loading…';
    const from = base.version ? `starts from version ${base.version}` : `starts from ${this.starts().find((one) => one.value === this.startFrom())?.label ?? 'another definition'}`;
    return `Checked against ${base.meta}; ${from}`;
  });
  /** Where the editor goes back to: the definition's page, or the list it adds to. */
  protected readonly back = computed(() => {
    if (this.kind() === 'type') return ['/org/work-types', this.key() ?? ''];
    if (this.kind() === 'playbook') return ['/org/work-types/playbooks', this.namespace() ?? 'org', this.name() ?? ''];
    return this.kind() === 'new-type' ? ['/org/work-types'] : ['/org/work-types/playbooks'];
  });
  protected readonly trail = computed<Trail>(() => [
    {label: `${this.organization()} organization`, link: '/org/people'},
    {label: 'Work types', link: '/org/work-types'},
  ]);
  /** The gutter's line numbers, one a line of the document. */
  protected readonly numbers = computed(() => Array.from({length: this.text().split('\n').length}, (_, at) => at + 1).join('\n'));

  constructor() {
    effect(() => {
      const route = this.kind();
      const key = this.key();
      const namespace = this.namespace();
      const name = this.name();
      untracked(() => void this.load(route, key, namespace, name));
    });
  }

  protected edit(text: string): void {
    this.text.set(text);
  }

  /** Start from another type or playbook: the document starts again from its current version. */
  protected async pickStart(value: string): Promise<void> {
    this.startFrom.set(value);
    try {
      await this.startNew(value);
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  private async load(route: Route, key?: string, namespace?: string, name?: string): Promise<void> {
    this.base.set(null);
    this.failure.set(null);
    try {
      if (route === 'type') await this.loadType(key ?? '');
      else if (route === 'playbook') await this.loadPlaybook(namespace === 'org' ? 'org' : 'baton', name ?? '');
      else if (route === 'new-type') {
        const types = typesInOrder(await firstValueFrom(this.api.get('/v1/item-types', {})));
        this.templates = new Map(types.map((type) => [type.key, type.template]));
        this.starts.set(types.map((type) => ({value: type.key, label: type.name})));
        await this.pickStart(types.some((type) => type.key === 'task') ? 'task' : (types[0]?.key ?? ''));
      } else {
        const page = await firstValueFrom(this.api.get('/v1/playbooks', {query: {limit: 200}}));
        const playbooks = playbooksInOrder(page.items);
        this.starts.set(playbooks.map((one) => ({value: `${one.namespace}/${one.name}`, label: one.title})));
        await this.pickStart(playbooks[0] ? `${playbooks[0].namespace}/${playbooks[0].name}` : '');
      }
    } catch (error) {
      this.failure.set(toApiError(error));
    }
  }

  private async templateOf(ref: string): Promise<{readonly document: Record<string, unknown>; readonly meta: string}> {
    const parts = refParts(ref);
    if (!parts) throw new Error(`not a reference: ${ref}`);
    const version = await firstValueFrom(
      this.api.get('/v1/schemas/{kind}/{name}/versions/{version}', {path: {kind: 'item-type', name: parts.name, version: parts.version}, query: {namespace: parts.namespace}}),
    );
    const document = (version.document ?? {}) as Record<string, unknown>;
    return {document, meta: String(version.meta ?? document['meta'] ?? 'baton:meta/item-type@1')};
  }

  private async loadType(key: string): Promise<void> {
    const type = await firstValueFrom(this.api.get('/v1/item-types/{typeKey}', {path: {typeKey: key}}));
    const {document, meta} = await this.templateOf(type.template);
    this.text.set(editableText(document));
    this.base.set({kind: 'item-type', title: type.name, name: type.key, namespace: 'org', version: type.version, document, meta, project: null});
  }

  private async loadPlaybook(namespace: 'baton' | 'org', name: string): Promise<void> {
    const playbook = await firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace, name}}));
    const document = playbook.document as Record<string, unknown>;
    this.text.set(editableText(document));
    this.base.set({
      kind: 'playbook',
      title: playbook.summary.title,
      name: playbook.summary.name,
      namespace,
      version: playbook.summary.version,
      document,
      meta: String(document['meta'] ?? 'baton:meta/playbook@1'),
      project: playbook.summary.project ?? null,
    });
  }

  /** A new type takes the name, key and prefix from Add a type; a new playbook keeps the one it copies until edited. */
  private async startNew(value: string): Promise<void> {
    if (!value) return;
    if (this.kind() === 'new-type') {
      const {document, meta} = await this.templateOf(this.templates.get(value) ?? `baton:item-type/${value}@1`);
      const key = this.key() ?? '';
      const named = {...document, kind: 'item-type', name: key, title: this.name() ?? key, key, prefix: this.prefix() ?? ''};
      this.text.set(editableText(named));
      this.base.set({kind: 'item-type', title: this.name() ?? key, name: key, namespace: 'org', version: null, document: {}, meta, project: null});
      return;
    }
    const [namespace, name] = value.split('/');
    const playbook = await firstValueFrom(this.api.get('/v1/playbooks/{namespace}/{name}', {path: {namespace: namespace === 'org' ? 'org' : 'baton', name}}));
    const document = playbook.document as Record<string, unknown>;
    this.text.set(editableText(document));
    this.base.set({kind: 'playbook', title: String(document['title'] ?? name), name, namespace: 'org', version: null, document: {}, meta: String(document['meta'] ?? 'baton:meta/playbook@1'), project: this.project() ?? null});
  }
}

