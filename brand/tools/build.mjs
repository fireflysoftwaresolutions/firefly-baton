// Copyright 2026 Firefly Software Foundation
// SPDX-License-Identifier: Apache-2.0
//
// Builds the firefly baton identity from tokens.json and Manrope 500 outlines:
// the mark, lockups, favicons, banners, the social preview, tokens.css, the
// contrast report and the asset manifest. It stops when a color pair fails
// WCAG 2.2 AA or a line of banner text runs into the artwork.
import {readFileSync, writeFileSync, mkdirSync, readdirSync, statSync} from 'node:fs';
import {resolve, dirname, relative, join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {openSync} from 'fontkit';
import {Resvg} from '@resvg/resvg-js';

const here = dirname(fileURLToPath(import.meta.url));
const brand = resolve(here, '..');
const font = openSync(resolve(here, 'node_modules/@fontsource/manrope/files/manrope-latin-500-normal.woff'));
const tokensText = readFileSync(resolve(brand, 'tokens.json'), 'utf8');
// JSON.parse keeps the last of two equal keys without a word, so a new icon role named like an old one would
// silently replace it. Walk the text once and stop on any key repeated in one object.
function duplicateKeys(text) {
  const found = [];
  const stack = [];
  const re = /"((?:[^"\\]|\\.)*)"(\s*:)?|[{}\[\]]/g;
  let m;
  while ((m = re.exec(text))) {
    if (m[0] === '{') stack.push(new Set());
    else if (m[0] === '[') stack.push(null);
    else if (m[0] === '}' || m[0] === ']') stack.pop();
    else if (m[2] && stack.at(-1)) {
      const keys = stack.at(-1);
      if (keys.has(m[1])) found.push(m[1]);
      keys.add(m[1]);
    }
  }
  return found;
}
const dupes = duplicateKeys(tokensText);
if (dupes.length) {
  console.error(`tokens.json repeats a key in one object: ${dupes.join(', ')}`);
  process.exit(1);
}
const tokens = JSON.parse(tokensText);
const P = tokens.palette;
const HEADER = '<!-- Copyright 2026 Firefly Software Foundation SPDX-License-Identifier: Apache-2.0 -->\n';
const written = [];

function save(path, body) {
  const file = resolve(brand, path);
  mkdirSync(dirname(file), {recursive: true});
  if (typeof body === 'string' && /\.(svg|html)$/.test(path)) body = HEADER + body;
  writeFileSync(file, body);
  written.push(path);
}
const png = (svg, width) => new Resvg(svg, {fitTo: {mode: 'width', value: width}, font: {loadSystemFonts: false}}).render().asPng();
const svgDoc = (box, body, title) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${box}" role="img"><title>${title}</title>${body}</svg>`;

// ---------------------------------------------------------------- contrast
function luminance(hex) {
  const v = hex.replace('#', '');
  const c = [0, 2, 4].map(i => parseInt(v.slice(i, i + 2), 16) / 255).map(x => (x <= 0.04045 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4));
  return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
}
function ratio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}
// ---------------------------------------------------------------- states
// Every state group in tokens.states, and the CSS prefix of its tokens. A
// state never relies on color alone: it needs a label, a border or a shape,
// and an icon no other state of its group uses.
const PREFIX = {claims: 'claim', sessions: 'session', handoffs: 'handoff', results: 'result', sources: 'source', items: 'item', buckets: 'bucket', requests: 'request', trust: 'trust', plans: 'plan', projects: 'project', dataRequests: 'data-request', runs: 'run', steps: 'step', marks: 'mark'};
const BORDERS = ['solid', 'dashed', 'dotted', 'double'];
const stateGroups = Object.entries(tokens.states).filter(([, v]) => v && typeof v === 'object' && Object.values(v).every(d => d && typeof d === 'object' && d.light && d.dark));
const cueErrors = [];
for (const [group, states] of stateGroups) {
  if (!PREFIX[group]) cueErrors.push(`${group}: no CSS prefix in PREFIX`);
  const icons = new Map();
  for (const [state, d] of Object.entries(states)) {
    if (!d.label || !d.meaning) cueErrors.push(`${group}.${state}: needs a label and a meaning`);
    if (!d.icon) cueErrors.push(`${group}.${state}: needs an icon`);
    if (!(BORDERS.includes(d.border) || d.shape)) cueErrors.push(`${group}.${state}: needs a border (${BORDERS.join(', ')}) or a shape`);
    if (icons.has(d.icon)) cueErrors.push(`${group}.${state}: icon ${d.icon} is already ${group}.${icons.get(d.icon)}`);
    icons.set(d.icon, state);
  }
}
// A bucket is where an item waits, not what state it is in: its icon must not
// read as any item or project state (Later once showed the Archived icon).
for (const [bucket, d] of Object.entries(tokens.states.buckets)) {
  for (const group of ['items', 'projects']) {
    const same = Object.entries(tokens.states[group]).find(([, x]) => x.icon === d.icon);
    if (same) cueErrors.push(`buckets.${bucket}: icon ${d.icon} is already ${group}.${same[0]}`);
  }
}
if (cueErrors.length) {
  for (const e of cueErrors) console.error(`state cue ${e}`);
  process.exit(1);
}

