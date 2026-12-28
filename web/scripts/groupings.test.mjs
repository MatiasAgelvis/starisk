import assert from 'node:assert/strict';
import { test } from 'node:test';

import { buildGroupings, buildMemberships, buildProgramLookup, memberNoun, typeLabel } from '../src/lib/groupings.js';

const groupings = {
  'specializations/a': {
    key: 'specializations/a',
    type: 'specialization',
    title: 'Program A',
    provider: 'Test U',
    coursera: 4.2,
    ratings_total: 1000,
    courses: ['learn/one', 'learn/two', 'learn/missing'],
  },
  'professional-certificates/b': {
    key: 'professional-certificates/b',
    type: 'professional-certificate',
    title: 'Program B',
    courses: ['learn/three'],
  },
};

const scores = {
  'learn/one': { starisk: 4.0, reviews: 10, title: 'One' },
  'learn/two': { starisk: 2.0, reviews: 30, title: 'Two' },
  'learn/three': { starisk: 5.0, reviews: 0, title: 'Three' },
};

test('the lookup payload keeps only what the island draws', () => {
  const lookup = buildProgramLookup(groupings, scores);
  const program = lookup['specializations/a'];

  assert.equal(program.title, 'Program A');
  assert.equal(program.label, 'Specialization');
  assert.equal(program.provider, 'Test U');
  assert.equal(program.average, 2.5);
  assert.equal(program.scored, 2);
  assert.equal(program.total, 3);
  assert.equal(program.reviews, 40);
  assert.equal(program.noun, 'courses');
  assert.equal(program.courseCount, 3);
  assert.equal(program.projectCount, 0);
});

test('carries the scraped program description for the detail page', () => {
  const [program] = buildGroupings(
    {
      'specializations/a': {
        title: 'Program A',
        description: 'Offered by Test U. Learn things.',
        courses: ['learn/one'],
      },
    },
    scores,
  );

  assert.equal(program.description, 'Offered by Test U. Learn things.');
});

test('a program without a description stays null', () => {
  const [program] = buildGroupings(
    { 'specializations/a': { title: 'Program A', courses: ['learn/one'] } },
    scores,
  );

  assert.equal(program.description, null);
});

test('names each member’s family and counts them', () => {
  const [program] = buildGroupings(
    {
      'specializations/mixed': {
        title: 'Mixed',
        courses: ['learn/a', 'projects/p', 'projects/q'],
      },
    },
    {
      'learn/a': { title: 'A', starisk: 4.0 },
      'projects/p': { title: 'P', starisk: 4.5, type: 'project' },
    },
  );

  assert.equal(program.courseCount, 1);
  assert.equal(program.projectCount, 2);
  assert.equal(program.courses.find((course) => course.key === 'projects/q').type, 'project');
  assert.equal(memberNoun(program), 'members');
  assert.equal(memberNoun(program, false), 'member');
});

test('calls an all-project bundle projects', () => {
  const [program] = buildGroupings(
    { 'professional-certificates/p': { title: 'P', courses: ['projects/a', 'projects/b'] } },
    {},
  );

  assert.equal(program.courseCount, 0);
  assert.equal(program.projectCount, 2);
  assert.equal(memberNoun(program), 'projects');
});

test('calls an all-course bundle courses', () => {
  const [program] = buildGroupings(
    { 'specializations/c': { title: 'C', courses: ['learn/a'] } },
    {},
  );

  assert.equal(memberNoun(program), 'courses');
  assert.equal(memberNoun(program, false), 'course');
});

test('maps each course to the programs that contain it', () => {
  const memberships = buildMemberships(groupings, scores);

  assert.deepEqual(memberships.get('learn/one'), [
    { key: 'specializations/a', title: 'Program A', type: 'specialization' },
  ]);
  assert.deepEqual(memberships.get('learn/three'), [
    {
      key: 'professional-certificates/b',
      title: 'Program B',
      type: 'professional-certificate',
    },
  ]);
  assert.equal(memberships.has('learn/nope'), false);
});

test('inherits the teaching team from its courses, deduped', () => {
  const [program] = buildGroupings(
    { 'specializations/a': { title: 'A', courses: ['learn/one', 'learn/two'] } },
    {
      'learn/one': { starisk: 4, instructors: [{ name: 'Ada', page: 'ada' }] },
      'learn/two': {
        starisk: 3,
        instructors: [
          { name: 'Ada', page: 'ada' },
          { name: 'Alan', page: 'alan' },
        ],
      },
    },
  );

  assert.deepEqual(program.instructors, [
    { name: 'Ada', page: 'ada' },
    { name: 'Alan', page: 'alan' },
  ]);
});

