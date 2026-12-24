// Runs after `next build`: the public pages must carry their text in the HTML
// the server sends. A component that calls useSearchParams() above the page
// content, or a page loaded only in the browser, leaves the file with a
// BAILOUT_TO_CLIENT_SIDE_RENDERING marker and no text, and nothing else fails.
//
// /pricing is not here: it is rendered per request, so no file is written.
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const APP = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PAGES = { '/': 'index', '/login': 'login', '/demo': 'demo', '/guest': 'guest' };
const MIN_WORDS = 8;

const textOf = (html) =>
  html
    .replace(/<(script|style|template)\b[\s\S]*?<\/\1>/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();

const failures = [];
for (const [route, file] of Object.entries(PAGES)) {
  const html = readFileSync(path.join(APP, '.next/server/app', `${file}.html`), 'utf8');
  const body = html.slice(html.indexOf('<body'));
  const heading = textOf(body.match(/<h1\b[\s\S]*?<\/h1>/)?.[0] ?? '');
  const words = textOf(body).split(' ').filter(Boolean).length;
  if (!heading) failures.push(`${route}: no <h1> in the server HTML`);
  if (words < MIN_WORDS) failures.push(`${route}: ${words} words of text in the server HTML, expected at least ${MIN_WORDS}`);
  console.log(`server HTML ${route}: h1 "${heading}", ${words} words`);
}

if (failures.length > 0) {
  console.error(`\nPublic pages are missing from the server HTML:\n  ${failures.join('\n  ')}`);
  console.error('Look for useSearchParams() or a browser-only component above the page content.');
  process.exit(1);
}
