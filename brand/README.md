# firefly baton identity

baton's mark, lockups, banners, favicons and console tokens, in the Firefly framework brand family. Open
[`index.html`](index.html) for the specimen: every logo, and the claim, session, and ledger states in both themes.

## The idea

In a relay, only the runner holding the baton runs, the baton passes hand to hand, and every lap is recorded. In
baton, a claim is the baton, a handoff passes it, and the journal is the race log.

The mark is a lowercase b. Its bowl is a running track, a straight back, and one round turn. Its stem rises a
little above the bowl, and the rest of the ascender is the baton: an amber capsule held half a stroke above the
stem. The first b of the wordmark repeats it. Only the holder carries amber, in the logo, the banner, and the
console.

## Which file to use

| Where | File |
| --- | --- |
| Repository README hero | `repository-banner.svg` (light) and `repository-banner-dark.svg` (dark), in a `<picture>` |
| GitHub social preview | `exports/social-preview.png` (1280×640) |
| Documents, slides, the website | `logos/firefly-baton-lockup-<colorway>.svg`, or `exports/…-1600.png` |
| Console header and sidebar | `logos/firefly-baton-compact-<colorway>.svg` (192 px wide) |
| App icon, avatar, small spaces | `logos/baton-symbol-<colorway>.svg`, or `exports/baton-symbol-<colorway>-<size>.png` (16 to 512) |
| The product name alone, after the parent is already shown | `logos/baton-wordmark-<colorway>.svg` |
| Browser tab, home screen, PWA | `favicon/` (below) |
| Console styles | `tokens.css`, generated from `tokens.json` |

Colorways: `color` (charcoal on paper or white), `reversed` (paper on charcoal), `mono-black` and `mono-white` (one
color, for one-color print, amber grounds and photos).

The repository banner in the project README:

```html
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="brand/repository-banner-dark.svg">
  <img src="brand/repository-banner.svg" width="1280" height="480"
       alt="firefly baton: Claim the work. Pass it on. Trace every change. The live ledger for people and their AI agents.">
</picture>
```

The favicons in the console's `index.html` (copy `favicon/` to the site root):

```html
<link rel="icon" href="/favicon.ico" sizes="48x48">
<link rel="icon" href="/favicon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<link rel="manifest" href="/site.webmanifest">
```

The favicon is the mark on a charcoal tile, so it stays visible on light and dark browser chrome.

## Rules for the mark

- Smallest size: 16 px for the symbol, 160 px wide for the full lockup, 120 px for the compact lockup.
- The symbol's shapes sit on a 6-unit grid of its 96-unit box, so its edges are sharp at 16, 32, and 48 px. Use
  those sizes for raster icons.
- Clear space: one stroke (an eighth of the symbol's width) on every side.
- Keep the baton amber, upright, and apart from the letter. In one-color versions it takes the ink color.
- Keep the stem above the bowl. Without it the letter reads as a capital D (below).
- Don't rotate, stretch, outline, add effects, recolor single parts, retype the wordmark, or change the parent
  logo. In the family lockup, keep the parent endorsement and the divider.
- Backgrounds: paper or white for `color`, charcoal for `reversed`, amber or photos only with a mono version.

### Why the stem rises

The first mark stopped the stem at the top of the bowl. Charcoal alone was then a capital D, and with the amber
capsule above it the symbol read as "iD" at 32 px and below. Four variants were drawn on the 6-unit grid and
rendered at 16, 24, 32, and 48 px on paper and on charcoal, as flat icons and on the favicon tile:

| Variant | Shape | Stem above the bowl at 16 / 32 / 48 px | Read |
| --- | --- | --- | --- |
| A, the first mark | Bowl 54 units tall, capsule 24 units | 0 / 0 / 0 px | "iD" at every size |
| B | Same bowl, round dot instead of the capsule | 2 / 4 / 6 px | b, but the dot is an i's dot, and the baton is lost |
| **C, chosen** | **Bowl 48 units, capsule 18 units** | **2 / 4 / 6 px** | **b at every size; the baton stays a capsule** |
| D | Bowl 48 units, round dot | 3 / 6 / 9 px | b, but the same dot as B |

C keeps the idea, an upright baton on the letter, and gives the charcoal shape the one cue that separates a b from
a D: a stem above the bowl. The bowl is 6 units shorter, which keeps the symbol in its box with the same margins. A
pixel comparison with Manrope's own b and D did not tell the variants apart (the first mark scored as close to b as
any other), so the choice rests on the stem and on looking. A quick check with five people who have not seen the
mark, at 16, 32, and 48 px, is still the best confirmation.

## Tagline