// ---------------------------------------------------------------- icons
// The console icon set is Lucide (lucide-static, pinned in package.json, D35).
// Every state icon and every interface icon in tokens.icons.ui must exist in
// the pinned package; the build copies each one into icons/ and a sprite.
const lucide = resolve(here, 'node_modules/lucide-static');
const lucideVersion = JSON.parse(readFileSync(resolve(lucide, 'package.json'), 'utf8')).version;
const iconNames = [...new Set([
  ...stateGroups.flatMap(([, states]) => Object.values(states).map(d => d.icon)),
  ...Object.values(tokens.icons.ui),
])].sort();
const iconBody = {};
const missing = [];
for (const name of iconNames) {
  let svg;
  try { svg = readFileSync(resolve(lucide, 'icons', `${name}.svg`), 'utf8'); } catch { missing.push(name); continue; }
  const inner = svg.replace(/<!--[\s\S]*?-->/g, '').replace(/^[\s\S]*?<svg[^>]*>/, '').replace(/<\/svg>[\s\S]*$/, '');
  iconBody[name] = inner.split('\n').map(l => l.trim()).filter(Boolean).join('');
}
if (missing.length) {
  for (const n of missing) console.error(`icon ${n}: not in lucide-static ${lucideVersion}`);
  process.exit(1);
}
const ICON_ATTRS = 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"';
const iconNotice = `<!-- Lucide ${lucideVersion}, ISC License, Copyright (c) Lucide Icons and Contributors: see icons/LICENSE -->\n`;
function saveRaw(path, body) {
  const file = resolve(brand, path);
  mkdirSync(dirname(file), {recursive: true});
  writeFileSync(file, body);
  written.push(path);
}
for (const name of iconNames) {
  saveRaw(`icons/${name}.svg`, `${iconNotice}<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" ${ICON_ATTRS} aria-hidden="true">${iconBody[name]}</svg>\n`);
}
saveRaw('icons/sprite.svg', `${iconNotice}<svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true">\n${iconNames.map(n => `<symbol id="i-${n}" viewBox="0 0 24 24" ${ICON_ATTRS}>${iconBody[n]}</symbol>`).join('\n')}\n</svg>\n`);
saveRaw('icons/LICENSE', readFileSync(resolve(lucide, 'LICENSE'), 'utf8'));
// An inline icon for the specimen: decorative, next to its text label.
const icon = (name, cls = 'i') => `<svg class="${cls}" viewBox="0 0 24 24" ${ICON_ATTRS} aria-hidden="true" focusable="false">${iconBody[name]}</svg>`;

const pairs = [];
const need =(theme, what, fg, bg, min) => pairs.push({theme, what, fg, bg, ratio: Math.round(ratio(fg, bg) * 100) / 100, min});
const TEXT = tokens.contrast.text, UI = tokens.contrast.nonText;
for (const [name, t] of Object.entries(tokens.themes)) {
  const grounds = ['canvas', 'surface', 'raised', 'sunken', 'hover', 'selected'];
  for (const role of ['text', 'muted', 'subtle', 'link']) for (const g of grounds) need(name, `${role} on ${g}`, t[role], t[g], TEXT);
  need(name, 'onAccent on accent', t.onAccent, t.accent, TEXT);
  need(name, 'onAccent on accentHover', t.onAccent, t.accentHover, TEXT);
  need(name, 'disabledInk on disabledBg', t.disabledInk, t.disabledBg, TEXT);
  for (const g of ['canvas', 'surface', 'hover']) {
    need(name, `fieldBorder on ${g}`, t.fieldBorder, t[g], UI);
    need(name, `focus on ${g}`, t.focus, t[g], UI);
    need(name, `accentEdge on ${g}`, t.accentEdge, t[g], UI);
  }
  for (const s of ['success', 'info', 'warning', 'danger']) {
    need(name, `${s} ink on its bg`, t[s].ink, t[s].bg, TEXT);
    for (const g of ['canvas', 'surface']) need(name, `${s} ink on ${g}`, t[s].ink, t[g], TEXT);
  }
  need(name, 'danger onSolid on solid', t.danger.onSolid, t.danger.solid, TEXT);
  for (const [group, states] of stateGroups) {
    for (const [state, def] of Object.entries(states)) {
      const c = def[name];
      need(name, `${group}.${state} ink on its bg`, c.ink, c.bg, TEXT);
      for (const g of ['canvas', 'surface', 'raised']) need(name, `${group}.${state} ink on ${g}`, c.ink, t[g], TEXT);
      for (const g of ['canvas', 'surface']) need(name, `${group}.${state} edge on ${g}`, c.edge, t[g], UI);
      // A light amber bar reaches 3:1 through its edge, not its fill (tokens.states.note).
      if (c.solid && !(name === 'light' && state === 'exclusive')) for (const g of ['canvas', 'surface']) need(name, `${group}.${state} solid on ${g}`, c.solid, t[g], UI);
      if (c.onSolid) need(name, `${group}.${state} onSolid on solid`, c.onSolid, c.solid, TEXT);
    }
  }
}
// Banner and social preview lettering.
need('banner-dark', 'headline paper on charcoal', P.paper, P.charcoal, TEXT);
need('banner-dark', 'subline stone on charcoal', P.stone, P.charcoal, TEXT);
need('banner-light', 'headline ink on paper', P.ink, P.paper, TEXT);
need('banner-light', 'subline muted on paper', P.muted, P.paper, TEXT);
need('mark', 'paper body on charcoal tile', P.paper, P.charcoal, UI);
need('mark', 'amber baton on charcoal tile', P.amber, P.charcoal, UI);
need('mark', 'charcoal body on paper', P.charcoal, P.paper, UI);
need('mark', 'charcoal body on white', P.charcoal, P.white, UI);
const failed = pairs.filter(p => p.ratio < p.min);
if (failed.length) {
  for (const f of failed) console.error(`contrast ${f.theme}: ${f.what} ${f.fg} on ${f.bg} = ${f.ratio}, needs ${f.min}`);
  process.exit(1);
}

// ---------------------------------------------------------------- the mark
// A lowercase b on a 6-unit grid of a 96 box, so every edge lands on a whole
// pixel at 16, 32 and 48 px. The bowl is a running track (a straight back and
// a round turn). The stem rises a quarter of the bowl above it, so the
// charcoal shape alone is a b, never a capital D; the baton, an amber capsule,
// sits on the stem half a stroke apart. See brand/README.md, "Why the stem
// rises", for the legibility test that chose it.
const MARK = {
  body: 'M12 30H24V42H60A24 24 0 0 1 60 90H12ZM24 54V78H60A12 12 0 0 0 60 54Z',
  baton: 'M12 12A6 6 0 0 1 24 12V18A6 6 0 0 1 12 18Z',
};
const mark = (ink, accent) => `<path fill="${ink}" fill-rule="evenodd" d="${MARK.body}"/><path fill="${accent}" d="${MARK.baton}"/>`;

