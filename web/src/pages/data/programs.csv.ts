import type { APIRoute } from 'astro';
import scores from '../../data/scores.json';
import groupings from '../../data/groupings.json';
import { buildDataset } from '../../lib/dataset.js';
import { programsToCsv } from '../../lib/csv.js';

// Programs are a different shape (members, pooled rating, derived average), so
// they get their own CSV rather than a type column with half-empty fields.
export const GET: APIRoute = () => {
  const dataset = buildDataset(scores, groupings, new Date().toISOString());
  return new Response(`\uFEFF${programsToCsv(dataset.programs)}`, {
    headers: {
      'Content-Type': 'text/csv; charset=utf-8',
      'Content-Disposition': 'attachment; filename="starisk-programs.csv"',
      'Access-Control-Allow-Origin': '*',
    },
  });
};