> Claim the work. Pass it on. Trace every change.
>
> The live ledger for people and their AI agents.

The three sentences follow the product's three acts (claim, handoff, journal) in the reader's own verbs. The
subline names what baton is (a ledger), who it is for (people and their AI agents together), and that it is live:
claims, handoffs and journal entries show the moment they happen. It promises nothing v1 does not do: it does not say
that baton keeps two holders apart, because intent and shared claims, and advise mode, let them work side by side.
Keep both in English.

## Console tokens

`tokens.json` is the source; `tokens.css` sets every value as a CSS custom property, light by default, dark from
the system setting, and `data-theme="light|dark"` on `<html>` wins over both. Components use role tokens only
(`--surface`, `--text`, `--claim-exclusive-ink`), never palette values.

| Group | Tokens |
| --- | --- |
| Surfaces | canvas, sunken, surface, raised, hover, selected, disabledBg |
| Text | text, muted, subtle, link, disabledInk, onAccent |
| Action | accent (amber), accentHover, accentPress, accentEdge, focus |
| Lines | line (decorative), border (cards), fieldBorder (inputs, 3:1) |
| Status | success, info, warning, and danger, each with ink and bg |
| States | claims, sessions, handoffs, results, sources, items, buckets, requests, and trust, each with ink, bg, and edge (following) |
| Type | Manrope 400 to 700: caption 12, small 13, body 14, reading 16, titles 16, 20, 24, display 32; monospace 12 for paths only |
| Space, radius, elevation, motion | a 4 px scale; radius 4 to 16 and pill; three shadow levels per theme; 120, 200, and 320 ms |

### Claim and session states

Color never carries a state alone. Each state has its label, a border style or shape, and an icon from the Firefly
icon set.

| State | Means | Cue | Icon |
| --- | --- | --- | --- |
| Exclusive | One holder; others get a conflict | Solid border, amber | `security` |
| Shared | Many holders; blocks an exclusive claim | Double border, slate | `team` |
| Intent | Someone plans to work here; never blocks | Dashed border (3 2.5), no fill | `edit` |
| Conflict | Two claims overlap; wait, ask for a handoff, or pick other work | Solid border, red | `warning` |
| Waiting | In the queue; granted when the holder releases | Solid border, violet | `pending` |
| Expired | The lease ran out; kept in the journal, holds nothing | Dotted border, struck-through label | `time` |
| Active session | Heartbeats arrive; claims renew | Filled dot, green | `success` |
| Idle session | Connected, no recent activity | Hollow ring | `time` |
| Stale session | Heartbeats stopped; claims expire with the lease | Dashed ring, ochre | `timer` |

Each state has `ink` (text and icons, 4.5:1 on its `bg` and on every surface), `bg` (chips), `edge` (chip borders,
3:1), and, for states drawn as bars or dots, `solid` (3:1 on surface and canvas) and `onSolid` (text on it).

### Ledger states

The console shows where each handoff, result, work item, and request is, and how far the journal can trust an entry.
The same three cues hold in every group, so a reader learns them once:

- **Hue, the kind of outcome.** Violet waits on a person, slate is in motion, green went well, ochre needs
  attention, red failed or was turned down, gray has no outcome yet or is a plain no, muted gray has ended. Amber
  stays with the holder.
- **Border, the point in its life.** Dashed: not acted on yet. Solid: live or settled. Double: a person's verdict.
  Dotted: closed without an outcome.
- **Icon and label, the state itself.** No two states of one group share an icon; the build stops if they do.

Tokens are `--<group>-<state>-ink`, `-bg` and `-edge`, for example `--item-in-progress-edge` or
`--trust-verified-hook-ink`. Every state is a chip: the label in `ink` on `bg`, with a 1 px border in `edge` (3 px
for double), and its icon in `ink` before the label.

| Handoffs | Means | Cue | Icon |
| --- | --- | --- | --- |
| Proposed | Sent. The receiver has not opened it yet | Dashed border, violet | `send` |
| Seen | The receiver opened it and has not answered yet | Solid border, violet | `monitoring` |
| Accepted | The receiver took it. Its claims moved with new tokens | Solid border, green | `success` |
| Declined | The receiver said no, with a reason. The claims went back to the sender | Solid border, gray | `close` |
| Expired | Nobody accepted in time. The claims went back to the sender or were released | Dotted border, muted gray | `time` |
| Withdrawn | The sender took it back before an answer | Dotted border, muted gray | `arrow-left` |

