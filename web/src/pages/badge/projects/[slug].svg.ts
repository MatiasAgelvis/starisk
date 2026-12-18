import type { APIRoute } from 'astro';
import scores from '../../../data/scores.json';
import { badgePaths, badgeResponse } from '../../../lib/badge-endpoint.js';

export function getStaticPaths() {
  return badgePaths(scores, 'projects');
}

export const GET: APIRoute = ({ params }) => badgeResponse(scores[`projects/${params.slug}`]);
