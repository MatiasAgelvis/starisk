// The one place the shape of `scores.json` is described.
//
// The file is a union of a dozen literal shapes (scored, no_reviews, error…), and
// TypeScript narrows a *value*, not an index lookup: `scores[key].starisk` stays an
// error even behind a `typeof` check, because the property genuinely does not exist
// on every member of the union. Importing `courses` here re-types the whole file
// once, so pages get a single `Course` shape and the narrowing helpers below.

import scores from '../data/scores.json' with { type: 'json' };
import { typeOf } from './family.js';

/**
 * @typedef {Object} TopReview
 * @property {string} text
 * @property {number} likes
 * @property {number} stars
 * @property {string} [kind]
 */

/**
 * @typedef {Object} Course
 * @property {string} [title]
 * @property {string} [slug]
 * @property {string} [type]
 * @property {string} [provider]
 * @property {string} [description]
 * @property {string} [image]
 * @property {string[]} [categories]
 * @property {{ name: string, page: string }[]} [instructors]
 * @property {number|null} [coursera]
 * @property {number} [starisk]
 * @property {number} [reviews]
 * @property {number} [reviews_total]
 * @property {number} [ratings_total]
 * @property {number} [spread]
 * @property {number} [spread_weighted]
 * @property {Record<string, number>} [rating_counts]
 * @property {Record<string, number>} [review_counts]
 * @property {boolean} [low_sample]
 * @property {string} [source]
 * @property {string} [scrapedAt]
 * @property {string} [level]
 * @property {number} [enrollment]
 * @property {TopReview} [top_review]
 */

/** A course we read reviews from. */
/** @typedef {Course & { starisk: number }} Scored */
/** A course that also has a Coursera headline rating to compare against. */
/** @typedef {Course & { starisk: number, coursera: number }} Rated */

/** @type {Record<string, Course>} */
export const courses = /** @type {any} */ (scores);

// Kept in its own module so a client island can classify a member without
// importing this file (and with it, the whole scores payload).
export { typeOf };

// Corpus-wide facts the layout prints on every page. They are computed here, once,
// because a layout body runs per page: the scan below cost ~2 ms across 7,000
// pages, most of it allocating arrays of 5,000 records and an Intl formatter.
const all = Object.values(courses);

/** The newest `scrapedAt` in the corpus, ISO. */
export const lastCrawl = all.map((record) => record.scrapedAt).filter(Boolean).sort().at(-1);

/** Courses with a score. Guided Projects are scored too but are not courses. */
export const scoredCourseCount = Object.entries(courses).filter(
  ([key, record]) => typeOf(key, record) === 'course' && typeof record.starisk === 'number',
).length;

/** That timestamp as the footer prints it; pinned to UTC so no host shifts it. */
export const lastCrawlLabel = lastCrawl
  ? new Intl.DateTimeFormat('en-GB', {
      day: 'numeric',
      month: 'short',
      year: 'numeric',
      timeZone: 'UTC',
    }).format(new Date(lastCrawl))
  : null;

/** @param {Course} course @returns {course is Scored} */
export function isScored(course) {
  return typeof course.starisk === 'number';
}

/** @param {Course} course @returns {course is Rated} */
export function isRated(course) {
  return typeof course.starisk === 'number' && typeof course.coursera === 'number';
}

// `filter` only narrows through a predicate on the element, and the element is the
// [key, course] pair — so the entry needs its own predicate.
/** @param {[string, Course]} entry @returns {entry is [string, Scored]} */
export function isScoredEntry(entry) {
  return isScored(entry[1]);
}
