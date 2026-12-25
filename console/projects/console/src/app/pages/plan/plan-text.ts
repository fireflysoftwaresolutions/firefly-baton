import {ViewportScroller} from '@angular/common';
import {Component, DestroyRef, afterRenderEffect, computed, effect, inject, input, signal, untracked} from '@angular/core';
import {Router, RouterLink} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {CopyDetails, Banner, Markdown, Rows, Skeleton, Time, count, type JournalEntry, type Plan, type PlanAnchor, type PlanRevision} from 'baton-ui';
import {BatonApi, toApiError, type ApiError} from '../../core/api';
import {Projects} from '../../core/projects';
import {historyLink} from '../../core/routes';
import {approvalLine, planOutline, shortSha} from '../plans/plans-model';

interface Detail {
  /** The version shown. */
  readonly plan: Plan;
  readonly revisions: readonly PlanRevision[];
  readonly anchors: readonly PlanAnchor[];
  readonly drift: JournalEntry | null;
}

/**
 * The plan tab (console.md, Plans): the approval as a banner, then the text people wrote at the reading measure,
 * with its outline and its requirement anchors that open the trace, and every revision, each readable as it was.
 * Assigning work and changing settings never change the text or its approval.
 */
@Component({
  selector: 'bt-plan-text',
  imports: [CopyDetails, Banner, Markdown, RouterLink, Rows, Skeleton, Time],
  styleUrl: '../../../../../baton-ui/src/styles/screens/plans.css',
  template: `
    @if (failure(); as failure) {
      <bt-banner tone="danger" live="alert" [heading]="failure.status === 404 ? 'This version is not one you can see' : 'baton could not load the plan’s text'">
        Nothing changed. Try again in a moment.
        <button actions type="button" class="btn" (click)="reload()">Retry</button>
        <bt-copy-details actions [failure]="failure" />
      </bt-banner>
    } @else if (detail(); as detail) {
      @if (detail.drift) {
        <bt-banner tone="warning" icon="triangle-alert" [heading]="'The body devkit sent does not match version ' + current().version + '’s hash.'">
          It changed without a revision. Ask the author to record a revision, so the approved text and the file agree.
        </bt-banner>
      }
      @if (isPast()) {
        <bt-banner tone="info" icon="history" [heading]="'You are reading version ' + detail.plan.version + ', read only.'">
          The current version is {{ current().version }}.
          <a actions class="btn" [routerLink]="[]" [queryParams]="{version: null}" queryParamsHandling="merge">Read version {{ current().version }}</a>
        </bt-banner>
      }
      <bt-banner [tone]="current().state === 'approved' ? 'success' : 'info'" [icon]="current().state === 'approved' ? 'badge-check' : 'file-pen-line'" live="none">
        <p class="approval">{{ approval() }}</p>
        @if (current().state === 'approved') {
          <p>Assigning work and changing settings never changes the text or its approval.</p>
        }
        @if (current().superseded_by; as next) {
          <a actions class="btn" [routerLink]="['/plans', next]">Read {{ next }}</a>
        }
      </bt-banner>

      <div class="reader">
        @if (outline().length || anchors().length) {
          <nav class="outline" aria-label="Outline">
            <details [open]="outlineOpen()">
              <summary><span class="strong">Outline</span><span class="muted">, {{ sections(outline().length) }}</span></summary>
              <ul>
                @for (entry of outline(); track entry.id) {
                  <li [class.deep]="entry.level > 2"><a [routerLink]="[]" [fragment]="entry.id" queryParamsHandling="preserve">{{ entry.text }}</a></li>
                }
              </ul>
              @if (anchors().length) {
                <p class="label">Requirements</p>
                <ul>
                  @for (anchor of anchors(); track anchor.anchor) {
                    <li><a [routerLink]="[]" [fragment]="anchor.anchor" queryParamsHandling="preserve"><code>{{ anchor.anchor }}</code></a></li>
                  }
                </ul>
              }
            </details>
          </nav>
        }
        <article class="reading plan-body" aria-label="The plan’s text">
          <div (click)="onBodyClick($event)" role="presentation">
            @if (detail.plan.body; as body) {
              <bt-markdown [source]="body.text" [topLevel]="2" [traceHref]="traceHref()" />
            } @else {
              <p class="muted">This version has no text.</p>
            }
          </div>
        </article>
      </div>

      <section class="card list revisions" aria-labelledby="pt-revisions">
        <header><div class="t"><h2 class="title" id="pt-revisions">Revisions</h2><p class="meta">{{ revisionsMeta() }}</p></div></header>
        <div class="row-list lined" btRows>
          @for (revision of detail.revisions; track revision.version) {
            <div class="row-item" [class.is-selected]="revision.version === detail.plan.version">
              <span class="cell"><span class="trunc"><b>v{{ revision.version }}</b> · <bdi>{{ author(revision) }}</bdi>@if (revision.reason.text) {<span>: </span><span dir="auto">“{{ revision.reason.text }}”</span>}</span></span>
              <span class="cell quiet" data-label="Hash"><span class="trunc">sha <code>{{ sha(revision.sha256) }}</code>{{ revision.approval_reset_from ? ', the approval of version ' + revision.approval_reset_from + ' no longer holds' : '' }}{{ revision.body_changed ? '' : ', same text' }}</span></span>
              <span class="cell end" data-label="When">
                @if (revision.version !== detail.plan.version) {
                  <a class="row-link" [routerLink]="[]" [queryParams]="{version: revision.version === current().version ? null : revision.version}" queryParamsHandling="merge">Show version {{ revision.version }}</a>
                } @else {
                  <bt-time [at]="revision.created_at" />
                }
              </span>
            </div>
          } @empty {
            <div class="row-item"><span class="cell quiet"><span class="trunc">No revisions recorded</span></span></div>
          }
        </div>
      </section>
    } @else {
      <div class="reader" btSkeleton>
        <article class="reading plan-body"><p>Loading the plan’s text, its outline and its revisions.</p><p>Loading.</p></article>
      </div>
    }
  `,
})
export class PlanText {
  /** The plan as it is now. */
  readonly current = input.required<Plan>();
  /** The version to read, from the address; none reads the current one. */
  readonly version = input<string | undefined>(undefined);