// ---------------------------------------------------------------- lettering
// The first b of "baton" repeats the mark: Manrope's stem stops a little
// above the x-height and the rest of the ascender becomes the amber baton, a
// third of a stem above it, with its top where the original capsule's was.
const B_STEM_FROM = 'L139 1440L318 1440';
const B_STEM_TO = 'L139 1200L318 1200';
const batonCapsule = (() => {
  const x0 = 139, x1 = 318, y0 = 1260, y1 = 1500, r = (x1 - x0) / 2;
  return `M${x0} ${y0 + r}V${y1 - r}A${r} ${r} 0 0 0 ${x1} ${y1 - r}V${y0 + r}A${r} ${r} 0 0 0 ${x0} ${y0 + r}Z`;
})();
function glyphRun(text, ink, accent) {
  const run = font.layout(text);
  let advance = 0;
  const body = run.glyphs.map((glyph, i) => {
    let form = `<path d="${glyph.path.toSVG()}"/>`;
    if (text === 'baton' && i === 0) {
      const d = glyph.path.toSVG();
      if (!d.includes(B_STEM_FROM)) throw new Error('Manrope b outline changed: update the custom b');
      form = `<path d="${d.replace(B_STEM_FROM, B_STEM_TO)}"/><path fill="${accent}" d="${batonCapsule}"/>`;
    }
    const placed = `<g transform="translate(${advance} 0)">${form}</g>`;
    advance += run.positions[i].xAdvance;
    return placed;
  }).join('');
  return {body, advance};
}
function type(text, x, y, size, ink, accent = ink) {
  const {body, advance} = glyphRun(text, ink, accent);
  const k = size / font.unitsPerEm;
  return {body: `<g fill="${ink}" transform="translate(${x} ${y}) scale(${k} ${-k})">${body}</g>`, width: advance * k};
}
function nested(source, x, y, width) {
  const box = source.match(/viewBox="([^"]+)"/)[1].split(' ').map(Number);
  return source.replace(HEADER, '').replace(/^<!--[^>]*-->\n?/, '').replace('<svg ', `<svg x="${x}" y="${y}" width="${width}" height="${(width * box[3]) / box[2]}" `);
}

// ---------------------------------------------------------------- logos
const variants = [
  ['color', P.charcoal, P.amber],
  ['reversed', P.paper, P.amber],
  ['mono-black', P.charcoal, P.charcoal],
  ['mono-white', P.white, P.white],
];
const lockups = {};
for (const [name, ink, accent] of variants) {
  const symbol = svgDoc('0 0 96 96', mark(ink, accent), 'firefly baton mark');
  save(`logos/baton-symbol-${name}.svg`, symbol);
  for (const size of [16, 24, 32, 48, 64, 128, 256, 512]) save(`exports/baton-symbol-${name}-${size}.png`, png(symbol, size));

  const word = type('baton', 4, 78, 80, ink, accent);
  const wordmark = svgDoc(`0 0 ${Math.ceil(word.width + 8)} 100`, word.body, 'baton');
  save(`logos/baton-wordmark-${name}.svg`, wordmark);

  const parent = readFileSync(resolve(brand, `source/firefly-${name}.svg`), 'utf8');
  const end = type('baton', 300, 76, 72, ink, accent);
  const lockupWidth = Math.ceil(end.width + 312);
  const lockup = svgDoc(`0 0 ${lockupWidth} 104`, nested(parent, 8, 27, 206) + `<path d="M245 20V86" stroke="${ink}" stroke-opacity=".35" stroke-width="1.5"/>` + end.body, 'firefly | baton');
  lockups[name] = lockup;
  save(`logos/firefly-baton-lockup-${name}.svg`, lockup);
  save(`exports/firefly-baton-lockup-${name}-1600.png`, png(lockup, 1600));

  const compactHeight = (192 * 104) / lockupWidth;
  const compact = svgDoc(`0 0 192 ${Math.ceil(compactHeight)}`, nested(lockup, 0, (Math.ceil(compactHeight) - compactHeight) / 2, 192), 'firefly baton');
  save(`logos/firefly-baton-compact-${name}.svg`, compact);
}

// ---------------------------------------------------------------- favicons
// A charcoal tile keeps the mark visible on light and dark browser chrome.
const tile = (radius) => `<rect width="96" height="96" rx="${radius}" fill="${P.charcoal}"/>`;
const tileIcon = svgDoc('0 0 96 96', tile(18) + mark(P.paper, P.amber), 'firefly baton');
save('favicon/favicon.svg', tileIcon);
function ico(images) {
  const header = Buffer.alloc(6 + 16 * images.length);
  header.writeUInt16LE(0, 0); header.writeUInt16LE(1, 2); header.writeUInt16LE(images.length, 4);
  let offset = header.length;
  images.forEach(({size, data}, i) => {
    const e = 6 + 16 * i;
    header.writeUInt8(size >= 256 ? 0 : size, e); header.writeUInt8(size >= 256 ? 0 : size, e + 1);
    header.writeUInt16LE(1, e + 4); header.writeUInt16LE(32, e + 6);
    header.writeUInt32LE(data.length, e + 8); header.writeUInt32LE(offset, e + 12);
    offset += data.length;
  });
  return Buffer.concat([header, ...images.map(i => i.data)]);
}
save('favicon/favicon.ico', ico([16, 32, 48].map(size => ({size, data: png(tileIcon, size)}))));
for (const size of [16, 32, 48]) save(`favicon/favicon-${size}.png`, png(tileIcon, size));
// Full-bleed squares: iOS and Android apply their own mask.
const padded = (scale, radius = 0) => svgDoc('0 0 96 96', `<rect width="96" height="96" rx="${radius}" fill="${P.charcoal}"/><g transform="translate(${48 - 48 * scale} ${48 - 48 * scale}) scale(${scale})">${mark(P.paper, P.amber)}</g>`, 'firefly baton');
save('favicon/apple-touch-icon.png', png(padded(0.72), 180));
save('favicon/icon-192.png', png(padded(0.78, 18), 192));
save('favicon/icon-512.png', png(padded(0.78, 18), 512));
save('favicon/icon-maskable-512.png', png(padded(0.6), 512));
save('favicon/site.webmanifest', JSON.stringify({
  name: 'firefly baton',
  short_name: 'baton',
  icons: [
    {src: 'icon-192.png', sizes: '192x192', type: 'image/png'},
    {src: 'icon-512.png', sizes: '512x512', type: 'image/png'},
    {src: 'icon-maskable-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable'},
  ],
  theme_color: P.charcoal,
  background_color: P.charcoal,
  display: 'standalone',
}, null, 2) + '\n');