test('separates never-read courses from ones with no written reviews', () => {
  const [program] = buildGroupings(
    {
      'specializations/a': {
        title: 'A',
        courses: ['learn/one', 'learn/empty', 'learn/missing'],
      },
    },
    {
      'learn/one': { starisk: 4, reviews: 10 },
      'learn/empty': { no_reviews: true, reviews: 0 },
    },
  );

  assert.equal(program.scored, 1);
  assert.equal(program.noReviews, 1);
  assert.equal(program.unread, 1);
  assert.equal(program.read, false);
  assert.equal(program.complete, false);
});

test('a set with every member read is fully read even when one has no reviews', () => {
  const [program] = buildGroupings(
    {
      'specializations/a': {
        title: 'A',
        courses: ['learn/one', 'learn/empty'],
      },
    },
    {
      'learn/one': { starisk: 4, reviews: 10 },
      'learn/empty': { no_reviews: true, reviews: 0 },
    },
  );

  assert.equal(program.read, true);
  assert.equal(program.unread, 0);
  assert.equal(program.noReviews, 1);
  // Fully read still does not make it comparable: one member has no score.
  assert.equal(program.complete, false);
});

test('counts how the courses inside the bundle landed', () => {
  const [program] = buildGroupings(
    {
      'specializations/a': {
        title: 'A',
        courses: ['learn/inflated', 'learn/padded', 'learn/held'],
      },
    },
    {
      'learn/inflated': { starisk: 3.0, coursera: 4.8 },
      'learn/padded': { starisk: 3.5, coursera: 4.2 },
      'learn/held': { starisk: 4.5, coursera: 4.6 },
    },
  );

  assert.deepEqual(program.verdicts, { 'holds-up': 1, padded: 1, inflated: 1 });
});

test('carries the bundle rating distribution', () => {
  const [program] = buildGroupings(
    {
      'specializations/a': {
        title: 'A',
        courses: ['learn/one'],
        rating_counts: { '1': 1, '5': 9 },
        ratings_total: 10,
      },
    },
    { 'learn/one': { starisk: 4 } },
  );

  assert.deepEqual(program.ratingCounts, { '1': 1, '5': 9 });
  assert.equal(program.ratings, 10);
});

test('a course can belong to more than one program', () => {
  const memberships = buildMemberships(
    {
      'specializations/a': { title: 'A', courses: ['learn/two'] },
      'specializations/b': { title: 'B', courses: ['learn/two'] },
    },
    scores,
  );

  assert.deepEqual(
    memberships.get('learn/two').map((program) => program.key),
    ['specializations/a', 'specializations/b'],
  );
});

test('takes the provider mark from the program record or a member course', () => {
  const [withRecord] = buildGroupings(
    { 'specializations/a': { title: 'A', courses: ['learn/one'] } },
    { ...scores, 'specializations/a': { starisk: 3.5, image: '/logos/tile/a.png' } },
  );
  const [fromCourse] = buildGroupings(
    { 'specializations/a': { title: 'A', courses: ['learn/one'] } },
    { 'learn/one': { starisk: 4, image: '/logos/tile/provider.png' } },
  );

  assert.equal(withRecord.image, '/logos/tile/a.png');
  assert.equal(fromCourse.image, '/logos/tile/provider.png');
});

test('a program with no scores still appears in the lookup', () => {
  const lookup = buildProgramLookup(
    {
      'professional-certificates/empty': {
        key: 'professional-certificates/empty',
        type: 'professional-certificate',
        title: 'Empty Program',
        courses: ['learn/missing'],
      },
    },
    {},
  );

  assert.equal(lookup['professional-certificates/empty'].average, null);
  assert.equal(lookup['professional-certificates/empty'].scored, 0);
  assert.equal(lookup['professional-certificates/empty'].total, 1);
});

test('weights the average by reviews read', () => {
  const program = buildGroupings(groupings, scores).find(
    (row) => row.key === 'specializations/a',
  );

  // (4*10 + 2*30) / 40 = 2.5, not the plain mean of 3.0.
  assert.equal(program.key, 'specializations/a');
  assert.equal(program.average, 2.5);
  assert.equal(program.low, 2.0);
  assert.equal(program.high, 4.0);
  assert.equal(program.scored, 2);
  assert.equal(program.total, 3);
  assert.equal(program.complete, false);
  assert.equal(program.read, false);
  assert.equal(program.reviews, 40);
  assert.equal(program.coursera, 4.2);
  assert.equal(program.ratings, 1000);
  // A program is never scored from its page's review widget.
  assert.equal(program.programRating, undefined);
});

