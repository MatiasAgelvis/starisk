import type { APIRoute } from 'astro';
import scores from '../../data/scores.json';
import groupings from '../../data/groupings.json';
import { buildDataset } from '../../lib/dataset.js';
import { coursesToCsv } from '../../lib/csv.js';

// The flat companion to /data/dataset.json (IDEAS.md I6): one row per course or
// Guided Project. `/data/*` already sets CORS and a short cache in the host
// headers; the BOM makes Excel read the UTF-8 titles correctly.
export const GET: APIRoute = () => {
  const dataset = buildDataset(scores, groupings, new Date().toISOString());
  return new Response(`\uFEFF${coursesToCsv(dataset.courses)}`, {
    headers: {
      'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename="starisk-courses.csv"',
      'Access-Control-Allow-Origin': '*',
    },
  });
};