// ---------------------------------------------------------------- the relay
// Three lanes, one holder at a time: a person hands the work to an agent, the
// agent hands it to a colleague's agent, and only the current holder carries
// amber. The journal below records each event at the moment it happened.
function relay(theme) {
  const dark = theme === 'dark';
  const laneInk = dark ? P.graphite : P.line;
  const holderInk = dark ? P.stone : P.muted;
  const trail = dark ? P.amber : '#cc8b33';
  const fade = dark ? [0.14, 0.62] : [0.28, 0.95];
  const journal = dark ? P.graphite : '#c9c5bb';
  const dot = dark ? P.stone : P.muted;
  const lanes = [70, 160, 250];
  let g = '';
  lanes.forEach((y, i) => {
    g += `<path d="M44 ${y}H500" stroke="${laneInk}" stroke-width="2" stroke-linecap="round"/>`;
    g += i === 0
      ? `<circle cx="12" cy="${y}" r="10" fill="none" stroke="${holderInk}" stroke-width="2.5"/>`
      : `<rect x="2" y="${y - 10}" width="20" height="20" rx="5" fill="none" stroke="${holderInk}" stroke-width="2.5"/>`;
  });
  // The path the work took fades in toward its holder, as the parent chevron's light trail does.
  g += `<defs><linearGradient id="relay-trail-${theme}" gradientUnits="userSpaceOnUse" x1="72" y1="0" x2="404" y2="0"><stop offset="0" stop-color="${trail}" stop-opacity="${fade[0]}"/><stop offset="1" stop-color="${trail}" stop-opacity="${fade[1]}"/></linearGradient></defs>`;
  g += `<path d="M72 70H176C216 70 216 160 256 160H336C368 160 372 250 404 250" fill="none" stroke="url(#relay-trail-${theme})" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>`;
  g += `<path d="M423 243H489A7 7 0 0 1 489 257H423A7 7 0 0 1 423 243Z" fill="${P.amber}"/>`;
  g += `<path d="M66 330H494" stroke="${journal}" stroke-width="2" stroke-linecap="round"/>`;
  for (const x of [72, 216, 370]) g += `<circle cx="${x}" cy="330" r="6" fill="${dot}"/>`;
  g += `<circle cx="423" cy="330" r="7" fill="${P.amber}"/>`;
  return {body: g, width: 500, height: 337};
}

// ---------------------------------------------------------------- banners
const HEADLINE = ['Claim the work.', 'Pass it on.', 'Trace every change.'];
const SUBLINE = 'The live ledger for people and their AI agents.';
function banner({width, height, theme, lockupWidth, lockupAt, size, lead, firstBaseline, subSize, subGap, art}) {
  const dark = theme === 'dark';
  const ground = dark ? P.charcoal : P.paper;
  const ink = dark ? P.paper : P.ink;
  const sub = dark ? P.stone : P.muted;
  const lockup = lockups[dark ? 'reversed' : 'color'];
  let body = `<rect width="${width}" height="${height}" fill="${ground}"/>` + nested(lockup, lockupAt[0] - 8, lockupAt[1], lockupWidth);
  let widest = 0;
  HEADLINE.forEach((line, i) => {
    const t = type(line, lockupAt[0], firstBaseline + i * lead, size, ink);
    widest = Math.max(widest, lockupAt[0] + t.width);
    body += t.body;
  });
  const subline = type(SUBLINE, lockupAt[0] + 2, firstBaseline + (HEADLINE.length - 1) * lead + subGap, subSize, sub);
  widest = Math.max(widest, lockupAt[0] + 2 + subline.width);
  body += subline.body;
  const r = relay(theme);
  const artWidth = r.width * art.scale;
  const artX = width - art.right - artWidth;
  if (widest > artX - 40) throw new Error(`${width}x${height} ${theme}: text ends at ${Math.round(widest)}, artwork starts at ${Math.round(artX)}`);
  body += `<g transform="translate(${artX} ${art.top}) scale(${art.scale})">${r.body}</g>`;
  return svgDoc(`0 0 ${width} ${height}`, body, `firefly baton: ${HEADLINE.join(' ')} ${SUBLINE}`);
}
const readme = {width: 1280, height: 480, lockupWidth: 330, lockupAt: [72, 52], size: 52, lead: 62, firstBaseline: 214, subSize: 24, subGap: 62, art: {scale: 0.92, right: 72, top: 104}};
for (const theme of ['dark', 'light']) {
  const svg = banner({...readme, theme});
  const file = theme === 'dark' ? 'repository-banner-dark.svg' : 'repository-banner.svg';
  save(file, svg);
  save(`exports/${file.replace('.svg', '.png')}`, png(svg, 1280));
}
const social = banner({width: 1280, height: 640, theme: 'dark', lockupWidth: 400, lockupAt: [80, 72], size: 64, lead: 76, firstBaseline: 300, subSize: 24, subGap: 72, art: {scale: 0.92, right: 80, top: 170}});
save('social-preview.svg', social);
save('exports/social-preview.png', png(social, 1280));

