// Static SVG badges (IDEAS.md I8).
//
// One self-contained file per scored course. Badges are embedded with <img>, so
// the SVG cannot fetch external fonts or images: only a system font stack and
// inline shapes. The mark is the favicon's three-line asterisk; the verdict
// colours match the site's badges.
//
// Three variants, one per placement:
//   pill  — mark + name + score, for a standalone embed
//   small — mark + score, for next to a link or title
//   tiny  — mark + number, for tight/inline spots

import { verdictOf } from './verdict.js';

const INK = '#111827';
const PAPER = '#f8fafc';
const GOLD = '#fbbf24';
const SANS =
  "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif";

const VERDICT_FILL = {
  inflated: '#b91c1c',
  padded: '#b45309',
  'holds-up': '#15803d',
  unknown: '#4b5563',
};

export function escapeXml(text) {
  return String(text)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
}

/** The favicon mark (a 32-box asterisk), scaled to `size` at (x, y). */
function mark(x, y, size, color) {
  const scale = size / 32;
  return (
    `<g transform="translate(${x} ${y}) scale(${scale})" fill="none" stroke="${color}" ` +
    `stroke-width="3.2" stroke-linecap="round">` +
    '<path d="M16 7.5v17"/><path d="M8.6 11.7l14.8 8.6"/><path d="M23.4 11.7l-14.8 8.6"/></g>'
  );
}

/** A left-ended rounded panel: rounded on the left, square where it meets the score. */
function leftPanel(width, height, radius, fill) {
  return (
    `<path d="M${radius} 0 H${width} V${height} H${radius} ` +
    `A${radius} ${radius} 0 0 1 0 ${height - radius} V${radius} ` +
    `A${radius} ${radius} 0 0 1 ${radius} 0 Z" fill="${fill}"/>`
  );
}

function text(x, y, value, { size = 11.5, weight = 600, fill = INK, anchor = 'start' } = {}) {
  return (
    `<text x="${x}" y="${y}" text-anchor="${anchor}" font-family="${SANS}" ` +
    `font-size="${size}" font-weight="${weight}" fill="${fill}">${escapeXml(value)}</text>`
  );
}

function frame(width, height, radius, label) {
  return (
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" ` +
    `viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeXml(label)}">` +
    `<title>${escapeXml(label)}</title>`
  );
}

function scoreTitle(record, starisk, coursera) {
  const parts = [`Starisk ${starisk.toFixed(1)} out of 5`];
  if (coursera != null) parts.push(`Coursera ${coursera.toFixed(1)}`);
  if (record.title) parts.push(record.title);
  return parts.join(' — ');
}

function border(width, height, radius) {
  return (
    `<rect x="0.5" y="0.5" width="${width - 1}" height="${height - 1}" ` +
    `rx="${radius - 0.5}" fill="none" stroke="#000" stroke-opacity="0.15"/>`
  );
}

/** Mark + name + score: the default embed. */
function pill(record, starisk, coursera, verdict) {
  const height = 28;
  const radius = 6;
  const left = 80;
  const right = 58;
  const width = left + right;
  const fill = VERDICT_FILL[verdict] ?? VERDICT_FILL.unknown;
  return (
    frame(width, height, radius, scoreTitle(record, starisk, coursera)) +
    `<rect width="${width}" height="${height}" rx="${radius}" fill="${fill}"/>` +
    leftPanel(left, height, radius, INK) +
    mark(9, 8.5, 11, GOLD) +
    text(25, 18.2, 'Starisk', { fill: PAPER }) +
    text(left + right / 2, 18.2, `${starisk.toFixed(1)} / 5`, {
      weight: 700,
      fill: '#ffffff',
      anchor: 'middle',
    }) +
    border(width, height, radius) +
    '</svg>'
  );
}

/** Mark + score: name removed for compact spaces. */
function small(record, starisk, coursera, verdict) {
  const height = 24;
  const radius = 5;
  const left = 24;
  const right = 50;
  const width = left + right;
  const fill = VERDICT_FILL[verdict] ?? VERDICT_FILL.unknown;
  return (
    frame(width, height, radius, scoreTitle(record, starisk, coursera)) +
    `<rect width="${width}" height="${height}" rx="${radius}" fill="${fill}"/>` +
    leftPanel(left, height, radius, INK) +
    mark(7, 7, 10, GOLD) +
    text(left + right / 2, 16, `${starisk.toFixed(1)} / 5`, {
      size: 11,
      weight: 700,
      fill: '#ffffff',
      anchor: 'middle',
    }) +
    border(width, height, radius) +
    '</svg>'
  );
}

/** Mark + number only: the smallest form. */
function tiny(record, starisk, coursera, verdict) {
  const height = 24;
  const radius = 5;
  const left = 22;
  const right = 30;
  const width = left + right;
  const fill = VERDICT_FILL[verdict] ?? VERDICT_FILL.unknown;
  return (
    frame(width, height, radius, scoreTitle(record, starisk, coursera)) +
    `<rect width="${width}" height="${height}" rx="${radius}" fill="${fill}"/>` +
    leftPanel(left, height, radius, INK) +
    mark(6.5, 7.5, 9, GOLD) +
    text(left + right / 2, 16, starisk.toFixed(1), {
      size: 11,
      weight: 700,
      fill: '#ffffff',
      anchor: 'middle',
    }) +
    border(width, height, radius) +
    '</svg>'
  );
}

const VARIANTS = { pill, small, tiny };

/**
 * An SVG badge for a scored record, or null when there is no score to show.
 *
 * @param {Record<string, any>} record a course/project record from scores.json
 * @param {{ variant?: 'pill' | 'small' | 'tiny' }} [options]
 */
export function badgeSvg(record, { variant = 'pill' } = {}) {
  if (!record || typeof record.starisk !== 'number') return null;
  const starisk = record.starisk;
  const coursera = typeof record.coursera === 'number' ? record.coursera : null;
  const verdict = verdictOf(coursera, starisk);
  const render = VARIANTS[variant] ?? pill;
  return render(record, starisk, coursera, verdict);
}
