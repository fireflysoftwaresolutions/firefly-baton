/*
 * baton-ui: the tokens, states and components the console and the MCP App share, so both show the same claim,
 * session and handoff states with the same words, icons and borders (ADR 0018).
 */
export * from './core';
export {AttributionLine} from './lib/attribution/attribution';
export {agentName, agentOnDevice, deviceIcon} from './lib/attribution/agents';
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
export {claimPattern, claimStyle, type ClaimStyle} from './lib/claim-bar/claim-model';
export {Command} from './lib/command/command';
export {ReasonDialog, type ReasonDialogResult} from './lib/dialog/reason-dialog';
export {Empty} from './lib/empty/empty';
export {FileTree, type FileTreeNode} from './lib/file-tree/file-tree';
export {PartTree, type PartNode} from './lib/part-tree/part-tree';
export {globMatch} from './lib/glob/glob';
export {InboxItemRow, inboxKind} from './lib/inbox-item/inbox-item';
export {Markdown} from './lib/markdown/markdown';
export {Rows} from './lib/rows/rows';
export {Skeleton} from './lib/skeleton/skeleton';
export {parseMarkdown, type MdBlock, type MdInline} from './lib/markdown/markdown-ast';
export {isKnownProblem, problemDetails, problemSentence, problemSlug, type ProblemContext} from './lib/problem/problems';
export {SessionLine, doneLine} from './lib/session-line/session-line';
export {Sheet, SHEET_BESIDE_QUERY} from './lib/sheet/sheet';
export {Time} from './lib/time/time';
export {TraceOutline} from './lib/trace-outline/trace-outline';
export {RELATION_WORDS, buildOutline, refId, traceTypeWord, type OutlineEntry, type TraceDirection} from './lib/trace-outline/outline';