// ---------------------------------------------------------------- tokens.css
const kebab = s => s.replace(/[A-Z]/g, c => `-${c.toLowerCase()}`);
function themeVars(name) {
  const t = tokens.themes[name];
  const out = [];
  for (const [k, v] of Object.entries(t)) {
    if (k === 'colorScheme') continue;
    if (typeof v === 'object') for (const [kk, vv] of Object.entries(v)) out.push(`--${kebab(k)}-${kebab(kk)}: ${vv};`);
    else out.push(`--${kebab(k)}: ${v};`);
  }
  for (const [group, states] of stateGroups) {
    for (const [state, def] of Object.entries(states)) for (const [kk, vv] of Object.entries(def[name])) if (vv) out.push(`--${PREFIX[group]}-${kebab(state)}-${kebab(kk)}: ${vv};`);
  }
  for (const [lvl, v] of Object.entries(tokens.elevation[name])) out.push(`--shadow-${lvl}: ${v};`);
  return `color-scheme: ${t.colorScheme};\n  ${out.join('\n  ')}`;
}
const ty = tokens.typography;
const shared = [
  `--font-sans: ${ty.stack};`, `--font-mono: ${ty.mono};`,
  ...Object.entries(ty.scale).map(([k, s]) => `--type-${kebab(k)}: ${s.weight} ${s.size}px/${s.lineHeight}px var(--font-${s.family === 'mono' ? 'mono' : 'sans'});`),
  ...Object.entries(ty.tracking).map(([k, v]) => `--tracking-${k}: ${v};`),
  ...Object.entries(tokens.spacing.scale).map(([k, v]) => `--space-${k}: ${v}px;`),
  ...Object.entries(tokens.radius).filter(([, v]) => typeof v === 'number').map(([k, v]) => `--radius-${k}: ${v}px;`),
  `--motion-fast: ${tokens.motion.fast};`, `--motion-base: ${tokens.motion.base};`, `--motion-slow: ${tokens.motion.slow};`, `--motion-easing: ${tokens.motion.easing};`, `--motion-exit: ${tokens.motion.exit};`,
  // Breakpoints and column counts are numbers for media queries and grids; every other layout value is a length.
  ...Object.entries(tokens.layout).filter(([k]) => !/^(breakpoint|columns)/.test(k)).map(([k, v]) => `--layout-${kebab(k)}: ${v}px;`),
  ...Object.entries(tokens.layout).filter(([k]) => /^columns/.test(k)).map(([k, v]) => `--layout-${kebab(k)}: ${v};`),
  // Names from before the design system point at the role that replaced them (tokens.json "legacy").
  ...Object.entries(ty.legacy).filter(([k]) => k !== 'note').map(([k, v]) => `--type-${kebab(k)}: var(--type-${kebab(v)});`),
  ...Object.entries(tokens.spacing.legacy).filter(([k]) => k !== 'note').map(([k, v]) => `--space-${k}: var(--space-${v});`),
  ...Object.entries(tokens.radius.legacy).map(([k, v]) => `--radius-${k}: var(--radius-${v});`),
];
// Every legacy name must point at a token that exists, or a screen would silently lose its style.
for (const [k, v] of Object.entries(ty.legacy)) if (k !== 'note' && !ty.scale[v]) throw new Error(`typography.legacy.${k} points at a missing role ${v}`);
for (const [k, v] of Object.entries(tokens.spacing.legacy)) if (k !== 'note' && !tokens.spacing.scale[v]) throw new Error(`spacing.legacy.${k} points at a missing step ${v}`);
for (const [k, v] of Object.entries(tokens.radius.legacy)) if (typeof tokens.radius[v] !== 'number') throw new Error(`radius.legacy.${k} points at a missing radius ${v}`);
const css = `/* Copyright 2026 Firefly Software Foundation. SPDX-License-Identifier: Apache-2.0
   firefly baton console tokens ${tokens.version}, generated from brand/tokens.json by brand/tools/build.mjs.
   Light by default, dark from the system setting, and data-theme on <html> wins over both. */
:root {
  ${shared.join('\n  ')}
  ${themeVars('light')}
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
  ${themeVars('dark')}
  }
}
:root[data-theme="dark"] {
  ${themeVars('dark')}
}
@media (prefers-reduced-motion: reduce) {
  :root { --motion-fast: 0ms; --motion-base: 0ms; --motion-slow: 0ms; }
}
`;
save('tokens.css', css);