test('a score stored under a program key is ignored', () => {
  const [program] = buildGroupings(
    { 'specializations/a': { title: 'A', courses: ['learn/one'] } },
    {
      'learn/one': { starisk: 4.0, reviews: 10 },
      'specializations/a': { starisk: 1.2, coursera: 4.9, reviews: 20 },
    },
  );

  assert.equal(program.average, 4.0);
  assert.equal(program.coursera, null);
  assert.equal(program.reviews, 10);
});

test('falls back to the plain mean when no course has reviews', () => {
  const [program] = buildGroupings(groupings, scores).filter(
    (row) => row.key === 'professional-certificates/b',
  );

  assert.equal(program.average, 5.0);
  assert.equal(program.scored, 1);
  assert.equal(program.read, true);
  assert.equal(program.complete, true);
  assert.equal(program.coursera, null);
});

test('keeps unscored and missing courses in the list', () => {
  const program = buildGroupings(groupings, scores).find(
    (row) => row.key === 'specializations/a',
  );
  const keys = program.courses.map((course) => course.key);

  assert.deepEqual(keys, ['learn/one', 'learn/two', 'learn/missing']);
  assert.equal(program.courses[2].starisk, undefined);
});

test('remembers Coursera order after sorting members by score', () => {
  const [program] = buildGroupings(
    {
      'specializations/o': {
        title: 'O',
        courses: ['learn/low', 'learn/high', 'learn/mid'],
      },
    },
    {
      'learn/low': { starisk: 2.0, reviews: 10, title: 'Low' },
      'learn/high': { starisk: 5.0, reviews: 10, title: 'High' },
      'learn/mid': { starisk: 3.0, reviews: 10, title: 'Mid' },
    },
  );

  // The rows are sorted by score, but each keeps its place in the original
  // sequence so the page can offer a "Program order" sort.
  assert.deepEqual(
    program.courses.map((course) => [course.key, course.order]),
    [
      ['learn/high', 1],
      ['learn/mid', 2],
      ['learn/low', 0],
    ],
  );
});

test('marks a never-crawled member so the page can fold it', () => {
  const program = buildGroupings(groupings, scores).find(
    (row) => row.key === 'specializations/a',
  );
  const byKey = new Map(program.courses.map((course) => [course.key, course]));

  assert.equal(byKey.get('learn/one').read, true);
  assert.equal(byKey.get('learn/missing').read, false);
  // Folding and the summary line must agree on how many are missing.
  assert.equal(program.courses.filter((course) => !course.read).length, program.unread);
});

test('sorts scored programs first and labels both program types', () => {
  const programs = buildGroupings(groupings, scores);

  assert.deepEqual(
    programs.map((program) => program.key),
    ['professional-certificates/b', 'specializations/a'],
  );
  assert.equal(typeLabel('specialization'), 'Specialization');
  assert.equal(typeLabel('professional-certificate'), 'Professional Certificate');
});

test('a program with no scored courses has no average', () => {
  const [program] = buildGroupings(
    { 'specializations/empty': { title: 'Empty', courses: ['learn/missing'] } },
    {},
  );

  assert.equal(program.average, null);
  assert.equal(program.scored, 0);
  assert.equal(program.total, 1);
  assert.equal(program.complete, false);
  assert.equal(program.read, false);
});

test('a program inherits the language most of its tagged members are written in', () => {
  const catalog = {
    'specializations/es': {
      key: 'specializations/es',
      title: 'Programa',
      courses: ['learn/a', 'learn/b', 'learn/c'],
    },
    'specializations/mixed': {
      key: 'specializations/mixed',
      title: 'Mixed',
      courses: ['learn/a', 'learn/en1', 'learn/en2'],
    },
    'specializations/none': {
      key: 'specializations/none',
      title: 'Untagged',
      courses: ['learn/u1', 'learn/u2'],
    },
  };
  const records = {
    'learn/a': { title: 'A', language: 'es' },
    'learn/b': { title: 'B', language: 'es' },
    'learn/c': { title: 'C', language: 'es' },
    'learn/en1': { title: 'E1', language: 'en' },
    'learn/en2': { title: 'E2', language: 'en' },
    'learn/u1': { title: 'U1' },
    'learn/u2': { title: 'U2' },
  };

  const byKey = Object.fromEntries(buildGroupings(catalog, records).map((p) => [p.key, p]));

  assert.equal(byKey['specializations/es'].language, 'es');
  // One Spanish member out of three is not a Spanish program.
  assert.equal(byKey['specializations/mixed'].language, 'en');
  // Nothing tagged is unknown, not English: the directory must not hide on a guess.
  assert.equal(byKey['specializations/none'].language, null);
});
