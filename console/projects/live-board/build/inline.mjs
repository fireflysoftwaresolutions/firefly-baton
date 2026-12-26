#!/usr/bin/env node
// Turns the live board's Angular build into the one self-contained file the MCP App resource serves
// (contracts/mcp-app.md): the script and the stylesheet inlined, the font inlined as data, nothing else left beside
// index.html, and the licenses of what it inlines carried in the file (the bundled packages, the Lucide icons, the
// Manrope font). Refuses a build that split into chunks (a lazy import), that has no license list (a build without
// the production configuration), or that is over the 250 KB gzipped budget.
//
//   node projects/live-board/build/inline.mjs [dist/live-board/mcp-app]
import {existsSync, readFileSync, readdirSync, rmSync, statSync, writeFileSync} from 'node:fs';
import {dirname, join, relative, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {gzipSync} from 'node:zlib';

const BUDGET_GZIP_BYTES = 250 * 1024;
const directory = resolve(process.argv[2] ?? 'dist/live-board/mcp-app');
const indexPath = join(directory, 'index.html');

function fail(message) {
  console.error(`live board: ${message}`);
  process.exit(1);
}

if (!existsSync(indexPath)) fail(`no ${relative(process.cwd(), indexPath)}; run ng build live-board first`);

const files = (folder) =>
  readdirSync(folder).flatMap((name) => {
    const path = join(folder, name);
    return statSync(path).isDirectory() ? files(path) : [path];
  });

const used = new Set([indexPath]);
const read = (reference) => {
  const path = resolve(directory, reference.replace(/^\.?\//, ''));
  if (!path.startsWith(directory) || !existsSync(path)) fail(`the page refers to ${reference}, which the build did not write`);
  used.add(path);
  return path;
};

const MIME = {'.woff2': 'font/woff2', '.woff': 'font/woff', '.svg': 'image/svg+xml', '.png': 'image/png'};
const dataUrl = (path) => {
  const type = MIME[path.slice(path.lastIndexOf('.'))];
  if (!type) fail(`cannot inline ${relative(directory, path)}: unknown kind`);
  return `data:${type};base64,${readFileSync(path).toString('base64')}`;
};

// A script or style element ends at the first "</script" or "</style" in its text: escape those.
const safe = (text, tag) => text.replace(new RegExp(`</(${tag})`, 'gi'), '<\\/$1');
const noMaps = (text) => text.replace(/\n?\/[/*]# sourceMappingURL=\S+?( \*\/)?\s*$/gm, '');

let html = readFileSync(indexPath, 'utf8');
if (/<script(?![^>]*\bsrc=)[^>]*>[\s\S]*?<\/script>/i.test(html) && html.includes('data-inlined')) fail('index.html is already inlined; build again');

html = html.replace(/<link rel="modulepreload"[^>]*>/g, () => fail('the build split into chunks (a lazy import?); the board must be one script'));
html = html.replace(/<link rel="stylesheet" href="([^"]+)"[^>]*>/g, (_, href) => {
  const path = read(href);
  const css = readFileSync(path, 'utf8').replace(/url\((['"]?)([^)'"]+)\1\)/g, (match, _quote, url) => (/^(data:|#)/.test(url) ? match : `url(${dataUrl(read(url))})`));
  return `<style data-inlined>${safe(noMaps(css), 'style')}</style>`;
});
html = html.replace(/<script src="([^"]+)" type="module"[^>]*><\/script>/g, (_, src) => `<script type="module" data-inlined>${safe(noMaps(readFileSync(read(src), 'utf8')), 'script')}</script>`);

if (/<(script|link)\b[^>]*\b(src|href)=/i.test(html)) fail('the page still loads a file; everything must be inline');

const extra = files(directory).filter((path) => !used.has(path) && !path.endsWith('.map'));
if (extra.some((path) => /\.(m?js)$/.test(path))) fail(`the build wrote scripts the page does not load: ${extra.map((path) => relative(directory, path)).join(', ')}`);

// The licenses travel with the code: the packages the build bundled (Angular's license extraction), the icons
// drawn from Lucide's set, and the font. A plain-text block the browser neither runs nor shows.
const repository = fileURLToPath(new URL('../../../../', import.meta.url));
const packages = join(dirname(directory), '3rdpartylicenses.txt');
if (!existsSync(packages)) fail(`no ${relative(process.cwd(), packages)}: build with the production configuration, which lists the bundled packages' licenses`);
const notices = [
  ['The packages bundled in this file (MIT, Apache-2.0 and others, as their authors publish them)', readFileSync(packages, 'utf8')],
  ['Lucide icons (brand/icons/LICENSE)', readFileSync(join(repository, 'brand', 'icons', 'LICENSE'), 'utf8')],
  ['Manrope font (brand/OFL.txt)', readFileSync(join(repository, 'brand', 'OFL.txt'), 'utf8')],
];
const licenses = notices.map(([title, text]) => `===== ${title} =====\n\n${text.trim()}\n`).join('\n');
// The last </body> is the document's: the inlined script before it may hold the same characters in a string.
const end = html.lastIndexOf('</body>');
if (end < 0) fail('index.html has no </body>');
html = `${html.slice(0, end)}<script type="text/plain" id="third-party-licenses">\nThe baton live board inlines third-party code, icons and a font. Their licenses follow.\n\n${safe(licenses, 'script')}</script>\n${html.slice(end)}`;
for (const marker of ['id="third-party-licenses"', 'Package: @angular/core', 'ISC License', 'Lucide Icons and Contributors', 'SIL Open Font License']) {
  if (!html.includes(marker)) fail(`the license block lacks "${marker}"`);
}

writeFileSync(indexPath, html);
for (const path of files(directory)) if (path !== indexPath) rmSync(path);
for (const name of readdirSync(directory)) if (statSync(join(directory, name)).isDirectory()) rmSync(join(directory, name), {recursive: true});

const size = gzipSync(html).length;
if (size > BUDGET_GZIP_BYTES) fail(`index.html is ${(size / 1024).toFixed(1)} KB gzipped, over the ${BUDGET_GZIP_BYTES / 1024} KB budget`);
console.log(`live board: ${relative(process.cwd(), indexPath)}, ${(html.length / 1024).toFixed(1)} KB, ${(size / 1024).toFixed(1)} KB gzipped (budget 250 KB)`);