// ---------------------------------------------------------------- specimen
// brand/index.html: the identity and the console states in both themes, with
// fixture names only.
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const scopedVars = name => themeVars(name).split('\n').map(l => l.trim()).join('\n    ');
const claimRows = [
  ['exclusive', 'src/api/**', 'Ana Ruiz with Claude Code on ana-mbp', 'Renews until 14:20'],
  ['shared', 'docs/architecture.md', 'Three holders', 'Blocks exclusive claims'],
  ['intent', 'src/billing/', 'Ben Okafor with Codex', 'Plans to start after lunch'],
  ['conflict', 'src/api/users.py', 'Ben Okafor’s agent asked; Ana Ruiz holds src/api/**', 'Wait, ask for a handoff or pick other work'],
  ['waiting', 'release/26.12', 'Ben Okafor, second in the queue', 'Granted when the holder releases'],
  ['parked', 'src/api/**', 'Parked for Ben Okafor after an accepted handoff', 'Until his next coding session in the project, at most 8 hours'],
  ['expired', 'migrations/0042_leases.py', 'Lin Park’s session on lin-desktop', 'Lease ran out at 09:12'],
  ['possible', 'EU fee study.docx › slide 4', 'Ben Okafor holds the section that may hold this slide', 'Listed to both holders, never a conflict'],
];
const sessionRows = [
  ['active', 'Ana Ruiz', 'Claude Code on ana-mbp', 'Last heartbeat 4 s ago'],
  ['idle', 'Ben Okafor', 'Codex on ben-thinkpad', 'No activity for 12 min'],
  ['stale', 'Lin Park', 'Gemini CLI on lin-desktop', 'Heartbeats stopped 6 min ago; 2 claims expire at 14:31'],
];
const statePanel = name => `<section class="theme theme-${name}" aria-labelledby="t-${name}"><h3 id="t-${name}">${name === 'light' ? 'Light theme' : 'Dark theme'}</h3>
<h4>Claims</h4><ul class="rows">${claimRows.map(([s, path, who, when]) => `<li><span class="chip claim-${s}">${icon(tokens.states.claims[s].icon)}${tokens.states.claims[s].label}</span><code>${esc(path)}</code><span class="who">${esc(who)}</span><span class="when">${esc(when)}</span></li>`).join('')}</ul>
<h4>Claims map</h4><div class="map" role="img" aria-label="Claim bars: exclusive and shared bars are filled, conflict and waiting are filled, intent, parked and a possible overlap have a dashed outline, expired a dotted outline">${Object.keys(tokens.states.claims).map((s, i) => `<span class="bar bar-${s}" style="--at:${[4, 22, 40, 10, 56, 48, 30, 62][i]}%;--len:${[44, 30, 24, 36, 28, 30, 22, 26][i]}%"></span>`).join('')}</div>
<h4>Sessions</h4><ul class="rows">${sessionRows.map(([s, who, where, when]) => `<li><span class="session session-${s}"><span class="dot" aria-hidden="true"></span>${icon(tokens.states.sessions[s].icon)}${tokens.states.sessions[s].label}</span><span class="who strong">${esc(who)}</span><span class="who">${esc(where)}</span><span class="when">${esc(when)}</span></li>`).join('')}</ul>
<div class="actions"><button type="button" class="primary">Claim src/api/**</button><button type="button" class="secondary">Ask for a handoff</button><a href="#t-${name}">View journal</a></div></section>`;
const claimCss = Object.entries(tokens.states.claims).map(([s, d]) => `.chip.claim-${s}{color:var(--claim-${s}-ink);background:var(--claim-${s}-bg);border:${d.border === 'double' ? '3px double' : `1px ${d.border}`} var(--claim-${s}-edge)}` +
  (tokens.states.claims[s].light.solid ? `.bar-${s}{background:var(--claim-${s}-solid);border:1px solid var(--claim-${s}-edge)}` : `.bar-${s}{background:transparent;border:2px ${d.border} var(--claim-${s}-edge)}`)).join('\n');