  private readonly api = inject(BatonApi);
  private readonly router = inject(Router);
  private readonly projects = inject(Projects);
  private readonly scroller = inject(ViewportScroller);
  protected readonly detail = signal<Detail | null>(null);
  protected readonly failure = signal<ApiError | null>(null);
  private generation = 0;
  /** The body last rendered, as the plan and its version, so a link's anchor is reached once for each body. */
  private renderedBody: string | null = null;

  protected readonly isPast = computed(() => {
    const detail = this.detail();
    return !!detail && detail.plan.version !== this.current().version;
  });
  protected readonly approval = computed(() => approvalLine(this.current(), this.detail()?.revisions ?? []));
  protected readonly outline = computed(() => {
    const body = this.detail()?.plan.body;
    return body ? planOutline(body.text) : [];
  });
  /** Requirement anchors that exist in the version shown. */
  protected readonly anchors = computed(() => {
    const detail = this.detail();
    if (!detail || detail.plan.kind === 'doc') return [];
    const version = detail.plan.version;
    return detail.anchors.filter((anchor) => anchor.first_version <= version && (anchor.last_version == null || anchor.last_version >= version));
  });
  protected readonly traceHref = computed(() => {
    const plan = this.current();
    if (plan.kind === 'doc') return null;
    // A requirement traces in its project's History, or across projects when the reader cannot see that project.
    const key = plan.project ? (this.projects.byId(plan.project)?.key ?? null) : null;
    const history = historyLink(key).join('/').replace(/^\/+/, '/');
    return (anchor: string) => `${history}?from=${encodeURIComponent(`plan:${plan.id}#${anchor}`)}`;
  });
  protected readonly revisionsMeta = computed(() => {
    const revisions = this.detail()?.revisions.length ?? 0;
    return revisions ? `${count(revisions, 'version')}, newest first` : 'None recorded';
  });
  /** The outline starts open beside the text from 760 px up, and closed above it on a phone, so the text comes first. */
  private readonly wideQuery = matchMedia('(min-width: 760px)');
  protected readonly outlineOpen = signal(this.wideQuery.matches);
  protected readonly sections = (amount: number) => count(amount, 'section');
  protected readonly sha = shortSha;

