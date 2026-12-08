import assert from 'node:assert/strict';
import { test } from 'node:test';

import { isOtherLanguage, languageName } from '../src/lib/language.js';

test('only a known, non-English tag counts as another language', () => {
  assert.equal(isOtherLanguage({ language: 'es' }), true);
  assert.equal(isOtherLanguage({ language: 'en' }), false);
  // Unknown is not "other": the filter must not hide a row for being untagged.
  assert.equal(isOtherLanguage({ language: null }), false);
  assert.equal(isOtherLanguage({}), false);
  assert.equal(isOtherLanguage(null), false);
});

test('names a language in its own script and falls back to the code', () => {
  assert.equal(languageName('es'), 'Español');
  assert.equal(languageName('zh'), '中文');
  assert.equal(languageName('xx'), 'xx');
});
