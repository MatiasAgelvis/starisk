// Export the findings charts as standalone SVGs.
//
// The page already renders both charts as inline SVG. This script reads the
// built page, takes the two chart elements, and adds the page CSS, a background
// and the shared star symbol. The result opens outside the site and can be
// converted to PNG by any design tool or by `qlmanage` on macOS.
//
// Run after `npm run build`:
//   node scripts/export-findings.mjs

import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const dist = resolve(here, '../dist');
const page = join(dist, 'findings/index.html');
const outDir = process.argv[2]
  ? resolve(process.cwd(), process.argv[2])
  : resolve(here, '../exports');

if (!existsSync(page)) {
  console.error('[export-findings] run `npm run build` first.');
  process.exit(1);
}

const html = readFileSync(page, 'utf8');
const cssDir = join(dist, '_astro');
const css = readdirSync(cssDir)
  .filter((name) => name.endsWith('.css'))
  .map((name) => readFileSync(join(cssDir, name), 'utf8'))
  .join('\n')
  .replace(/url\(\/_astro\/([^)]+)\)/g, (match, name) => {
    const file = join(cssDir, name);
    if (!existsSync(file)) return match;
    const data = readFileSync(file).toString('base64');
    return `url(data:font/woff2;base64,${data})`;
  });

const star = html.match(/<symbol\b[^>]*\bid="star"[\s\S]*?<\/symbol>/)?.[0] ?? '';

function findChart(prefix) {
  for (const match of html.matchAll(/<svg\b[\s\S]*?<\/svg>/g)) {
    if (match[0].includes(`aria-label="${prefix}`)) return match[0];
  }
  return null;
}

function attr(tag, name) {
  return tag.match(new RegExp(`\\s${name}="([^"]*)"`))?.[1] ?? null;
}

function setAttr(tag, name, value) {
  const pattern = new RegExp(`\\s${name}="[^"]*"`);
  if (pattern.test(tag)) return tag.replace(pattern, ` ${name}="${value}"`);
  return tag.replace(/<svg\b/, `<svg ${name}="${value}"`);
}

function standalone(svg, { starSymbol = false, legend = false } = {}) {
  const open = svg.match(/<svg\b[^>]*>/)?.[0];
  if (!open) throw new Error('chart has no opening <svg> tag');

  // Astro adds bare `data-astro-cid-*` markers for scoped styles. They are valid
  // HTML but invalid XML, and the exported SVG does not need them.
  const clean = svg.replace(/\sdata-astro-[\w-]+/g, '');
  const cleanOpen = clean.match(/<svg\b[^>]*>/)?.[0];
  if (!cleanOpen) throw new Error('chart has no opening <svg> tag after cleaning');

  const viewBox = attr(cleanOpen, 'viewBox') ?? '0 0 720 186';
  const [minX, minY, width, height] = viewBox.split(/\s+/).map(Number);
  const pad = 12;
  const top = pad + (legend ? 30 : 0);
  const box = `${minX - pad} ${minY - top} ${width + pad * 2} ${height + pad + top}`;

  let root = setAttr(cleanOpen, 'xmlns', 'http://www.w3.org/2000/svg');
  root = setAttr(root, 'viewBox', box);
  root = setAttr(root, 'width', width + pad * 2);
  root = setAttr(root, 'height', height + pad + top);
  root = setAttr(root, 'data-theme', 'starisk');

  // The page animation starts bars at scaleY(0). An exported file has no
  // animation clock, so force the final frame. The embedded CSS keeps the font
  // files as data URLs, but the SVG root still needs the family explicitly.
  const style = `<style><![CDATA[${css}\nsvg{font-family:"Inter Variable",ui-sans-serif,system-ui,sans-serif}.bar{animation:none!important}]]></style>`;
  const background = '<rect width="100%" height="100%" fill="#fdfdfc"/>';
  const defs = starSymbol && star ? `<defs>${star}</defs>` : '';
  const key = legend
    ? '<g transform="translate(0,-22)">' +
      '<rect x="0" y="-10" width="14" height="10" rx="2" fill="var(--chart-theirs)"/>' +
      '<text x="20" y="0" class="fill-base-content/60 text-[11px]">Coursera</text>' +
      '<rect x="90" y="-10" width="14" height="10" rx="2" fill="var(--chart-ours)"/>' +
      '<text x="110" y="0" class="fill-base-content/60 text-[11px]">Starisk</text>' +
      '</g>'
    : '';

  return `<?xml version="1.0" encoding="UTF-8"?>\n${clean.replace(cleanOpen, `${root}${style}${background}${defs}${key}`)}`;
}

const charts = [
  ['findings-distribution.svg', findChart('Histogram:'), { starSymbol: true, legend: true }],
  ['findings-scatter.svg', findChart('Scatter of'), {}],
];

mkdirSync(outDir, { recursive: true });

for (const [name, svg, options] of charts) {
  if (!svg) {
    console.error(`[export-findings] chart not found for ${name}`);
    process.exitCode = 1;
    continue;
  }
  const file = join(outDir, name);
  writeFileSync(file, standalone(svg, options), 'utf8');
  console.log(`[export-findings] ${file}`);
}