  constructor() {
    effect(() => {
      const current = this.current();
      const version = this.version();
      untracked(() => void this.load(current, version ? Number(version) : null));
    });
    // The router scrolls to a link's anchor a frame after the navigation ends, before the text has loaded, so a link
    // from another screen or a fresh load found nothing to scroll to: the text scrolls to the address's anchor, a
    // heading's or a requirement's, once its body has rendered. The same body rendered again leaves the reader where
    // they are.
    afterRenderEffect(() => {
      const plan = this.detail()?.plan;
      const body = plan ? `${plan.id}@${plan.version}` : null;
      if (!body || body === this.renderedBody) return;
      this.renderedBody = body;
      const anchor = this.router.parseUrl(this.router.url).fragment;
      if (anchor) this.scroller.scrollToAnchor(anchor);
    });
    const onWidth = (event: MediaQueryListEvent) => this.outlineOpen.set(event.matches);
    this.wideQuery.addEventListener('change', onWidth);
    inject(DestroyRef).onDestroy(() => this.wideQuery.removeEventListener('change', onWidth));
  }

  protected reload(): void {
    void this.load(this.current(), this.version() ? Number(this.version()) : null);
  }

  private async load(current: Plan, version: number | null): Promise<void> {
    const generation = ++this.generation;
    this.failure.set(null);
    try {
      const path = {planId: current.id};
      const [plan, revisions, anchors, drift] = await Promise.all([
        version && version !== current.version ? firstValueFrom(this.api.get('/v1/plans/{planId}', {path, query: {version}})) : Promise.resolve(current),
        firstValueFrom(this.api.get('/v1/plans/{planId}/revisions', {path, query: {limit: 200}})).then((page) => page.items).catch(() => [] as PlanRevision[]),
        firstValueFrom(this.api.get('/v1/plans/{planId}/anchors', {path})).catch(() => [] as PlanAnchor[]),
        this.driftOf(current),
      ]);
      if (generation !== this.generation) return;
      this.detail.set({plan, revisions: [...revisions].sort((a, b) => b.version - a.version), anchors, drift});
    } catch (error) {
      if (generation !== this.generation) return;
      this.failure.set(toApiError(error));
    }
  }

  /** A body that changed outside a revision (R26.6): the journal's latest drift entry for this plan, if any. */
  private async driftOf(plan: Plan): Promise<JournalEntry | null> {
    try {
      const page = await firstValueFrom(this.api.get('/v1/journal/entries', {query: {project: plan.project ?? undefined, type: 'plan.body_drift_detected', limit: 50}}));
      return page.items.filter((entry) => entry.subject.id === plan.id || entry.subject.id === plan.uuid).find((entry) => entry.recorded_at >= plan.updated_at) ?? null;
    } catch {
      return null;
    }
  }

  protected author(revision: PlanRevision): string {
    return revision.attribution.member?.display_name ?? revision.reason.author?.display_name ?? 'Someone outside baton';
  }

  /** Requirement links in the body open the trace inside the console, without a page load. */
  protected onBodyClick(event: MouseEvent): void {
    const link = (event.target as Element).closest('a.trace');
    if (!link || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const href = link.getAttribute('href');
    if (!href?.startsWith('/')) return;
    event.preventDefault();
    void this.router.navigateByUrl(href);
  }
}
