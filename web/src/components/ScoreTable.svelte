<script>
  import { untrack } from 'svelte';
  import Stars from './Stars.svelte';
  import logoTones from '../data/logo-tones.json';
  import { logoTile } from '../lib/logos.js';
  import { verdictOf, VERDICT } from '../lib/verdict.js';
  import { CELLS, TOO_FEW, cellOf } from '../lib/contested.js';
  import { ariaSortFor, compareValues, paginate, toggleSort } from '../lib/table.js';
  import { isOtherLanguage } from '../lib/language.js';

  let {
    rows = [],
    pageSize = 25,
    showFilters = true,
    showCoTeachers = false,
    compact = false,
    defaultSortKey = 'inflation',
    defaultSortDir = 'desc',
    // What this table lists. Guided Projects reuse the same table, and copy that
    // calls them courses would be wrong on every filter.
    noun = 'course',
    // A program can contain both families. Naming the project rows keeps a
    // two-hour product from reading as a course; off elsewhere, where every row
    // is the same thing.
    showType = false,
    // Program pages get an Order column for Coursera's proposed sequence, sortable by
    // clicking the header; they also open on it.
    showOrder = false,
    // The browse tables open on the English corpus: a few hundred rows in another
    // script read as artifacts among five thousand English ones. Never silent —
    // the count is in the label, the toggle is one click, and a text query ignores
    // the gate so a name someone types is always findable. The Guided Projects
    // listing keeps everything visible; there the tail is too small to matter.
    excludeOtherLanguages = false,
  } = $props();

  let query = $state('');
  let verdict = $state('all');
  let spread = $state('all');
  let topic = $state('all');
  // A ranking whose second row has one review is noise, so tiny samples are
  // hidden by default — but the count below always says how many are hidden, and
  // the toggle is one click away. Never hide them silently.
  let hideLow = $state(true);
  let includeOther = $state(untrack(() => !excludeOtherLanguages));
  // Props are read once at mount (untrack says so explicitly): from then on
  // the table owns the sort order.
  let sortKey = $state(untrack(() => defaultSortKey));
  let sortDir = $state(untrack(() => defaultSortDir));
  let page = $state(1);

  const VERDICTS = [
    { id: 'all', label: 'Any' },
    { id: 'inflated', label: 'Inflated' },
    { id: 'padded', label: 'Padded' },
    { id: 'holds-up', label: 'Holds up' },
  ];

  const COLUMNS = [
    { key: 'title', label: 'Course', align: 'text-left', width: 'w-[72%] sm:w-[56%]' },
    { key: 'coursera', label: 'Coursera', align: 'text-right', width: 'w-[14%]', hide: true },
    { key: 'starisk', label: 'Starisk', align: 'text-right', width: 'w-[28%] sm:w-[18%] md:w-[14%]' },
    {
      key: 'verdict',
      label: 'Gap',
      align: 'text-left',
      width: 'w-[26%] md:w-[16%]',
      sortKey: 'inflation',
      // "Consensus good" needs more room than a phone gives a fourth column, so it
      // moves under the title there and returns as a column from md.
      hideSmall: true,
    },
  ];

  // Every sort the dropdown offers. Column headers are shortcuts into the same
  // keys, so the select always shows the current order. "Most rated" uses the
  // Coursera population, not our ~20-review sample.
  const SORTS = [
    { value: 'starisk:desc', label: 'Score: high → low' },
    { value: 'starisk:asc', label: 'Score: low → high' },
    { value: 'coursera:desc', label: 'Coursera: high → low' },
    { value: 'coursera:asc', label: 'Coursera: low → high' },
    { value: 'inflation:desc', label: 'Gap: biggest first' },
    { value: 'inflation:asc', label: 'Gap: smallest first' },
    { value: 'ratings:desc', label: 'Most rated' },
    { value: 'spread:desc', label: 'Most contested' },
    { value: 'added:desc', label: 'Recently added' },
    { value: 'title:asc', label: 'Title: A → Z' },
    { value: 'title:desc', label: 'Title: Z → A' },
  ];

  const sortKeyOf = (column) => column.sortKey ?? column.key;

  // Topics kept visible before the fold on a phone. The selected one is never
  // folded, so an active filter cannot hide itself.
  const TOPIC_FOLD = 5;

  // The first column names the row itself, so it follows the noun: "Course" on the
  // leaderboard, "Project" on the Guided Projects listing.
  const columns = $derived([
    ...(showOrder
      ? [{ key: 'order', label: '#', align: 'text-right', pad: 'pr-2', width: 'w-12' }]
      : []),
    ...COLUMNS.map((column) =>
      column.key === 'title'
        ? { ...column, label: `${noun[0].toUpperCase()}${noun.slice(1)}` }
        : column,
    ),
  ]);

  // Percentages work on the wide leaderboard, but the detail pages are max-w-3xl:
  // there the numeric columns would be starved and their contents would spill
  // into the neighbouring cells. Compact mode sizes them to their content and
  // lets the title take whatever is left — and the title wraps rather than
  // truncating, because a course list often shares a prefix ("Calculus
  // through…") and an ellipsis hides the only part that tells them apart.
  const COMPACT_WIDTH = {
    title: 'w-auto',
    order: 'w-12',
    coursera: 'w-[6.5rem]',
    starisk: 'w-[6.5rem]',
    verdict: 'w-[7rem]',
  };

  function widthOf(column) {
    return compact ? COMPACT_WIDTH[column.key] : column.width;
  }

  // A phone only has room for the course and its score; the rest of the columns
  // return at sm. The gap badge returns later still, drawn under the title.
  function hiddenClass(column) {
    if (column.hide || (compact && column.compactHide)) return 'hidden sm:table-cell';
    if (column.hideSmall) return 'hidden md:table-cell';
    return '';
  }

  /** Leaderboard rows use `slug`; the per-person and per-program rows use `key`. */
  function idOf(row) {
    return row.slug ?? row.key;
  }

  /** Coursera minus Starisk. Positive = the headline is above the reviews. */
  function inflationOf(row) {
    return row.coursera == null || row.starisk == null ? null : row.coursera - row.starisk;
  }

  function verdictKey(row) {
    return verdictOf(row.coursera, row.starisk);
  }

  /** Quadrant id for a row, or null when the table is not carrying spread. */
  function spreadOf(row) {
    return typeof row.spread === 'number' && typeof row.starisk === 'number'
      ? cellOf(row.starisk, row.spread, row.reviews ?? 0)
      : null;
  }

  function value(row, key) {
    if (key === 'title') return (row.title ?? idOf(row)).toLowerCase();
    if (key === 'inflation' || key === 'verdict') return inflationOf(row);
    // Not a column: arrival order is a rank, not something to print. Rows carry it
    // from the page — importing the corpus here would ship it to the browser.
    if (key === 'added') return row.added ?? null;
    return row[key] ?? null;
  }

  function compare(a, b) {
    return compareValues(value(a, sortKey), value(b, sortKey), sortDir);
  }

  function sortBy(key) {
    const next = toggleSort(key, sortKey, sortDir, 'title', ['order']);
    sortKey = next.key;
    sortDir = next.direction;
    page = 1;
  }

  // The sort dropdown and the column headers both write `sortKey`/`sortDir`, so
  // the select's value is simply the pair.
  function pickSort(event) {
    const [key, direction] = event.currentTarget.value.split(':');
    sortKey = key;
    sortDir = direction;
    page = 1;
  }

  function pickVerdict(id) {
    verdict = id;
    page = 1;
  }

  function pickSpread(id) {
    spread = id;
    page = 1;
  }

  function pickTopic(id) {
    topic = id;
    page = 1;
  }

  function toggleLow() {
    hideLow = !hideLow;
    page = 1;
  }

  function toggleLanguage() {
    includeOther = !includeOther;
    page = 1;
  }

  function search(event) {
    query = event.currentTarget.value;
    page = 1;
  }

  function clearFilters() {
    query = '';
    verdict = 'all';
    spread = 'all';
    topic = 'all';
    hideLow = true;
    includeOther = !excludeOtherLanguages;
    page = 1;
  }

  function ariaSort(key) {
    return ariaSortFor(key, sortKey, sortDir);
  }

  const sortMode = $derived(`${sortKey}:${sortDir}`);

  const lowCount = $derived(rows.filter((row) => row.low).length);
  // What the language gate would hide right now, under the filters in effect.
  const hasOtherLanguages = $derived(rows.some(isOtherLanguage));
  const otherCount = $derived(
    rows.filter((row) => isOtherLanguage(row) && matches(row, { ignoreLanguage: true })).length,
  );
  // Only pages whose rows carry an arrival rank get the "Recently added" sort.
  const hasArrival = $derived(rows.some((row) => row.added != null));
  // Only the leaderboard rows carry spread; instructor and program tables do not.
  const hasSpread = $derived(rows.some((row) => typeof row.spread === 'number'));

  const needle = $derived(query.trim().toLowerCase());

  /**
   * Faceted filtering: each lane leaves its own selection out, so its counts show
   * the alternatives under the other filters. With ~1,080 rows this is a few cheap
   * passes, recomputed only when a filter changes.
   */
  function matches(row, { ignoreTopic = false, ignoreSpread = false, ignoreLanguage = false } = {}) {
    if (showFilters) {
      if (hideLow && row.low) return false;
      if (verdict !== 'all' && verdictKey(row) !== verdict) return false;
      if (!ignoreTopic && topic !== 'all' && !(row.categories ?? []).includes(topic)) return false;
      if (!ignoreSpread && spread !== 'all' && spreadOf(row) !== spread) return false;
      // A query turns the language gate off: typing a title must never come back
      // empty because the row is written in the script the visitor typed in.
      if (!includeOther && !ignoreLanguage && !needle && isOtherLanguage(row)) return false;
    }
    if (!needle) return true;
    return `${row.title ?? ''} ${row.provider ?? ''} ${idOf(row)}`.toLowerCase().includes(needle);
  }

  const spreadRows = $derived.by(() => rows.filter((row) => matches(row, { ignoreSpread: true })));
  const topicRows = $derived.by(() => rows.filter((row) => matches(row, { ignoreTopic: true })));
  const filtered = $derived.by(() => rows.filter((row) => matches(row)));

  const spreadCounts = $derived.by(() => {
    const counts = {
      contested: 0,
      divisive: 0,
      consensusGood: 0,
      consensusPoor: 0,
      tooFew: 0,
    };
    for (const row of spreadRows) {
      const cell = spreadOf(row);
      if (cell) counts[cell] += 1;
    }
    return counts;
  });

  // Topics come from the data, ordered by coverage. Counts follow the other
  // filters (including Spread) but ignore the Topic selection itself.
  const topics = $derived.by(() => {
    const counts = new Map();
    for (const row of topicRows) {
      for (const name of row.categories ?? []) {
        counts.set(name, (counts.get(name) ?? 0) + 1);
      }
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  });

  const hiddenTopicCount = $derived(
    topics.filter(([name], index) => index >= TOPIC_FOLD && name !== topic).length,
  );

  const ordered = $derived.by(() => [...filtered].sort(compare));
  const paging = $derived(paginate(ordered, page, pageSize));
  const pageCount = $derived(paging.pageCount);
  // Clamp instead of trusting `page`: a filter can shrink the list under it.
  const current = $derived(paging.current);
  const visible = $derived(paging.visible);
  const first = $derived(paging.first);
  const last = $derived(paging.last);
  const narrowed = $derived(ordered.length !== rows.length);
</script>

{#snippet sortControl()}
  <div class="flex items-center gap-1.5">
    <span class="text-[0.65rem] font-semibold uppercase tracking-wider text-base-content/40">
      Sort
    </span>
    <select
      class="select select-xs min-w-0 max-sm:h-8 max-sm:w-48 max-sm:text-base"
      aria-label={`Sort ${noun}s`}
      value={sortMode}
      onchange={pickSort}
    >
      {#if showOrder}
        <option value="order:asc">Suggested order</option>
      {/if}
      {#each SORTS as option (option.value)}
        {#if option.value !== 'added:desc' || hasArrival}
          <option value={option.value}>{option.label}</option>
        {/if}
      {/each}
    </select>
  </div>
{/snippet}

{#if showFilters}
  <div class="mb-4 flex flex-col gap-3">
    <!-- The text filter is not a facet, so it starts at the panel edge rather
         than sharing a label column with them. The icon and placeholder are
         enough to identify it. -->
    <div class="relative sm:max-w-sm">
      <svg
        class="pointer-events-none absolute left-2 top-1/2 z-10 h-3.5 w-3.5 -translate-y-1/2 text-base-content/40"
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="2"
        stroke-linecap="round"
        aria-hidden="true"
      >
        <circle cx="11" cy="11" r="7" />
        <path d="m20 20-3.5-3.5" />
      </svg>
      <input
        class="input input-sm w-full pl-7 max-sm:text-base"
        value={query}
        oninput={search}
        placeholder={`Filter by ${noun}, provider…`}
        aria-label={`Search ${noun}s`}
      />
    </div>

    <div class="flex flex-wrap gap-2">
      <span class="mr-0.5 self-center text-[0.65rem] font-semibold uppercase tracking-wider text-base-content/40">
        Gap
      </span>
      {#each VERDICTS as option (option.id)}
        <button
          class="btn btn-sm whitespace-nowrap {verdict === option.id ? 'btn-neutral' : 'btn-ghost'}"
          aria-pressed={verdict === option.id}
          onclick={() => pickVerdict(option.id)}
        >
          {option.label}
        </button>
      {/each}
    </div>

    {#if hasSpread}
      <div class="flex flex-wrap items-center gap-1.5">
        <span class="mr-0.5 text-[0.65rem] font-semibold uppercase tracking-wider text-base-content/40">
          Spread
        </span>
        <button
          class="btn btn-xs whitespace-nowrap {spread === 'all' ? 'btn-neutral' : 'btn-ghost'}"
          aria-pressed={spread === 'all'}
          onclick={() => pickSpread('all')}
        >
          Any
        </button>
        {#each [...CELLS, TOO_FEW] as cell (cell.id)}
          {#if cell.id !== 'tooFew' || spreadCounts.tooFew > 0}
            <button
              class="btn btn-xs whitespace-nowrap {spread === cell.id ? 'btn-neutral' : 'btn-ghost'}"
              aria-pressed={spread === cell.id}
              onclick={() => pickSpread(cell.id)}
            >
              {cell.label} <span class="opacity-50">{spreadCounts[cell.id]}</span>
            </button>
          {/if}
        {/each}
      </div>
    {/if}

    {#if topics.length > 0}
      <div class="flex flex-wrap items-center gap-1.5">
        <!-- Folds the topic chips below sm. The CSS keys off this checkbox, so the
             list is server-rendered once and nothing flashes while hydrating. It
             only exists when something is folded, so there is no invisible control
             to tab to on a desktop or when every topic is visible. -->
        {#if hiddenTopicCount > 0}
          <input
            id="topic-fold"
            type="checkbox"
            class="topic-fold peer sr-only sm:hidden"
            aria-label="All topics"
          />
        {/if}
        <span class="mr-0.5 text-[0.65rem] font-semibold uppercase tracking-wider text-base-content/40">
          Topic
        </span>
        <button
          class="btn btn-xs whitespace-nowrap {topic === 'all' ? 'btn-neutral' : 'btn-ghost'}"
          aria-pressed={topic === 'all'}
          onclick={() => pickTopic('all')}
        >
          Any
        </button>
        {#each topics as [name, count], index (name)}
          <button
            class="btn btn-xs whitespace-nowrap {topic === name
              ? 'btn-neutral'
              : 'btn-ghost'} {index >= TOPIC_FOLD && name !== topic ? 'topic-extra' : ''}"
            aria-pressed={topic === name}
            onclick={() => pickTopic(name)}
          >
            {name} <span class="opacity-50">{count}</span>
          </button>
        {/each}
        {#if hiddenTopicCount > 0}
          <label
            for="topic-fold"
            class="topic-more btn btn-xs btn-ghost whitespace-nowrap peer-focus-visible:ring-2 peer-focus-visible:ring-primary"
          >
            +{hiddenTopicCount} more
          </label>
          <label
            for="topic-fold"
            class="topic-less btn btn-xs btn-ghost whitespace-nowrap peer-focus-visible:ring-2 peer-focus-visible:ring-primary"
          >
            Show fewer
          </label>
        {/if}
      </div>
    {/if}

    <div class="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
      <div class="flex flex-wrap items-center gap-3">
        <label class="label cursor-pointer gap-2 p-0 text-xs text-base-content/60">
          <input
            type="checkbox"
            class="toggle toggle-sm"
            checked={hideLow}
            onchange={toggleLow}
          />
          Hide {noun}s with fewer than 15 reviews
          <span class="badge badge-ghost badge-sm">{lowCount}</span>
        </label>
        <span class="hidden h-4 w-px bg-base-300 sm:inline-block" aria-hidden="true"></span>
        {#if hasOtherLanguages}
          <label class="label cursor-pointer gap-2 p-0 text-xs text-base-content/60">
            <input
              type="checkbox"
              class="toggle toggle-sm"
              checked={includeOther}
              onchange={toggleLanguage}
            />
            Include other languages
            <span class="badge badge-ghost badge-sm">{otherCount}</span>
          </label>
          <span class="hidden h-4 w-px bg-base-300 sm:inline-block" aria-hidden="true"></span>
        {/if}
        {@render sortControl()}
      </div>
      <p class="text-xs text-base-content/60" aria-live="polite">
        Showing {ordered.length} of {rows.length} scored {noun}s
      </p>
    </div>
  </div>
{/if}

{#if !showFilters && showOrder}
  <div class="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
    {@render sortControl()}
    <p class="text-xs text-base-content/60" aria-live="polite">
      Showing {ordered.length} of {rows.length} scored {noun}s
    </p>
  </div>
{/if}

<!-- No overflow container: the table is fluid and its columns shrink, so
     anything wider than the viewport would be a bug — and a nested scroller
     swallows vertical drags on phones. -->
<div>
  <table class="table table-tight table-zebra w-full table-fixed">
    <thead>
      <tr>
        {#each columns as column (column.key)}
          <th
            class="{column.align} {column.pad ?? ''} {widthOf(column)} {hiddenClass(column)}"
            aria-sort={ariaSort(sortKeyOf(column))}
          >
            <button
              class="inline-flex items-center gap-1 font-semibold hover:underline"
              onclick={() => sortBy(sortKeyOf(column))}
            >
              {column.label}
              <span class="text-[0.6rem] text-base-content/50" aria-hidden="true">
                {sortKey === sortKeyOf(column) ? (sortDir === 'asc' ? '▲' : '▼') : ''}
              </span>
            </button>
          </th>
        {/each}
      </tr>
    </thead>
    <tbody>
      {#each visible as row (idOf(row))}
        {@const style = VERDICT[verdictKey(row)]}
        {@const scored = typeof row.starisk === 'number'}
        {@const logoSrc = logoTile(row.image) ?? '/coursera-logo.png'}
        {@const darkChip = logoTones[logoSrc] === 'dark'}
        <tr>
          {#if showOrder}
            <td class="pr-2 text-right font-mono text-xs tabular-nums text-base-content/40">
              {row.order != null ? row.order + 1 : '—'}
            </td>
          {/if}
          <td>
            <div class="flex items-center gap-3">
              <span
                class="inline-flex h-9 w-9 shrink-0 items-center justify-center rounded p-1 ring-1 max-[480px]:hidden {darkChip
                  ? 'bg-base-content ring-base-content/20'
                  : 'bg-white ring-base-300/60'}"
              >
                <img
                  src={logoSrc}
                  alt=""
                  class="h-full w-full object-contain drop-shadow-[0_0_1px_rgba(0,0,0,0.6)]"
                  loading="lazy"
                  decoding="async"
                  referrerpolicy="no-referrer"
                />
              </span>
              <div class="min-w-0">
                <div class={compact ? 'font-medium' : 'truncate font-medium'}>
                  {#if scored}
                    <a class="link link-hover" href={`/${idOf(row)}`}>{row.title ?? idOf(row)}</a>
                  {:else}
                    {row.title ?? idOf(row)}
                  {/if}
                  {#if showType && row.type === 'project'}
                    <span class="badge badge-info badge-sm ml-1.5 align-middle">Project</span>
                  {/if}
                </div>
                <div class="truncate text-xs text-base-content/50">
                  {row.provider ?? 'Unknown provider'}{#if row.low}{' '}<span class="text-warning/80"
                      >· low sample</span
                    >{/if}
                </div>
                <!-- The Gap column folds onto its own line on phones; "Consensus
                     good" is wider than a third of the screen. -->
                <div class="mt-1 flex flex-wrap items-center gap-1.5 md:hidden">
                  <span class="badge badge-sm whitespace-nowrap {style.badge}">{style.label}</span>
                </div>
                {#if showCoTeachers && row.co?.length}
                  <div class="truncate text-xs text-base-content/60">
                    with{' '}
                    {#each row.co as other, index (other.page)}
                      {#if index > 0}{', '}{/if}<a
                        class="link link-hover"
                        href={`/instructors/${other.page}`}>{other.name}</a
                      >
                    {/each}
                  </div>
                {/if}
              </div>
            </div>
          </td>
          <td class="hidden text-right sm:table-cell">
            <div class="flex items-center justify-end gap-2">
              <span>{row.coursera == null ? '—' : row.coursera.toFixed(1)}</span>
              {#if row.coursera != null && !compact}<span class="hidden md:inline-flex"
                  ><Stars value={row.coursera} /></span
                >{/if}
            </div>
          </td>
          <td class="text-right">
            {#if scored}
              <div class="flex items-center justify-end gap-2">
                <span class="font-bold">{row.starisk.toFixed(1)}</span>
                {#if !compact}<span class="hidden md:inline-flex"><Stars value={row.starisk} /></span>{/if}
              </div>
            {:else}
              <span class="badge badge-ghost badge-sm whitespace-nowrap">No score</span>
            {/if}
          </td>
          <td class="hidden md:table-cell">
            <span class="badge whitespace-nowrap {style.badge}">{style.label}</span>
          </td>
        </tr>
      {/each}
    </tbody>
  </table>

  {#if ordered.length === 0}
    <div class="py-10 text-center text-sm text-base-content/60">
      <p>No {noun} matches those filters.</p>
      <button class="btn btn-sm btn-ghost mt-3" onclick={clearFilters}>Reset filters</button>
    </div>
  {:else if narrowed || pageCount > 1}
    <div class="mt-3 flex flex-wrap items-center justify-between gap-3">
      <p class="text-xs text-base-content/60" aria-live="polite">
        {first}–{last} of {ordered.length}
      </p>
      {#if pageCount > 1}
        <div class="join">
          <button
            class="btn btn-sm join-item"
            disabled={current === 1}
            onclick={() => (page = current - 1)}
            aria-label="Previous page">‹ Prev</button
          >
          <span class="btn btn-sm join-item btn-disabled" aria-current="page">
            Page {current} / {pageCount}
          </span>
          <button
            class="btn btn-sm join-item"
            disabled={current === pageCount}
            onclick={() => (page = current + 1)}
            aria-label="Next page">Next ›</button
          >
        </div>
      {/if}
    </div>
  {/if}
</div>
