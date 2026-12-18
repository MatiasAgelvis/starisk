import assert from 'node:assert/strict';
import { test } from 'node:test';

import { badgeSvg } from '../src/lib/badge-svg.js';
import { badgePaths, badgeResponse } from '../src/lib/badge-endpoint.js';

const record = {
  title: 'Course <A> & "B"',
  starisk: 3.3,
  coursera: 4.9,
};

test('no score, no badge', () => {
  assert.equal(badgeSvg({ title: 'x' }), null);
});

test('renders the score and escapes the title', () => {
  const svg = badgeSvg(record);
  assert.ok(svg.startsWith('<svg'));
  assert.ok(svg.includes('3.3 / 5'));
  assert.ok(svg.includes('Course &lt;A&gt; &amp; &quot;B&quot;'));
  assert.ok(!svg.includes('<A>'));
});

test('verdict colour follows the gap', () => {
  const inflated = badgeSvg(record, { variant: 'pill' });
  const holds = badgeSvg({ ...record, starisk: 4.7, coursera: 4.8 }, { variant: 'pill' });
  assert.ok(inflated.includes('#b91c1c'));
  assert.ok(holds.includes('#15803d'));
});

test('every variant renders without a Coursera number', () => {
  const noCoursera = { title: 'Only starisk', starisk: 4.2 };
  for (const variant of ['pill', 'small', 'tiny']) {
    const svg = badgeSvg(noCoursera, { variant });
    assert.ok(svg.includes('4.2'));
  }
});

test('badge paths cover only scored records in the family', () => {
  const paths = badgePaths(
    {
      'learn/a': { starisk: 4.1 },
      'learn/unscored': { title: 'No score' },
      'projects/p': { starisk: 3.2 },
    },
    'learn',
  );
  assert.deepEqual(paths, [{ params: { slug: 'a' } }]);
});

test('a badge response is an SVG, or 404 without a score', () => {
  const ok = badgeResponse({ title: 'A', starisk: 3.3, coursera: 4.9 });
  assert.equal(ok.status, 200);
  assert.equal(ok.headers.get('content-type'), 'image/svg+xml; charset=utf-8');
  assert.equal(ok.headers.get('cache-control'), 'public, max-age=3600');
  assert.equal(badgeResponse({ title: 'A' }).status, 404);
});