// The ledger: what a handoff, a result, a work item and a request are in now,
// and how far the journal can trust an entry. Chips only; each row says what
// the state means and names its icon.
const LEDGER = [
  ['handoffs', 'Handoffs'],
  ['results', 'Result verification'],
  ['sources', 'Result source'],
  ['items', 'Work items'],
  ['buckets', 'Buckets'],
  ['requests', 'Requests'],
  ['trust', 'Journal entry trust'],
  ['plans', 'Plans'],
  ['projects', 'Project status'],
  ['dataRequests', 'Data requests'],
  ['runs', 'Runs'],
  ['steps', 'Run steps'],
  ['marks', 'Result marks'],
];
const chipBorder = (d, edge) => `${d.border === 'double' ? '3px double' : `1px ${d.border}`} ${edge}`;
const ledgerPanel = name => `<section class="theme theme-${name}" aria-labelledby="l-${name}"><h3 id="l-${name}">${name === 'light' ? 'Light theme' : 'Dark theme'}</h3>
${LEDGER.map(([group, title]) => `<h4>${title}</h4><ul class="rows legend">${Object.entries(tokens.states[group]).map(([s, d]) => `<li><span class="chip ${PREFIX[group]}-${kebab(s)}">${icon(d.icon)}${esc(d.label)}</span><span class="meaning">${esc(d.meaning)}</span><span class="cue"><code class="token">--${PREFIX[group]}-${kebab(s)}-*</code><code class="icon">${esc(d.icon)}</code></span></li>`).join('')}</ul>`).join('\n')}</section>`;
const ledgerCss = LEDGER.flatMap(([group]) => Object.entries(tokens.states[group]).map(([s, d]) => {
  const v = `${PREFIX[group]}-${kebab(s)}`;
  return `.chip.${v}{color:var(--${v}-ink);background:var(--${v}-bg);border:${chipBorder(d, `var(--${v}-edge)`)}}`;
})).join('\n');
const sessionCss = Object.keys(tokens.states.sessions).map(s => `.session-${s}{color:var(--session-${s}-ink)}`).join('');
const lockupRows = variants.map(([name]) => `<figure><div class="sample${name === 'reversed' || name === 'mono-white' ? ' on-dark' : ''}"><img src="logos/firefly-baton-lockup-${name}.svg" alt="firefly baton lockup, ${name.replace('-', ' ')}"></div><figcaption>${name.replace('-', ' ')} <a href="logos/firefly-baton-lockup-${name}.svg" download>SVG</a> <a href="exports/firefly-baton-lockup-${name}-1600.png" download>PNG</a></figcaption></figure>`).join('');
const swatches = ['charcoal', 'paper', 'amber', 'ink', 'muted', 'gold', 'stone', 'slate'].map(k => `<li><span class="swatch" style="background:${P[k]}"></span><span>${k}</span><code>${P[k]}</code></li>`).join('');
const typeRows = Object.entries(tokens.typography.scale).map(([k, s]) => `<li style="font:${s.weight} ${s.size}px/${s.lineHeight}px ${s.family === 'mono' ? 'var(--font-mono)' : 'var(--font-sans)'}"><span>${k}</span> ${s.size}/${s.lineHeight} ${s.weight}: ${esc(s.use)}</li>`).join('');
const page = `<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>firefly baton identity</title>
<link rel="icon" href="favicon/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="tokens.css">
<style>
@font-face{font-family:Manrope;font-weight:200 800;font-display:swap;src:url(fonts/manrope-latin-wght-normal.woff2) format("woff2")}
*{box-sizing:border-box}
body{margin:0;background:${P.paper};color:${P.ink};font:400 16px/1.65 var(--font-sans)}
main{max-width:1280px;margin:auto;padding:56px 48px 40px}
h1{font-size:clamp(32px,4vw,44px);font-weight:500;line-height:1.15;letter-spacing:-.02em;margin:48px 0 16px}
h2{font-size:28px;font-weight:500;letter-spacing:-.02em;margin:72px 0 16px}
h3{font:var(--type-title-sm);margin:0 0 16px}
h4{font:var(--type-label);margin:24px 0 8px;color:var(--muted)}
p{max-width:60ch;margin:0 0 16px;text-wrap:pretty}
.rules li{text-wrap:pretty}
.lead{font-size:19px;max-width:60ch}
.muted{color:${P.muted}}
a{color:${P.gold};text-underline-offset:4px}
a:focus-visible,button:focus-visible{outline:3px solid var(--focus);outline-offset:3px}
img{max-width:100%;height:auto;display:block}
.banner{border:1px solid ${P.line}}
.split{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:32px;align-items:start}
.marks{display:flex;align-items:flex-end;gap:24px;flex-wrap:wrap;margin:24px 0}
.marks figure{margin:0;text-align:center;font-size:13px;color:${P.muted}}
.marks .tile{background:${P.charcoal};padding:12px;border-radius:8px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:24px}
figure{margin:0}
.sample{background:#fff;border:1px solid ${P.line};height:160px;display:flex;align-items:center;padding:32px}
.sample.on-dark{background:${P.charcoal};border-color:${P.charcoal}}
figcaption{display:flex;gap:16px;margin-top:8px;font-size:14px}
figcaption a:first-of-type{margin-left:auto}
ul{list-style:none;margin:0;padding:0}
.theme{--pad:24px;padding:var(--pad);border-radius:var(--radius-lg);background:var(--canvas);color:var(--text);font:var(--type-body)}
.theme-light{${scopedVars('light')}}
.theme-dark{${scopedVars('dark')}}
.rows{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius-md)}
.rows li{display:grid;grid-template-columns:96px minmax(0,1.5fr) minmax(0,1fr);gap:4px 12px;align-items:center;padding:10px 12px;border-top:1px solid var(--line)}
.rows li:first-child{border-top:0}
.rows .when{grid-column:2 / -1;color:var(--muted);font:var(--type-small)}
.rows code{font:var(--type-code);color:var(--text);overflow-wrap:anywhere}
.who{color:var(--text);overflow-wrap:anywhere}.strong{font-weight:600}
.chip{display:inline-flex;justify-self:start;align-items:center;gap:4px;font:var(--type-caption);padding:2px 8px 2px 6px;border-radius:var(--radius-xs)}
.i{width:16px;height:16px;flex:none}
.icons{display:grid;grid-template-columns:repeat(auto-fill,minmax(176px,1fr));gap:8px 16px;margin:0 0 16px}
.icons li{display:flex;align-items:center;gap:12px;font-size:14px;padding:6px 0;border-top:1px solid ${P.line}}
.icons .i{width:20px;height:20px}
.icons code{color:${P.muted};font-size:12px;margin-left:auto}
${claimCss}
.chip.claim-expired{text-decoration:line-through}
${ledgerCss}
.legend li{grid-template-columns:112px minmax(0,1fr) auto;gap:4px 12px}
.legend .meaning{color:var(--text);font:var(--type-small)}
.legend .cue{display:grid;justify-items:end;gap:2px}
.legend .token{font:var(--type-code);color:var(--text)}
.legend .icon{font:var(--type-code);color:var(--muted)}
.rules{max-width:60ch;margin:0 0 24px;padding-left:20px;list-style:disc}
.rules li{margin:0 0 8px}
.map{position:relative;height:${36 + Object.keys(tokens.states.claims).length * 22}px;background:var(--surface);border:1px solid var(--border);border-radius:var(--radius-md);padding:8px 0}
.bar{position:absolute;left:var(--at);width:var(--len);height:14px;border-radius:var(--radius-pill)}
${Object.keys(tokens.states.claims).map((s, i) => `.bar-${s}{top:${12 + i * 22}px}`).join('')}
.session{display:inline-flex;align-items:center;gap:8px;font:var(--type-caption)}
.dot{width:12px;height:12px;border-radius:50%;flex:none}
${sessionCss}
.session-active .dot{background:var(--session-active-solid)}
.session-idle .dot{border:2px solid var(--session-idle-solid)}
.session-stale .dot{border:2px dashed var(--session-stale-solid)}
.actions{display:flex;gap:12px;align-items:center;flex-wrap:wrap;margin-top:24px}
button{font:var(--type-button);border-radius:var(--radius-sm);padding:8px 14px;min-height:36px;cursor:pointer}
.primary{background:var(--accent);color:var(--on-accent);border:1px solid var(--accent-edge)}
.secondary{background:var(--surface);color:var(--text);border:1px solid var(--field-border)}
.theme a{color:var(--link)}
.swatches{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:16px}
.swatches li{display:grid;gap:2px;font-size:14px}
.swatch{height:72px;border:1px solid ${P.line};border-radius:8px}
.type li{padding:8px 0;border-top:1px solid ${P.line}}
.type li span{display:inline-block;min-width:96px;color:${P.muted}}
code{font-family:var(--font-mono);font-size:.9em}
footer{margin-top:72px;padding-top:24px;border-top:1px solid ${P.line};font-size:14px;color:${P.muted};display:flex;gap:24px;flex-wrap:wrap}
@media (pointer:coarse),(max-width:760px){button,figcaption a,.actions a{min-height:${tokens.layout.targetTouch}px;min-width:${tokens.layout.targetTouch}px;display:inline-flex;align-items:center;justify-content:center}figcaption a{padding:0 8px}}
@media (max-width:760px){.rows.legend li{grid-template-columns:auto minmax(0,1fr)}.legend .meaning{grid-column:1 / -1;grid-row:2}.legend .cue{grid-row:1;grid-column:2}main{padding:32px 16px}.split,.grid{grid-template-columns:minmax(0,1fr)}.sample{height:120px;padding:20px}.swatches{grid-template-columns:repeat(2,minmax(0,1fr))}.rows li{grid-template-columns:minmax(0,1fr)}.rows .when{grid-column:1}.theme{--pad:16px}}
</style>
<main>
<picture><source media="(prefers-color-scheme: dark)" srcset="repository-banner-dark.svg"><img class="banner" src="repository-banner.svg" width="1280" height="480" alt="${esc(HEADLINE.join(' ') + ' ' + SUBLINE)} A baton passes from a person to an agent and on to another agent; only the current holder carries amber."></picture>
<h1>The firefly baton identity</h1>
<p class="lead">baton tells people and their AI agents who is working on what. Claim a task, a file or a document before you change it, pass it on with a note when you stop, and find every change in the journal. This page holds the mark, the lockups and the console tokens.</p>

<h2>The mark</h2>
<div class="split"><div class="marks">
<figure><img src="logos/baton-symbol-color.svg" width="144" alt="baton mark in color"></figure>
<figure><img src="logos/baton-symbol-color.svg" width="48" alt=""><figcaption>48</figcaption></figure>
<figure><img src="logos/baton-symbol-color.svg" width="32" alt=""><figcaption>32</figcaption></figure>
<figure><img src="logos/baton-symbol-color.svg" width="16" alt=""><figcaption>16</figcaption></figure>
<figure class="tile"><img src="favicon/favicon.svg" width="32" alt="favicon"></figure>
</div><div>
<p>A lowercase b. Its bowl is a running track, a straight back and one round turn. Its stem rises a little above the bowl, so the letter never reads as a D, and the rest of the ascender is the baton: an amber capsule held half a stroke above the stem, because only the runner holding the baton runs. The first b of the wordmark repeats it.</p>
<p class="muted">Smallest size 16 px; the shapes sit on a 6-unit grid, so edges are sharp at 16, 32 and 48 px. Keep one stroke of clear space on every side. Keep the baton amber, upright and apart from the letter; don't rotate, outline or recolor the parts.</p>
</div></div>

<h2>Lockups</h2>
<p>The parent logo is unchanged, then a quiet divider, then baton. Use the compact lockup in the console header.</p>
<div class="grid">${lockupRows}</div>

<h2>Console states</h2>
<p>A claim or a session state never relies on color alone: each has its label, a border style or shape, and an icon. Every pair below passes WCAG 2.2 AA; <a href="contrast.json">contrast.json</a> lists all ${pairs.length}.</p>
<div class="grid">${statePanel('light')}${statePanel('dark')}</div>

<h2>Ledger states</h2>
<p>Handoffs, results, work items, requests and journal entries share two cues, so a reader learns them once. The label and the icon name the state.</p>
<ul class="rules"><li><strong>Hue, the kind of outcome.</strong> Violet waits on a person, slate is in motion, green went well, ochre needs attention, red failed or was turned down, gray has no outcome yet or has ended. Amber stays with the holder.</li><li><strong>Border, the point in its life.</strong> Dashed has not been acted on, solid is live or settled, double is a person’s verdict, dotted closed without an outcome.</li></ul>
<div class="grid">${ledgerPanel('light')}${ledgerPanel('dark')}</div>

<h2>Icons</h2>
<p>The console uses Lucide ${lucideVersion} (ISC license), outline icons on a 24 by 24 grid with a 2 px stroke in the text color. They sit at 16 px in chips and rows and 20 px in navigation, always next to a text label. Each state above has its own; these are the interface icons. Files: <code>icons/&lt;name&gt;.svg</code> and <code>icons/sprite.svg</code>.</p>
<ul class="icons">${Object.entries(tokens.icons.ui).map(([role, n]) => `<li>${icon(n)}<span>${esc(role.replace(/([A-Z])/g, ' $1').toLowerCase())}</span><code>${esc(n)}</code></li>`).join('')}</ul>

<h2>Color</h2>
<p>Charcoal and paper carry the brand. Amber is the baton: the current holder, the primary action and focus on dark. Gold carries amber-family text on light, where amber cannot.</p>
<ul class="swatches">${swatches}</ul>

<h2>Type</h2>
<p>Manrope for everything people read. A monospace face only for paths, branches, fencing tokens and hashes, with tabular numbers for times and counts.</p>
<ul class="type">${typeRows}</ul>

<h2>Files</h2>
<p>SVG lettering is outlined Manrope 500, so no font is needed to show the logos. Rebuild everything from <a href="tokens.json">tokens.json</a> with <code>npm ci --prefix brand/tools</code>, then <code>npm run build --prefix brand/tools</code>. See the <a href="README.md">usage guide</a>, the <a href="NOTICE.md">brand notice</a>, the <a href="OFL.txt">font license</a> and the <a href="icons/LICENSE">icon license</a>.</p>
<footer><span>&copy; 2026 Firefly Software Foundation</span><span>Apache-2.0; trademarks reserved</span></footer>
</main>
</html>
`;
save('index.html', page);

