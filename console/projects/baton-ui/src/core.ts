/*
 * The part of baton-ui a console loads at start (its shell, services and app root): types, icons, states, banners,
 * live announcements, toasts, the clock and the words. Code that runs before a page loads imports from
 * 'baton-ui/core', so the components only pages use (the file tree, Markdown, dialogs, the trace outline) load with
 * those pages instead of with the first screen.
 */
export * from './lib/api';
export * from './brand/icons';
export * from './brand/states';
export {Banner} from './lib/banner/banner';
export {AgentMark, Avatar, Marks, SessionMark, TeamMark, initials, type PersonStatus, type SessionState} from './lib/identity/identity';
export {PageHeader} from './lib/page-header/page-header';
export {Palette, type PaletteEntry} from './lib/palette/palette';
export {Sidebar, type NavGroup, type NavItem} from './lib/sidebar/sidebar';
export {Tip, Tips, isCut} from './lib/tooltip/tooltip';
export {Icon} from './lib/icon/icon';
export {LiveAnnouncer} from './lib/live/live-announcer';
export {LiveRegion} from './lib/live/live-region';
export {SheetHost} from './lib/sheet/sheet-host';
export {StateChip} from './lib/state-chip/state-chip';
export {chipFor, trustChip, type ChipState} from './lib/state-chip/state-map';
export {capitalize, count, firstName, listOf, ordinal, possessive} from './lib/text/words';
export {Clock, FixedClock, READER_TIME_ZONE, provideFixedClock} from './lib/time/clock';
export {absoluteTime, clockWithSeconds, durationWords, fullTime, relativeTime, shortSpan, timePhrase} from './lib/time/format';
export {ToastOutlet, Toasts, type ToastAction} from './lib/toast/toast';
