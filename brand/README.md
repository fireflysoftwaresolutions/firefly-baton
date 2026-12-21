# firefly baton identity

baton's mark, lockups, banners, favicons and console tokens, in the Firefly framework brand family. Open
[`index.html`](index.html) for the specimen: every logo, and the claim and session states in both themes.

## The idea

In a relay, only the runner holding the baton runs, the baton passes hand to hand, and every lap is recorded. In
baton, a claim is the baton, a handoff passes it, and the journal is the race log.

The mark is a lowercase b. Its bowl is a running track, a straight back, and one round turn. Its ascender is the
baton: an amber capsule held half a stroke above the letter. The first b of the wordmark repeats it. Only the
holder carries amber, in the logo, the banner, and the console.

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
       alt="firefly baton: Claim the work. Pass it on. Trace every change. People and their AI agents, never on the same work.">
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
- Don't rotate, stretch, outline, add effects, recolor single parts, retype the wordmark, or change the parent
  logo. In the family lockup, keep the parent endorsement and the divider.
- Backgrounds: paper or white for `color`, charcoal for `reversed`, amber or photos only with a mono version.

## Tagline

> Claim the work. Pass it on. Trace every change.
>
> People and their AI agents, never on the same work.

The three sentences follow the product's three acts (claim, handoff, journal) in the reader's own verbs. The
subline says who it is for and the benefit. Keep both in English.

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

Rules that keep the states readable:

- Amber means the current holder and the primary action. Don't use it for anything else in the console.
- In the light theme an amber bar reaches 3:1 only through its gold `edge`: always draw it.
- Show times both ways, in the reader's time zone, for example until 14:20 (in 12 min). Use `font-variant-numeric:
  tabular-nums` for times, durations, counts, and fencing tokens.
- Use the monospace face only for paths, globs, branches, fencing tokens, and hashes.
- Tap targets are 44 px on phones and coarse pointers (`--layout-target-touch`), at least 24 px elsewhere.

### Contrast

The build checks 252 color pairs against WCAG 2.2 AA (4.5:1 for text, 3:1 for borders, bars and focus) and stops
if one fails. `contrast.json` lists every pair. The lowest is the light theme's subtle text on sunken surfaces,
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
