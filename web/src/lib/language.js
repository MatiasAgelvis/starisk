// The language tag `pipeline/starisk/language.py` writes, and what the site does
// with it.
//
// A tag is a claim, so the site only hides what it positively knows: a record with
// no `language` is *unknown*, not English, and stays visible. Nothing here guesses.

/** Language names in their own script, so a page can name itself. */
const NAMES = {
  ar: 'العربية',
  de: 'Deutsch',
  el: 'Ελληνικά',
  en: 'English',
  es: 'Español',
  fr: 'Français',
  he: 'עברית',
  hi: 'हिन्दी',
  hu: 'Magyar',
  id: 'Bahasa Indonesia',
  it: 'Italiano',
  ja: '日本語',
  ko: '한국어',
  nl: 'Nederlands',
  pl: 'Polski',
  pt: 'Português',
  ru: 'Русский',
  th: 'ไทย',
  tr: 'Türkçe',
  uk: 'Українська',
  vi: 'Tiếng Việt',
  zh: '中文',
};

/** Is this row positively in another language? Untagged rows are not. */
export function isOtherLanguage(row) {
  return Boolean(row && row.language && row.language !== 'en');
}

/** The language's own name; an unknown code stands on its own. */
export function languageName(code) {
  return NAMES[code] ?? code;
}
