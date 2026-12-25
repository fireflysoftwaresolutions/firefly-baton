/*
 * baton-ui: the tokens, states and components the console and the MCP App share, so both show the same claim,
 * session and handoff states with the same words, icons and borders (ADR 0018).
 */
export * from './core';
// The icon table itself, for a client that registers it at once (the live board); the console loads it with its pages.
export {ICONS} from './brand/icons';
// What only pages use, so it stays out of the console's first bundle (see core.ts).
export * from './brand/states';
export {PageHeader} from './lib/page-header/page-header';
export {Palette, type PaletteEntry} from './lib/palette/palette';
export {StateChip} from './lib/state-chip/state-chip';
export {chipFor, trustChip, type ChipState} from './lib/state-chip/state-map';
export {AttributionLine} from './lib/attribution/attribution';
export {actingWords, agentKey, agentListName, agentName, agentOnDevice, chatAgentName, deviceIcon, isChatHost, isDirectSession, personKey, serviceAccountFor, sessionTitle} from './lib/attribution/agents';
export {AuthoredTextBlock} from './lib/authored-text/authored-text';
export {WorkBoard} from './lib/board/board';
export {
  columnLoad,
  defaultRefusal,
  moveMenu,
  moveMessage,
  stepFrom,
  type WorkCard,
  type WorkColumn,
  type WorkLane,
  type WorkMove,
  type CardPlace,
  type CardChip,
  type CardResponsible,
  type LaneMark,
  type MoveRule,
} from './lib/board/board-model';
export {AssigneePicker, type PickOption} from './lib/assignee-picker/assignee-picker';
export {Card, type CardTone} from './lib/card/card';
export {Meter} from './lib/meter/meter';
export {Raci, type RaciRole} from './lib/raci/raci';
export {ClaimPill} from './lib/claim-pill/claim-pill';
export {documentName, modeIcon, modeWord, pillMode, resourceWords, type PillMode, type ResourceWords} from './lib/claim-pill/claim-words';
export {ClaimBar} from './lib/claim-bar/claim-bar';
export {claimInSentence, claimIsKey, claimPattern, claimsInSentence, claimStyle, type ClaimStyle} from './lib/claim-bar/claim-model';
export {Command} from './lib/command/command';
export {CopyValue} from './lib/copy-value/copy-value';
export {ReasonDialog, type ReasonDialogResult} from './lib/dialog/reason-dialog';
export {BusyDialog} from './lib/dialog/busy-dialog';
export {SaveBar} from './lib/save-bar/save-bar';
export {BusyButton} from './lib/busy-button/busy-button';
export {PageTabs, type PageTab} from './lib/page-tabs/page-tabs';
export {GiveDialog, type GivePerson, type GiveSubject, type GiveTeam, type Given} from './lib/give-dialog/give-dialog';
export {RunView, type CarryBanner, type RunControlsState, type RunPlaybook, type StepAct} from './lib/run-view/run-view';
export {RunViewSkeleton} from './lib/run-view/run-view-skeleton';
export {moveLabel, outcomeWord, resultTitle, statusCounts, stepControls, waitsFor, whoWords, type StepAsk, type StepMove} from './lib/run-view/run-view-model';
export {StepApproval, markSentences, stepOfRun, type EvidenceOption} from './lib/step-approval/step-approval';
export {Empty} from './lib/empty/empty';
export {PartTree, type PartNode} from './lib/part-tree/part-tree';
export {globMatch} from './lib/glob/glob';
export {InboxItemRow, inboxKind, initiativeWord} from './lib/inbox-item/inbox-item';
export {Markdown} from './lib/markdown/markdown';
export {Rows} from './lib/rows/rows';
export {Skeleton} from './lib/skeleton/skeleton';
export {parseMarkdown, type MdBlock, type MdInline} from './lib/markdown/markdown-ast';
export {isKnownProblem, problemDetails, problemSentence, problemSlug, type ProblemContext} from './lib/problem/problems';
export {CopyDetails, type FailureDetails} from './lib/problem/copy-details';
export {asSaid, said, saidFor, type Said} from './lib/problem/said';
export {FailureLine} from './lib/problem/failure-line';
export {SessionPick} from './lib/session-pick/session-pick';
export {canReceive, chatName, defaultDestinations, isCodingSession, isGitPath, sessionBound, sessionName, type ClaimDestination} from './lib/session-pick/claim-destinations';
export {
  acceptOutcome,
  acceptToast,
  claimTargets,
  declineLines,
  otherNoun,
  waitersBehind,
  type AcceptFacts,
  type ChatEnds,
  type ClaimTarget,
} from './lib/session-pick/claim-targets';
export {Sheet, SHEET_BESIDE_QUERY} from './lib/sheet/sheet';
export {Time} from './lib/time/time';
export {RELATION_WORDS, buildOutline, refId, traceTypeWord, type OutlineEntry, type TraceDirection} from './lib/trace-outline/outline';
