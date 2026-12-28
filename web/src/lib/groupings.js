// Programs are the other cut of the course corpus, alongside teachers.
//
// A program is a many-to-many relationship: one program has many courses, and a
// course can belong to several programs. `groupings.json` is the derived
// `programs` table plus its join array; each `courses` entry is a foreign key
// into `scores.json`.

import { verdictOf } from './verdict.js';
import { typeOf } from './family.js';

const TYPE_LABELS = {
  specialization: 'Specialization',
  'professional-certificate': 'Professional Certificate',
};

export function typeLabel(type) {
  return TYPE_LABELS[type] ?? 'Program';
}

/**
 * Turn the program index into rows the pages can render.
 *
 * The average weights each course by the reviews we actually read, matching the
 * teacher directory. Courses with no written reviews stay in the list but do not
 * pull on the average.
 *
 * The program's own number is Coursera's pooled rating for the bundle, which the
 * pipeline stores on the grouping entry. It is deliberately not a score: a
 * program page has no written reviews of its own — its review widget belongs to
 * whichever course is selected — so nothing here may come from `scores[key]`.
 */
export function buildGroupings(groupings, scores) {
  const programs = [];

  for (const [key, group] of Object.entries(groupings)) {
    const members = (group.courses ?? []).map((courseKey, order) => ({
      key: courseKey,
      // Coursera's own list order, before the score sort below rearranges the rows.
      // The page can offer "Suggested order" without losing the proposed sequence.
      order,
      ...(scores[courseKey] ?? {}),
      // The family is a property of the product, so a bundle that contains a
      // Guided Project says so instead of calling it a course. `typeOf` falls back
      // to the key prefix, which still works for a member we have never crawled.
      type: typeOf(courseKey, scores[courseKey]),
      // A member we have never crawled has no record at all: no title, no
      // provider, no score. Program pages fold those into one counted line
      // instead of drawing rows that read as broken.
      read: Boolean(scores[courseKey]?.title),
    }));
    const courseCount = members.filter((course) => course.type === 'course').length;
    const projectCount = members.length - courseCount;
    const scored = members.filter((course) => typeof course.starisk === 'number');
    const reviews = scored.reduce((total, course) => total + (course.reviews ?? 0), 0);
    // Two different gaps, and only one of them is a crawl away: a member we have
    // never read leaves the set incomplete on our side, while one Coursera shows
    // no written reviews for can never have a score, however long the crawl runs.
    const noReviews = members.filter((course) => course.no_reviews === true).length;
    const unread = members.filter(
      (course) => typeof course.starisk !== 'number' && course.no_reviews !== true,
    ).length;

    // A bundle has no language of its own, so it inherits one when most of its
    // tagged members are written in it. A mixed bundle with an English title stays
    // English, and a set where nothing is tagged stays unknown — the directory
    // never hides a row on a guess.
    const tally = new Map();
    for (const course of members) {
      if (course.language) tally.set(course.language, (tally.get(course.language) ?? 0) + 1);
    }
    const tagged = [...tally.values()].reduce((total, count) => total + count, 0);
    const foreign = [...tally].find(([code, count]) => code !== 'en' && count * 2 > tagged);
    const language = tagged === 0 ? null : (foreign?.[0] ?? 'en');

    // The teaching team is inherited, like the average: a program has no roster of
    // its own, so this is the union over its courses, deduped by profile page.
    const people = new Map();
    for (const course of members) {
      for (const person of course.instructors ?? []) {
        const page = person.page ?? person.slug ?? person.name;
        if (page && !people.has(page)) people.set(page, { name: person.name ?? page, page });
      }
    }

    // How the courses inside the bundle individually landed: one line that answers
    // "does the bundle hold up" without reading every row.
    const verdicts = { 'holds-up': 0, padded: 0, inflated: 0 };
    for (const course of scored) {
      const verdict = verdictOf(course.coursera, course.starisk);
      if (verdict in verdicts) verdicts[verdict] += 1;
    }

    let average = null;
    if (scored.length > 0) {
      average =
        reviews > 0
          ? scored.reduce(
              (total, course) => total + course.starisk * (course.reviews ?? 0),
              0,
            ) / reviews
          : scored.reduce((total, course) => total + course.starisk, 0) / scored.length;
    }

    programs.push({
      key,
      title: group.title ?? key,
      type: group.type ?? 'specialization',
      provider: group.provider ?? null,
      description: group.description ?? null,
      url: group.url ?? `https://www.coursera.org/${key}`,
      // The program page's own mark when there is a record; otherwise any member
      // course's, which is the same provider's logo. Programs have no image of
      // their own, so this is what a directory row can draw.
      image: scores[key]?.image ?? members.find((course) => course.image)?.image ?? null,
      courses: members.sort(
        (a, b) =>
          (b.starisk ?? -1) - (a.starisk ?? -1) ||
          (a.title ?? a.key).localeCompare(b.title ?? b.key),
      ),
      scored: scored.length,
      total: members.length,
      courseCount,
      projectCount,
      // Every member scored: the bundle average covers the same members Coursera's
      // pooled rating does, so this is the only case the two are compared.
      complete: members.length > 0 && scored.length === members.length,
      // Every member read: scored, or read with no written reviews. A set whose
      // only gap is unreviewed courses has nothing left for a crawl to fix.
      read: members.length > 0 && unread === 0,
      reviews,
      average,
      noReviews,
      unread,
      language,
      instructors: [...people.values()],
      verdicts,
      ratingCounts: group.rating_counts ?? null,
      low: scored.length ? Math.min(...scored.map((course) => course.starisk)) : null,
      high: scored.length ? Math.max(...scored.map((course) => course.starisk)) : null,
      coursera: typeof group.coursera === 'number' ? group.coursera : null,
      ratings: typeof group.ratings_total === 'number' ? group.ratings_total : null,
    });
  }

  return programs.sort(
    (a, b) =>
      (b.average ?? -1) - (a.average ?? -1) ||
      b.scored - a.scored ||
      a.title.localeCompare(b.title),
  );
}

