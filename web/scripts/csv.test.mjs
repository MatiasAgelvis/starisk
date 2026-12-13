import assert from 'node:assert/strict';
import { test } from 'node:test';

import { coursesToCsv, csvCell, programsToCsv } from '../src/lib/csv.js';

test('quotes only when a cell needs it', () => {
  assert.equal(csvCell('plain'), 'plain');
  assert.equal(csvCell('a,b'), '"a,b"');
  assert.equal(csvCell('say "hi"'), '"say ""hi"""');
  assert.equal(csvCell('two\nlines'), '"two\nlines"');
  assert.equal(csvCell(null), '');
  assert.equal(csvCell(undefined), '');
  assert.equal(csvCell(0), '0');
});

const course = {
  key: 'learn/a',
  type: 'course',
  title: 'A',
  provider: 'P',
  level: 'Beginner',
  language: 'en',
  coursera: 4.5,
  ratings: 10,
  starisk: 3.9,
  spread: 1.2,
  reviewsRead: 20,
  reviewsTotal: 5,
  lowSample: true,
  noReviews: false,
  scrapedAt: '2026-11-25',
  // One shape per file: ratings use integer keys, reviews use float-style.
  ratingCounts: { 1: 1, 5: 9 },
  reviewCounts: { '1.0': 2, '5.0': 18 },
  categories: ['Business', 'Data'],
  instructors: [{ name: 'Ada' }, { name: 'Grace' }],
  // Third-party tier: must never reach the CSV.
  top_review: { text: 'SECRET REVIEW' },
  description: 'SECRET MARKETING',
};

test('one row per course, star counts across both key shapes', () => {
  const [header, first] = coursesToCsv([course]).trimEnd().split('\n');
  const cells = first.split(',');

  assert.equal(header.split(',').length, 27);
  assert.deepEqual(cells, [
    'learn/a',
    'course',
    'A',
    'P',
    'Beginner',
    'en',
    '4.5',
    '10',
    '3.9',
    '1.2',
    '20',
    '5',
    'true', // lowSample
    '', // noReviews false is absent, not zero
    '2026-11-25',
    '1', '', '', '', '9', // rating 1..5
    '2', '', '', '', '18', // review 1..5
    'Business; Data',
    'Ada; Grace',
  ]);
});

test('never carries prose, descriptions or other third-party fields', () => {
  const csv = coursesToCsv([course]);
  assert.ok(!csv.includes('SECRET'));
});

test('a comma in a title is quoted, not a new column', () => {
  const csv = coursesToCsv([{ ...course, title: 'Course, with comma' }]);
  assert.ok(csv.includes('"Course, with comma"'));
});

test('programs join their member keys and keep the pooled counts', () => {
  const program = {
    key: 'specializations/s',
    type: 'specialization',
    title: 'S',
    provider: 'P',
    url: 'https://www.coursera.org/specializations/s',
    coursera: 4.7,
    ratings: 100,
    average: 3.9,
    scored: 1,
    total: 2,
    ratingCounts: { 5: 100 },
    courses: ['learn/a', 'learn/empty'],
  };

  const [header, first] = programsToCsv([program]).trimEnd().split('\n');
  const cells = first.split(',');

  assert.equal(header.split(',').length, 16);
  assert.equal(cells[0], 'specializations/s');
  assert.equal(cells[6], '100');
  assert.equal(cells[7], '3.9');
  assert.equal(cells[8], '1');
  assert.equal(cells[9], '2');
  assert.equal(cells[14], '100'); // rating5
  assert.equal(cells[15], 'learn/a; learn/empty');
});
