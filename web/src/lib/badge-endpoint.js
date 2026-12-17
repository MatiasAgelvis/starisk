// Static SVG badge endpoints (IDEAS.md I8).
//
// One prerendered SVG per scored record, under the record's own key:
// `/badge/learn/machine-learning.svg`, `/badge/projects/<slug>.svg`. The stable
// URL follows the score across deploys; `small`/`tiny` remain renderer variants
// for a later grid if the file count ever matters.

import { badgeSvg } from './badge-svg.js';

/** Static params for one key family (`learn` or `projects`). */
export function badgePaths(scores, family) {
  const prefix = `${family}/`;
  return Object.entries(scores)
    .filter(([key, record]) => key.startsWith(prefix) && typeof record.starisk === 'number')
    .map(([key]) => ({ params: { slug: key.slice(prefix.length) } }));
}

/** The SVG response for one record, or a 404 when it has no score. */
export function badgeResponse(record) {
  const svg = record ? badgeSvg(record, { variant: 'pill' }) : null;
  if (!svg) return new Response('Not found', { status: 404 });
  return new Response(svg, {
    headers: {
      'Content-Type': 'image/svg+xml; charset=utf-8',
      'Cache-Control': 'public, max-age=3600',
      'Access-Control-Allow-Origin': '*',
    },
  });
}