/**
 * The other direction: which programs contain each course.
 *
 * Built once at build time and passed to the course page, so the relationship is
 * navigable both ways without shipping `groupings.json` to the browser. A course
 * already knows which bundle it is, so the link goes to that program's own page.
 */
export function buildMemberships(groupings, scores) {
  const byCourse = new Map();

  for (const program of buildGroupings(groupings, scores)) {
    for (const course of program.courses) {
      const memberships = byCourse.get(course.key) ?? [];
      memberships.push({ key: program.key, title: program.title, type: program.type });
      byCourse.set(course.key, memberships);
    }
  }

  return byCourse;
}

/**
 * What a program's members are called.
 *
 * Most bundles are all courses. A few are all Guided Projects, and some mix the
 * two; calling a project a course in the copy is the one thing this page cannot
 * afford, so the mixed case uses "members". `plural=false` gives the singular.
 */
export function memberNoun(program, plural = true) {
  const projects = program.projectCount ?? 0;
  const courses = program.courseCount ?? 0;
  const noun = projects === 0 ? 'course' : courses === 0 ? 'project' : 'member';
  return plural ? `${noun}s` : noun;
}

/**
 * The lookup island's program payload: only the fields a result card and a
 * suggestion row draw. Keyed by program key, like the course lookup.
 */
export function buildProgramLookup(groupings, scores) {
  return Object.fromEntries(
    buildGroupings(groupings, scores).map((program) => [
      program.key,
      {
        key: program.key,
        title: program.title,
        type: program.type,
        label: typeLabel(program.type),
        provider: program.provider,
        total: program.total,
        scored: program.scored,
        courseCount: program.courseCount,
        projectCount: program.projectCount,
        noun: memberNoun(program),
        average: program.average,
        reviews: program.reviews,
      },
    ]),
  );
}
