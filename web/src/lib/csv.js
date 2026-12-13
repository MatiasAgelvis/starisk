// CSV export for the public dataset (IDEAS.md I6).
//
// `dataset.json` is the complete, nested form. CSV is the flat one: one row per
// course/project, arrays joined with "; ", and the star distributions expanded to
// fixed 1–5 columns so a spreadsheet or pandas can read them. Only fields the
// dataset already publishes are read here — nothing from the third-party tier.

const COURSE_COLUMNS = [
  'key',
  'type',
  'title',
  'provider',
  'level',
  'language',
  'coursera',
  'ratings',
  'starisk',
  'spread',
  'reviewsRead',
  'reviewsTotal',
  'lowSample',
  'noReviews',
  'scrapedAt',
  'rating1',
  'rating2',
  'rating3',
  'rating4',
  'rating5',
  'review1',
  'review2',
  'review3',
  'review4',
  'review5',
  'categories',
  'instructors',
];

const PROGRAM_COLUMNS = [
  'key',
  'type',
  'title',
  'provider',
  'url',
  'coursera',
  'ratings',
  'average',
  'scored',
  'total',
  'rating1',
  'rating2',
  'rating3',
  'rating4',
  'rating5',
  'courses',
];

/** RFC 4180 cell: quote when needed, double inner quotes; empty for null. */
export function csvCell(value) {
  if (value === null || value === undefined) return '';
  const text = String(value);
  return /[",\n\r]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

function row(values) {
  return values.map(csvCell).join(',');
}

/**
 * Count at a star value, tolerating `{1: …}` and `{"1.0": …}` keys.
 *
 * `rating_counts` uses integer keys and `review_counts` float-style keys, and the
 * same file can carry both shapes, so neither may be assumed.
 */
function countAt(counts, star) {
  if (!counts) return '';
  const value = counts[star] ?? counts[`${star}.0`];
  return typeof value === 'number' ? value : '';
}

function countsRow(counts) {
  return [1, 2, 3, 4, 5].map((star) => countAt(counts, star));
}

function instructorNames(course) {
  return (course.instructors ?? [])
    .map((person) => person?.name)
    .filter(Boolean)
    .join('; ');
}

export function courseCsvLine(course) {
  return row([
    course.key,
    course.type,
    course.title,
    course.provider,
    course.level,
    course.language,
    course.coursera,
    course.ratings,
    course.starisk,
    course.spread,
    course.reviewsRead,
    course.reviewsTotal,
    course.lowSample === true ? 'true' : '',
    course.noReviews === true ? 'true' : '',
    course.scrapedAt,
    ...countsRow(course.ratingCounts),
    ...countsRow(course.reviewCounts),
    (course.categories ?? []).join('; '),
    instructorNames(course),
  ]);
}

export function coursesToCsv(courses) {
  return [row(COURSE_COLUMNS), ...courses.map(courseCsvLine)].join('\n') + '\n';
}

export function programCsvLine(program) {
  return row([
    program.key,
    program.type,
    program.title,
    program.provider,
    program.url,
    program.coursera,
    program.ratings,
    program.average,
    program.scored,
    program.total,
    ...countsRow(program.ratingCounts),
    (program.courses ?? []).join('; '),
  ]);
}

export function programsToCsv(programs) {
  return [row(PROGRAM_COLUMNS), ...programs.map(programCsvLine)].join('\n') + '\n';
}
