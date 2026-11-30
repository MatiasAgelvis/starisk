// The product family, kept apart from `courses.js` on purpose.
//
// `groupings.js` is imported by the programs island (`GroupingTable`), so
// anything it touches ships to the browser. `courses.js` imports the whole
// `scores.json`; asking "course or project?" must not drag 3 MB along with it.

/**
 * The family of a product. `type` is optional on records written before Guided
 * Projects existed, so a missing value falls back to the key prefix.
 *
 * @param {string} key
 * @param {{ type?: string }} [course]
 * @returns {'course' | 'project'}
 */
export function typeOf(key, course = {}) {
  if (course.type === 'project' || course.type === 'course') return course.type;
  return key.startsWith('projects/') ? 'project' : 'course';
}
