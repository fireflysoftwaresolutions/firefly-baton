import {Component, computed, inject, input, model} from '@angular/core';
import type {Claim, Session} from '../api';
import {claimPattern} from '../claim-bar/claim-model';
import {count, listOf, possessive} from '../text/words';
import {Clock, READER_TIME_ZONE} from '../time/clock';
import {absoluteTime, shortSpan} from '../time/format';
import {chatName, isCodingSession, isGitPath, sessionName} from './claim-destinations';
import {claimsSource, otherNoun, worksIn, type ClaimTarget} from './claim-targets';

let next = 0;

/**
 * "Give the claims to": the reader's live sessions in the handoff's project as a radio group, coding sessions first,
 * then chats and Cowork sessions, each named once by its surface with when it was active (D385); a split for a mixed
 * handoff when only a chat is live; or "Your next session" when nothing live would take the claims (D63, D65, D71,
 * D93, D96). The chosen target is a model.
 */
@Component({
  selector: 'bt-session-pick',
  template: `
    <fieldset class="pick">
      <legend>Give the claims to</legend>
      @for (choice of choices(); track key(choice)) {
        <label class="opt">
          <input type="radio" [name]="name" [value]="key(choice)" [checked]="key(choice) === key(chosen())" (change)="chosen.set(choice)" />
          <span class="what">
            <span class="title">{{ title(choice) }}</span>
            <span class="explain">{{ explain(choice) }}</span>
          </span>
        </label>
      }
    </fieldset>
  `,
  styles: `
    .pick {
      border: 0;
      padding: 0;
      margin: 0;
      display: grid;
      gap: var(--space-2);
    }
    legend {
      font: var(--type-label);
      padding: 0;
      margin-bottom: var(--space-2);
    }
    .opt {
      display: grid;
      grid-template-columns: auto minmax(0, 1fr);
      gap: var(--space-2) var(--space-3);
      align-items: start;
      padding: var(--space-2) var(--space-3);
      border: 1px solid var(--line);
      border-radius: var(--radius-sm);
      cursor: pointer;
    }
    .opt:has(input:checked) {
      border-color: var(--field-border);
      background: var(--selected);
    }
    .opt input {
      margin-top: 3px;
    }
    .what {
      display: grid;
      gap: var(--space-1);
      min-width: 0;
    }
    .title {
      font: var(--type-label);
    }
    .explain {
      font: var(--type-body);
      color: var(--muted);
    }
    @media (max-width: 759.98px) {
      .opt {
        min-height: var(--layout-target-touch);
      }
    }
  `,
})
export class SessionPick {
  readonly choices = input.required<readonly ClaimTarget[]>();
  readonly chosen = model<ClaimTarget | null>(null);
  /** "Payments": the handoff's project. */
  readonly project = input.required<string>();
  /** The carried claims: git paths only a coding session works on; the rest a chat or Cowork session can. */
  readonly claims = input.required<readonly Claim[]>();
  /** "18:42": until when parked claims wait, the policy's maximum hold from now. */
  readonly parkedUntil = input.required<string>();
  readonly maxHoldHours = input.required<number>();

  protected readonly name = `bt-session-pick-${next++}`;
  private readonly clock = inject(Clock);
  private readonly zone = inject(READER_TIME_ZONE);
  private readonly now = computed(() => this.clock.now());

  private readonly code = computed(() => this.claims().filter((claim) => claim.resource.kind !== 'item' && isGitPath(claim)));
  private readonly other = computed(() => this.claims().filter((claim) => claim.resource.kind !== 'item' && !isGitPath(claim)));

  protected key(choice: ClaimTarget | null): string {
    return !choice ? '' : choice.kind === 'session' ? choice.session.id : choice.kind;
  }

  private when(session: Session): string {
    const seen = Math.max(0, Math.round((this.now().getTime() - new Date(session.last_seen_at).getTime()) / 1000));
    return session.state === 'active' && seen < 60 ? 'active now' : session.state === 'idle' ? `idle, active ${shortSpan(seen)} ago` : `active ${shortSpan(seen)} ago`;
  }

  protected title(choice: ClaimTarget): string {
    if (choice.kind === 'next') return this.code().length ? `Your next Claude Code or Codex session in ${this.project()}` : `Your next session in ${this.project()}`;
    if (choice.kind === 'split') {
      const noun = otherNoun(this.other());
      const where = chatName(choice.chat) === 'Cowork session' ? 'this Cowork session' : 'this chat';
      return `Split them: code waits for your next Claude Code or Codex session, ${noun} ${noun.endsWith('s') && noun !== 'the rest' ? 'go' : 'goes'} to ${where}`;
    }
    // "Claude in claude.ai, active now", "Claude Code on lea-mbp, active now": the surface once (D385).
    return `${sessionName(choice.session)}, ${this.when(choice.session)}`;
  }

  protected explain(choice: ClaimTarget): string {
    const project = this.project();
    if (choice.kind === 'next') return `baton parks them for you until ${this.parkedUntil()} (${possessive(project)} maximum hold of ${count(this.maxHoldHours(), 'hour')}).`;
    if (choice.kind === 'split') {
      const code = this.code();
      const other = this.other();
      return `${listOf(code.map(claimPattern))} ${code.length === 1 ? 'parks' : 'park'} for your next Claude Code or Codex session in ${project}, until ${this.parkedUntil()}. ${listOf(other.map(claimPattern))} ${other.length === 1 ? 'goes' : 'go'} to your ${chatName(choice.chat)} now.`;
    }
    const session = choice.session;
    if (!isCodingSession(session)) {
      const code = this.code();
      if (!code.length) {
        const source = claimsSource(this.other());
        const working = this.choices().find((one) => one.kind === 'session' && worksIn(one.session, source));
        if (working?.kind === 'session' && working.session.id === session.id) return `Your latest session working in ${source!.name}, and it can work on documents and questions.`;
        const latest = this.choices().find((one) => one.kind === 'session' && !isCodingSession(one.session));
        const first = latest?.kind === 'session' && latest.session.id === session.id && !this.choices().some((one) => one.kind === 'session' && isCodingSession(one.session));
        return first ? `Your latest session in ${project}, and it can work on documents and questions.` : 'It can work on documents and questions.';
      }
      if (!this.other().length) return 'A chat does not work in your checkout. Its claims end 10 minutes after its last call to baton.';
      const list = listOf(code.map(claimPattern));
      return `All of them. A chat does not work in your checkout: ${code.length === 1 ? `its claim on ${list} ends` : `its claims on ${list} end`} 10 minutes after its last call to baton.`;
    }
    const branch = session.branch ? `, on ${session.branch}` : '';
    const latest = this.choices().find((one) => one.kind === 'session' && isCodingSession(one.session));
    const first = latest?.kind === 'session' && latest.session.id === session.id;
    return first ? `Your latest Claude Code or Codex session in ${project}${branch}.` : `Started ${absoluteTime(new Date(session.started_at), this.now(), this.zone)}${branch}.`;
  }
}
