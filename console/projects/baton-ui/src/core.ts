/*
 * The part of baton-ui a console loads at start (its shell, services and app root): types, the icon component,
 * banners, live announcements, toasts, the clock and the words. Code that runs before a page loads imports from
 * 'baton-ui/core', so what only pages use (the icon table, the state chips and their states, the command palette,
 * the file tree, Markdown, dialogs, the trace outline) loads with those pages instead of with the first screen.
 */
export * from './lib/api';
export type {IconName, IconShape} from './brand/icons';
export {Banner} from './lib/banner/banner';
export {AgentMark, Avatar, Marks, SessionMark, TeamMark, initials, type PersonStatus, type SessionState} from './lib/identity/identity';
// The header's status slot, which the app provides at start; the header itself loads with the pages that draw it.
export type {Trail, TrailStep} from './lib/page-header/page-header';
export {PAGE_HEADER_STATUS} from './lib/page-header/page-header-status';
export {Sidebar, type NavItem, type NavPlace} from './lib/sidebar/sidebar';
export {Term, Tip, Tips, isCut} from './lib/tooltip/tooltip';
export {Icon} from './lib/icon/icon';
export {ICON_TABLE, registerIcons, type IconTable} from './lib/icon/icon-table';
export {LiveAnnouncer} from './lib/live/live-announcer';
export {LiveRegion} from './lib/live/live-region';
export {SheetHost} from './lib/sheet/sheet-host';
export {capitalize, count, firstName, listOf, ordinal, possessive, teamName} from './lib/text/words';
// Whether a record is the person herself, never an agent (D726): the start-up Directory leaves her out of its agents.
// From its own module: the agent names and their host tables in agents.ts load with the pages that show them.
export {isDirect} from './lib/attribution/direct';
export {Clock, FixedClock, READER_TIME_ZONE, provideFixedClock} from './lib/time/clock';
export {absoluteTime, clockWithSeconds, durationWords, fullTime, relativeTime, shortSpan, timePhrase} from './lib/time/format';
export {ToastOutlet, Toasts, type ToastAction} from './lib/toast/toast';