| Result verification | Means | Cue | Icon |
| --- | --- | --- | --- |
| Recorded | Saved, with no check attached yet | Dashed border, gray | `document` |
| Passed | Every attached check passed. It can be approved | Solid border, green | `check` |
| Partial | Some checks passed and some did not | Solid border, ochre | `warning` |
| Failed | A check failed. Fix it and record a new result | Solid border, red | `error` |
| Approved | A person signed it off against the named checks | Double border, green | `approval` |
| Rejected | A person turned it down, with a reason | Double border, red | `close` |
| Superseded | A newer result replaced it. Follow the link to the new one | Dotted border, muted gray | `link` |

| Result source | Means | Cue | Icon |
| --- | --- | --- | --- |
| Observed | baton saw it happen: a git hook or a CI webhook | Solid border, slate | `monitoring` |
| Reported | An agent said so. baton did not see it | Dashed border, gray | `message` |
| Unattributed | No session made it, such as a commit made outside baton. It counts against journal coverage | Solid border, ochre | `help` |

| Work items | Means | Cue | Icon |
| --- | --- | --- | --- |
| Backlog | Not refined yet. Not ready to start | Dashed border, gray | `backlog` |
| Ready | Refined, with done-when criteria. Anyone may start it | Dashed border, slate | `milestone` |
| In progress | Someone holds its lock and works on it | Solid border, slate | `pending` |
| Blocked | Waiting on something outside the team, with a reason | Solid border, ochre | `warning` |
| In review | Submitted. Waiting for a reviewer | Solid border, violet | `search` |
| Done | Finished, with its evidence linked | Solid border, green | `success` |
| Canceled | Stopped, with a reason. It can be reopened | Dotted border, muted gray | `close` |

| Buckets | Means | Cue | Icon |
| --- | --- | --- | --- |
| Now | Worked on in this cycle | Solid border, slate | `objective` |
| Next | Starts when the current work is done | Solid border, gray | `chevron-right` |
| Later | Kept, not planned yet | Dashed border, gray | `roadmap` |

| Requests | Means | Cue | Icon |
| --- | --- | --- | --- |
| Open | Waiting for an answer until its due time | Dashed border, violet | `notification` |
| Answered | The person answered. The answer is recorded | Solid border, green | `check` |
| Declined | The person said no, with a reason | Solid border, gray | `close` |
| Expired | The due time passed with no answer. The asker was told | Dotted border, muted gray | `time` |
| Withdrawn | The asker took it back | Dotted border, muted gray | `arrow-left` |

| Journal entry trust | Means | Cue | Icon |
| --- | --- | --- | --- |
| Verified hook | A trusted hook on a registered device saw it happen | Solid border, green | `controls` |
| Cloud runner | A hosted agent did it. The runner’s token names it; there is no device | Solid border, slate | `cloud` |
| Self-reported | The agent reported it through MCP. Nothing on the machine checked it | Dashed border, gray | `message` |
| Replayed | Recorded on the device during an outage and sent later. Its time is the device’s | Dashed border, ochre | `sync` |

State names follow the requirements' state machines. The console labels a handoff in `acknowledged` as Seen, the
word its sender sees.

Rules that keep the states readable:

- Amber means the current holder and the primary action. Don't use it for anything else in the console.
- In the light theme an amber bar reaches 3:1 only through its gold `edge`: always draw it.
- Show times both ways, in the reader's time zone, for example until 14:20 (in 12 min). Use `font-variant-numeric:
  tabular-nums` for times, durations, counts, and fencing tokens.
- Use the monospace face only for paths, globs, branches, fencing tokens, and hashes.
- Tap targets are 44 px on phones and coarse pointers (`--layout-target-touch`), at least 24 px elsewhere.

### Contrast

The build checks 672 color pairs against WCAG 2.2 AA (4.5:1 for text, 3:1 for borders, bars and focus) and stops
if one fails. It also stops when a state has no label, no border or shape, or an icon another state of its group
uses. `contrast.json` lists every pair. The lowest is the light theme's subtle text on sunken surfaces,
4.67:1.

## Rebuild

Every SVG, PNG, favicon, banner, `tokens.css`, `contrast.json`, `index.html` and `assets.json` comes from
`tools/build.mjs`. Edit `tokens.json` or the build script, never the outputs:

```sh
npm ci --prefix brand/tools
npm run build --prefix brand/tools
```

The build uses Manrope 500 outlines from `@fontsource/manrope` 5.2.8, `fontkit` 2.0.4 and `@resvg/resvg-js` 2.6.2,
as the firefly koinon build does. Lettering is outlined, so no installed font is needed to show the logos.
`assets.json` records the SHA-256 hash of every shipped file.

## License

See [`NOTICE.md`](NOTICE.md). Manrope is under the SIL Open Font License 1.1 ([`OFL.txt`](OFL.txt)).