// ---------------------------------------------------------------- contrast report
save('contrast.json', JSON.stringify({standard: tokens.contrast.standard, tokensVersion: tokens.version, checked: pairs.length, lowest: [...pairs].sort((a, b) => a.ratio / a.min - b.ratio / b.min).slice(0, 8), pairs}, null, 2) + '\n');

// ---------------------------------------------------------------- manifest
function files(dir) {
  return readdirSync(dir).flatMap(n => {
    const p = join(dir, n);
    if (n === 'node_modules' || n === '.DS_Store') return [];
    return statSync(p).isDirectory() ? files(p) : [p];
  });
}
const manifest = files(brand).map(p => relative(brand, p)).filter(p => p !== 'assets.json').sort().map(path => {
  const data = readFileSync(resolve(brand, path));
  return {path, sha256: createHash('sha256').update(data).digest('hex'), bytes: data.length};
});
writeFileSync(resolve(brand, 'assets.json'), JSON.stringify({name: tokens.name, version: tokens.version, copyright: tokens.copyright, assets: manifest}, null, 2) + '\n');
const low = [...pairs].sort((a, b) => a.ratio / a.min - b.ratio / b.min)[0];
console.log(`Built ${written.length} files; ${pairs.length} contrast pairs pass WCAG 2.2 AA (lowest: ${low.theme} ${low.what} ${low.ratio}:1, needs ${low.min}).`);
