/*
 * baton-ui: the tokens, states and components the console and the MCP App share, so both show the same claim,
 * session and handoff states with the same words, icons and borders (ADR 0018).
 */
export * from './core';
export {AttributionLine} from './lib/attribution/attribution';
export {agentName, agentOnDevice, deviceIcon} from './lib/attribution/agents';
export {AuthoredTextBlock} from './lib/authored-text/authored-text';
export {ClaimBar} from './lib/claim-bar/claim-bar';
export {claimPattern, claimStyle, type ClaimStyle} from './lib/claim-bar/claim-model';
export {Command} from './lib/command/command';
export {ReasonDialog, type ReasonDialogResult} from './lib/dialog/reason-dialog';
export {Empty} from './lib/empty/empty';
export {FileTree, type FileTreeNode} from './lib/file-tree/file-tree';
export {globMatch} from './lib/glob/glob';
export {InboxItemRow, inboxKind} from './lib/inbox-item/inbox-item';
export {Markdown} from './lib/markdown/markdown';
export {parseMarkdown, type MdBlock, type MdInline} from './lib/markdown/markdown-ast';
export {isKnownProblem, problemDetails, problemSentence, problemSlug, type ProblemContext} from './lib/problem/problems';
export {SessionLine, doneLine} from './lib/session-line/session-line';
export {Sheet, SHEET_BESIDE_QUERY} from './lib/sheet/sheet';
export {Time} from './lib/time/time';
export {TraceOutline} from './lib/trace-outline/trace-outline';
export {RELATION_WORDS, buildOutline, refId, traceTypeWord, type OutlineEntry, type TraceDirection} from './lib/trace-outline/outline';
