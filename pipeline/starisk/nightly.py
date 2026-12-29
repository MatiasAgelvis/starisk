"""One unattended run: smoke → crawl → derive → gate → commit → PR.

The box owns the timing, the residential IP and the notification channel. This
module owns the decisions, so they can be read and tested in one place instead of
inside a shell script:

1. Check that Coursera still parses and that the deployed data is still served.
2. Discover the next programs, rebuild the program index, expand the crawl list
   from them, then crawl, localise logos and copy the data into the site.
3. Gate the result. A run that lost scores, grew errors or touched code does not
   become a commit — it becomes a notification.
4. Publish: a new branch for this run, one commit, a plain push, one pull request.

Publishing is a **create**. The branch is named after the run, so the ref does not
 exist on the remote yet, which is the one push git cannot reject — no rebase, no
force, no lease, and no dependency on what happened to last night's branch.

The run never touches `main`; publishing is still a human merge. Merge the PR any
way you like, including squash, and delete the branch afterwards: nothing depends
on it.

    python -m starisk.nightly --dry-run     # config, connectivity, smoke; no writes
    python -m starisk.nightly --limit 100
    python -m starisk.nightly --no-git      # rehearsal: run it, publish nothing
    python -m starisk.nightly --no-push     # commit on the branch, stop

Exit codes are the interface to the timer and the health check:

    0   ok, committed             20  gate refused             50  smoke failed
    10  nothing changed           30  partial (rate limited)   60  missing config
    15  cooldown, no requests      40  git trouble              70  unexpected failure
"""

from __future__ import annotations

import argparse
import fcntl
import json
import math
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from . import add, completeness, crawl, expand, groupings, language, logo_hires, logos, smoke
from .paths import LOG_DIR

REPO = Path(__file__).resolve().parents[2]
LAST_RUN = LOG_DIR / "last-run.json"
LOCK = LOG_DIR / "nightly.lock"

BRANCH_PREFIX = "data/crawl-"
BASE = "develop"
# Courses read per run.
DEFAULT_LIMIT = 100
# New courses read per run, out of `--limit`; the rest refreshes the oldest records.
# Program expansion used to supply ~100 a night and now returns a decaying few dozen,
# so the never-read queue emptied and the budget drifted entirely to refreshes.
# The sitemap sampler fills that queue instead, and the cap keeps the split honest.
DEFAULT_NEW_COURSES = 80
# Guided Projects have their own quota, discovered and read at the same rate. There
# are ~2,200 of them, so 20 a night was ~90 nights of work; 60 clears the family in
# about a month, and the quota exists because a shared budget would never reach one.
DEFAULT_PROJECT_LIMIT = 60

OK = 0
NOTHING = 10
# A rate-limited run buys one night of silence: the host asked for it, and
# hammering a 403 is how a soft limit becomes a ban.
COOLDOWN = 15
GATE = 20
PARTIAL = 30
GIT = 40
SMOKE = 50
CONFIG = 60
FAILED = 70

STATUS = {
    OK: "ok",
    NOTHING: "nothing",
    COOLDOWN: "cooldown",
    GATE: "refused",
    PARTIAL: "partial",
    GIT: "git",
    SMOKE: "smoke",
    CONFIG: "config",
    FAILED: "failed",
}

# What a data commit is allowed to contain. Anything else means the run changed
# code, which it must never do.
DATA_PATHS = (
    "pipeline/data/scores.json",
    "pipeline/data/groupings.json",
    "pipeline/data/programs.json",
    "pipeline/data/sources.json",
    "pipeline/data/retired.json",
    "pipeline/data/stats.json",
    "web/src/data/scores.json",
    "web/src/data/groupings.json",
    "web/src/data/stats.json",
    "web/src/data/logo-sizes.json",
)
DATA_PREFIXES = ("web/public/logos/",)

# Guards against a quietly broken adapter publishing itself. Retired courses are
# not errors (they never reach `summarize`), so these only count real breakage.
MAX_SCORED_DROP = 5
MAX_NEW_ERRORS = 2
# A few bad courses are weather, not a broken adapter. Refusing a whole night (and
# with it the clone) over 3/100 is how a backlog stops advancing.
MAX_ERROR_SHARE = 0.2
# The delta gate cannot see errors that were already there: the same broken records
# survive night after night and every run looks clean because nothing new broke.
# Three or more is no longer weather; alert loudly (but keep committing — a stuck
# backlog is its own failure).
PERSISTED_ERROR_ALERT = 3


class GitError(RuntimeError):
    pass


# --- pure decisions -------------------------------------------------------


def allowed(path: str) -> bool:
    return path in DATA_PATHS or path.startswith(DATA_PREFIXES)


def diff_summary(before: dict, after: dict) -> dict:
    """What changed between two `scores.json` snapshots, plus the corpus counts.

    A re-key is neither an addition nor a disappearance: the same product changed
    key. Counting it as either would inflate the run or trip the `removed` gate,
    which is exactly the night-losing failure the family fix exists to prevent.
    """
    moved = crawl.renamed_keys(before, after)
    renamed_from = {old for old, _ in moved}
    renamed_to = {new for _, new in moved}
    return {
        **crawl.summarize(after),
        "scored_before": crawl.summarize(before)["scored"],
        "added": sorted(set(after) - set(before) - renamed_to),
        "removed": sorted(set(before) - set(after) - renamed_from),
        "rekeyed": moved,
        "updated": sorted(
            key for key in set(after) & set(before) if after[key] != before[key]
        ),
    }


@dataclass
class Decision:
    code: int
    reason: str
    alert: bool = False

    @property
    def commit(self) -> bool:
        return self.code in (OK, PARTIAL)


def decide(
    changed_paths: list[str],
    summary: dict,
    before: dict,
    adapter_ok: bool = True,
    *,
    rehearsal: bool = False,
) -> Decision:
    if not adapter_ok:
        return Decision(SMOKE, "the live adapter check failed")

    stray = [path for path in changed_paths if not allowed(path)]
    if stray:
        return Decision(GATE, f"unexpected files changed: {', '.join(stray[:5])}")

    # Errors the delta can see nothing about: present before the run and still
    # present after. Rate-limited records are weather, not breakage. Computed here
    # so a night with no file changes but the same broken records still alerts.
    persisted = min(
        before["errors"] - before.get("rate_limited", 0),
        summary["errors"] - summary.get("rate_limited", 0),
    )
    alert = persisted >= PERSISTED_ERROR_ALERT

    if not changed_paths:
        if alert:
            return Decision(
                PARTIAL, f"no changes; {persisted} error record(s) persist", alert=True
            )
        return Decision(NOTHING, "nothing changed")

    if summary["removed"]:
        return Decision(GATE, f"{len(summary['removed'])} record(s) disappeared")
    drop = before["scored"] - summary["scored"]
    if drop > MAX_SCORED_DROP:
        return Decision(GATE, f"scored courses dropped by {drop}")
    errors = summary["errors"] - before["errors"]
    batch = len(summary["added"]) + len(summary["updated"])
    tolerance = max(MAX_NEW_ERRORS, math.ceil(batch * MAX_ERROR_SHARE))
    if errors > tolerance:
        return Decision(GATE, f"{errors} of {batch} fetched records have errors")

    if summary["rate_limited"]:
        return Decision(PARTIAL, "Coursera rate-limited the crawl", alert=alert)
    # The delta can be negative: a run that fixes records which errored before is
    # an improvement, not a partial night. Only new breakage counts.
    if rehearsal:
        verdict = "rehearsal: nothing published"
        if errors > 0:
            verdict += f"; {errors} record(s) with errors"
        return Decision(PARTIAL if errors > 0 else OK, verdict, alert=alert)
    if errors > 0:
        return Decision(
            PARTIAL, f"committed with {errors} record(s) with errors", alert=alert
        )
    return Decision(OK, "committed", alert=alert)


def _courses(count: int) -> str:
    return f"{count} course" if count == 1 else f"{count} courses"


def _added(keys: list[str]) -> str:
    """`N courses`, `N projects`, or both — the two families are not the same thing."""
    projects = sum(1 for key in keys if key.startswith("projects/"))
    courses = len(keys) - projects
    parts = []
    if courses:
        parts.append(_courses(courses))
    if projects:
        parts.append(f"{projects} project" if projects == 1 else f"{projects} projects")
    return " and ".join(parts)


def commit_message(summary: dict) -> str:
    added, updated = len(summary["added"]), len(summary["updated"])
    moved = len(summary.get("rekeyed") or [])
    if added and updated:
        return f"data(crawl): add {_added(summary['added'])}, rescore {updated}"
    if added:
        return f"data(crawl): add {_added(summary['added'])}"
    if updated:
        return f"data(crawl): rescore {_courses(updated)}"
    if moved:
        noun = "key" if moved == 1 else "keys"
        return f"fix(data): rekey {moved} project {noun}"
    return "data(crawl): refresh course data"


def commit_body(summary: dict, decision: Decision) -> str:
    lines = []
    if decision.code == PARTIAL:
        lines.append(f"- Partial run: {decision.reason}")
    delta = summary["scored"] - summary["scored_before"]
    lines.append(f"- {summary['scored']} scored ({delta:+d}), {len(summary['updated'])} rescored")
    lines.append(f"- {summary['errors']} record(s) with errors")
    return "\n".join(lines)


def coverage_lines(coverage: dict | None) -> list[str]:
    """The corpus block for the pull request, or nothing when it could not be read.

    This is where the coverage numbers live: the numbers move every night, the
    denominators move yearly, and the person who reads them is the person who reads
    this PR. Living here means no stored file to sync and no page to keep honest.
    """
    if not coverage:
        return []
    lines = ["", "Corpus coverage:"]
    for row in coverage.get("families", []):
        total = row.get("total") or 0
        have = row.get("have") or 0
        share = f"{have / total * 100:.1f}%" if total else "—"
        scored = f" · {row['scored']:,} scored" if row.get("scored") else ""
        extra = f" · {row['extra']:,} not in the sitemap" if row.get("extra") else ""
        lines.append(f"- {row['label']} {have:,} / {total:,} · {share}{scored}{extra}")
    return lines


def pr_body(
    summary: dict,
    decision: Decision,
    day: str,
    coverage: dict | None = None,
) -> str:
    lines = [
        f"Nightly crawl, {day}.",
        "",
        f"- {decision.reason}",
        f"- {summary['scored']} scored, {len(summary['added'])} added, "
        f"{len(summary['updated'])} rescored",
        f"- {summary['errors']} record(s) with errors",
    ]
    if summary.get("rekeyed"):
        lines.append(
            f"- {len(summary['rekeyed'])} key(s) moved to their canonical family "
            "(a Guided Project filed as a course)"
        )
    lines += coverage_lines(coverage)
    lines += [
        "",
        "Merging this lands the data on `develop`; production still moves with the",
        "`develop → main` release merge.",
    ]
    return "\n".join(lines)


def summary_line(summary: dict, decision: Decision) -> str:
    return (
        f"{decision.reason}: +{len(summary['added'])} added, "
        f"{len(summary['updated'])} rescored, {summary['scored']} scored, "
        f"{summary['errors']} with errors"
    )


# --- git ------------------------------------------------------------------


def git(*args: str, check: bool = True, env: dict | None = None) -> subprocess.CompletedProcess:
    completed = subprocess.run(
        ("git", *args), cwd=REPO, text=True, capture_output=True, env=env
    )
    if check and completed.returncode != 0:
        raise GitError(completed.stderr.strip() or f"git {args[0]} failed")
    return completed


def _paths(output: str) -> list[str]:
    paths = []
    for line in output.splitlines():
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        paths.append(path.strip('"'))
    return [path for path in paths if path]


def changed() -> list[str]:
    """Tracked and untracked paths git would commit; ignored files stay invisible."""
    return _paths(git("status", "--porcelain", "--untracked-files=all").stdout)


def tracked_changes() -> list[str]:
    """Modified tracked files only. Stray untracked files are not a reason to stop."""
    return _paths(git("status", "--porcelain", "--untracked-files=no").stdout)


def commit(paths: list[str], message: str, body: str) -> str:
    git("add", "--", *paths)
    # The author is the bot even when the run is a local rehearsal: the identity
    # belongs to the job, not to whoever happens to own the clone.
    git(
        "-c",
        f"user.name={os.environ.get('GIT_AUTHOR_NAME', 'Starisk Bot')}",
        "-c",
        f"user.email={os.environ.get('GIT_AUTHOR_EMAIL', 'bot@matiasagelvis.com')}",
        "commit",
        "-m",
        message,
        "-m",
        body,
    )
    return git("rev-parse", "--short", "HEAD").stdout.strip()


def push(env: dict, branch: str) -> None:
    """Publish this run's branch as a new ref.

    A create is the one push git cannot reject: the remote has no value for the
    ref, so there is no non-fast-forward to refuse and no lease to keep in sync.
    That is the whole reason the branch is named after the run.

    The credential helper runs inside git with the token in its environment, so
    the token is absent from argv, from `.git/config` and from the reflog.
    """
    helper = (
        '!f() { test "$1" = get && '
        'printf "username=x-access-token\\npassword=%s\\n" "$GITHUB_TOKEN"; }; f'
    )
    git(
        "push",
        "origin",
        f"HEAD:refs/heads/{branch}",
        env={
            **os.environ,
            "GITHUB_TOKEN": env["GITHUB_TOKEN"],
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": helper,
            "GIT_TERMINAL_PROMPT": "0",
        },
    )


# --- http -----------------------------------------------------------------


def repo_slug(env: dict) -> str:
    return env.get("GITHUB_REPO", "MatiasAgelvis/starisk")


def github(env: dict, method: str, path: str, payload: dict | None = None) -> object:
    request = urllib.request.Request(
        f"https://api.github.com/repos/{repo_slug(env)}{path}",
        method=method,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Bearer {env['GITHUB_TOKEN']}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "starisk-nightly",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            body = response.read()
    except urllib.error.HTTPError as error:
        # GitHub's status alone is useless (422 from which call, why?). The body
        # carries the validation message, so it belongs in the failure.
        detail = error.read().decode("utf-8", "replace").strip()[:300]
        raise GitError(f"GitHub {error.code} on {method} {path}: {detail}") from error
    return json.loads(body) if body else {}


def open_pull_request(env: dict, branch: str, title: str, body: str) -> str | None:
    """One PR per run. The previous one is closed by `close_superseded`."""
    created = github(
        env,
        "POST",
        "/pulls",
        {"title": title, "head": branch, "base": BASE, "body": body},
    )
    return created.get("html_url") if isinstance(created, dict) else None


def close_superseded(env: dict, keep: str) -> list[int]:
    """Close earlier nightly PRs and drop their branches.

    The newest branch carries the whole snapshot — the crawl is cumulative — so an
    older one has nothing it lacks. Best effort: the run has already published, and
    a tidy-up failure must not turn that into a bad night.
    """
    closed: list[int] = []
    pulls = github(env, "GET", "/pulls?state=open&per_page=100")
    if not isinstance(pulls, list):
        return closed

    for pull in pulls:
        head = (pull.get("head") or {}).get("ref") or ""
        if head == keep or not head.startswith(BRANCH_PREFIX):
            continue
        number = pull.get("number")
        try:
            # A conversation comment, so `/issues/`; `/pulls/{n}/comments` is the
            # review-comment endpoint and rejects a bare body with 422.
            github(env, "POST", f"/issues/{number}/comments", {"body": f"Superseded by `{keep}`."})
            github(env, "PATCH", f"/pulls/{number}", {"state": "closed"})
            github(env, "DELETE", f"/git/refs/heads/{head}")
        except Exception as error:  # noqa: BLE001 - tidying must not fail the run
            print(f"[nightly] could not retire {head}: {error}")
            continue
        closed.append(number)
    return closed


def notify(env: dict, title: str, message: str, priority: str = "default") -> None:
    """A failed notification must never fail the run."""
    url = env.get("NTFY_URL")
    if not url:
        return
    headers = {
        "Title": title.encode("ascii", "replace").decode("ascii"),
        "Priority": priority,
        "Content-Type": "text/plain; charset=utf-8",
    }
    if env.get("NTFY_TOKEN"):
        headers["Authorization"] = f"Bearer {env['NTFY_TOKEN']}"
    # Best effort, but one reset should not lose the digest. A delivery whose
    # response was lost can repeat the notification; that is better than losing it.
    last_error: Exception | None = None
    for attempt in range(3):
        request = urllib.request.Request(url, data=message.encode(), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=15):
                return
        except Exception as error:  # noqa: BLE001 - notification is best effort
            last_error = error
            if attempt < 2:
                time.sleep(1 + attempt)
    print(f"notify failed: {last_error}")


# --- bookkeeping ----------------------------------------------------------


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def missing_config(env: dict, options) -> list[str]:
    # A rehearsal must run with no secrets at all: neither mode below touches
    # GitHub.
    if options.dry_run or options.no_git:
        return []
    missing = []
    if not options.no_push and not env.get("GITHUB_TOKEN"):
        missing.append("GITHUB_TOKEN")
    return missing


def parse_env(text: str) -> dict[str, str]:
    """`KEY=VALUE` lines, with comments and an optional `export`."""
    values: dict[str, str] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :]

        key, separator, value = line.partition("=")
        if not separator:
            continue

        key = key.strip()
        if key:
            values[key] = value.strip().strip('"').strip("'")

    return values


def locate_env(
    value: str,
    cwd: Path | None = None,
    root: Path = REPO,
) -> Path | None:
    """Find the file a relative `--env-file` points at.

    The shell's directory first, then the repository root. `mise` runs the night
    from `pipeline/`, while the real `.env.prod` lives at the top of the repo;
    copying it into `pipeline/` just to make a relative path resolve would be
    the wrong fix.
    """
    path = Path(value).expanduser()
    if path.is_absolute():
        return path if path.is_file() else None

    for base in (Path(cwd or Path.cwd()), root):
        candidate = base / path
        if candidate.is_file():
            return candidate
    return None


def apply_env_file(path_value: str, environ: dict | None = None) -> tuple[dict, str | None]:
    """Merge a dotenv file into the environment, for host runs.

    The merge has to land in `os.environ` rather than a local dict, because
    subprocesses (git, the site build) read the environment directly. A relative
    path is looked up in the shell's directory, then the repo root, so
    `--env-file .env.prod` works from `pipeline/` without copying the file.

    The container does not need this: `--env-file` is injected by Docker before
    the process starts.
    """
    environ = os.environ if environ is None else environ
    path = locate_env(path_value)
    if path is None:
        return dict(environ), f"env file not found: {path_value}"
    environ.update(parse_env(path.read_text(encoding="utf-8")))
    return dict(environ), None


def load_scores(path: Path = crawl.SCORES_PATH) -> dict:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_last_run(record: dict) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    LAST_RUN.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")


def load_last_run(path: Path = LAST_RUN) -> dict | None:
    """The previous run's record, or None when there is nothing usable."""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def cooldown_reason(record: dict | None) -> str | None:
    """Why tonight should make no requests, or None.

    A rate-limited run buys exactly one night off. The skipped run writes its own
    record without the flag, so the schedule alternates instead of stopping for
    good — if the host is still refusing, the night after tries again. Offline
    runs are never skipped: they send nothing.
    """
    if not record or not record.get("rateLimited"):
        return None
    return "the previous run was rate-limited; skipping tonight"


@contextmanager
def single_run(path: Path = LOCK):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handle = path.open("w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        yield False
        return
    try:
        yield True
    finally:
        fcntl.flock(handle, fcntl.LOCK_UN)
        handle.close()


# --- the run --------------------------------------------------------------


def finish(
    env: dict,
    started: str,
    code: int,
    reason: str,
    *,
    summary: dict | None = None,
    commit_hash: str | None = None,
    pr_url: str | None = None,
    rate_limited: bool = False,
    alert: bool = False,
    persist: bool = True,
) -> int:
    record = {
        "started": started,
        "finished": now(),
        "status": STATUS[code],
        "code": code,
        "reason": reason,
        "commit": commit_hash,
        "pullRequest": pr_url,
        "rateLimited": bool(rate_limited),
    }
    if summary:
        record["corpus"] = {
            "scored": summary["scored"],
            "errors": summary["errors"],
            "added": len(summary["added"]),
            "rescored": len(summary["updated"]),
        }
    if persist:
        write_last_run(record)
    else:
        # A rehearsal is not a run: leaving the record alone keeps `ops:last` and
        # the cooldown describing the last thing that actually published.
        print("[nightly] rehearsal: no run record written")

    if code == NOTHING:
        # Silent by design: the heartbeat file above is the sign of life.
        pass
    elif code in (OK, PARTIAL, COOLDOWN):
        lines = [summary_line(summary, Decision(code, reason)) if summary else reason]
        if pr_url:
            lines.append(pr_url)
        notify(
            env,
            "Starisk nightly: errors persist" if alert else "Starisk nightly",
            "\n".join(lines),
            "high" if alert else "default",
        )
    else:
        notify(env, "Starisk nightly failed", reason, "high")

    print(f"[nightly] {STATUS[code]}: {reason}")
    return code


def dry_run(options) -> int:
    """Config, connectivity and the live checks. No crawl, no writes, no commit."""
    print("[nightly] dry run: no crawl, no commit, no push")
    print(f"[nightly] publishing to a {BRANCH_PREFIX}<stamp> branch off {BASE}")

    reason = cooldown_reason(load_last_run())
    if reason:
        print(f"[nightly] would skip tonight: {reason}")

    scores = load_scores()
    stats = crawl.summarize(scores)
    print(
        f"[nightly] corpus: {stats['records']} records, {stats['scored']} scored, "
        f"{stats['errors']} with errors"
    )

    report = smoke.run()
    for problem in report.adapter + report.site:
        print(f"[nightly]   ! {problem}")
    if not report.adapter and not report.site:
        print("[nightly] smoke: adapter and site look right")
    if not report.ok:
        print("[nightly] would stop: the live adapter check failed")
        return SMOKE

    # Deliberately does not touch last-run.json: a rehearsal must not look like a run.
    if options.offline:
        print("[nightly] would crawl the cache")
    else:
        print("[nightly] would expand the list, then crawl")
    if report.site:
        print("[nightly] would commit and warn about the site")
    else:
        print("[nightly] would gate and commit if anything changed")
    return OK


def run(options) -> int:
    started = now()
    # A rehearsal publishes nothing, so no return below may leave a run record
    # behind: `ops:last` and the cooldown must keep describing the real runs.
    done = partial(finish, persist=not options.no_git)
    if options.env_file:
        env, error = apply_env_file(options.env_file)
        if error:
            return done(env, started, CONFIG, error)
    else:
        env = dict(os.environ)

    missing = missing_config(env, options)
    if missing:
        return done(env, started, CONFIG, f"missing config: {', '.join(missing)}")

    with single_run() as alone:
        if not alone:
            return done(env, started, FAILED, "another run holds the lock")

        if options.dry_run:
            return dry_run(options)

        # One night of silence after a rate-limited run: hammering a host that
        # just answered 403 is how a soft limit becomes a ban. The skipped run
        # writes its own record without the flag, so the schedule alternates
        # instead of stopping for good. `--offline` sends nothing and is never
        # skipped; `--no-cooldown` is the manual escape hatch.
        if not (options.no_cooldown or options.offline):
            reason = cooldown_reason(load_last_run())
            if reason:
                return done(env, started, COOLDOWN, reason)

        before = load_scores()
        rate_limited = False
        index_refused = False
        refusal: list[str] = []
        # Files already dirty when we started are not this run's doing: a stray
        # note in a dev clone must not gate the commit.
        baseline = set(changed())

        report = smoke.run()
        if not report.ok:
            return done(
                env,
                started,
                SMOKE,
                "; ".join(str(problem) for problem in report.adapter),
            )

        # Offline keeps to the page cache: expansion only fetches, and discovery has
        # no network to walk the sitemap with. Online, discovery refreshes the sitemap
        # first — it is now the only place that re-downloads it, so programs created
        # later are still found.
        index_args = (
            ["--fetch", "--write"]
            if options.offline
            else ["--discover", "--refresh", "--fetch", "--write"]
        )
        # The program directory is a bounded, one-request-per-page job: the sitemap
        # holds ~3,900 programs and the index has ~740. These are the surge knobs
        # until it is caught up; bring them down when it is.
        index_args += [
            "--discover-limit",
            str(options.discover_limit),
            "--fetch-limit",
            str(options.fetch_limit),
        ]
        if options.force_index:
            # Used by hand after reading the refusal: the numbers are legitimately
            # new, so publish them instead of freezing the directory.
            index_args.append("--force")

        # Programs first: --fetch needs the page cache (a fresh clone has none), and
        # the expansion lever below queues the members of the index this writes.
        index_code = groupings.main(index_args, on_refusal=refusal.append)
        if index_code == 2:
            rate_limited = True
            print("[nightly] the program fetch was rate-limited; keeping the current index")
        elif index_code == 1:
            # The rebuild looked stale (fewer programs, or one that lost ratings or
            # courses). Do not publish it, and do not stop the night: the crawl and
            # scores are still useful, and the published index stays what it was.
            index_refused = True
            detail = refusal[0] if refusal else "reason unknown"
            print(f"[nightly] the program index was refused ({detail}); keeping the current one")
        elif index_code != 0:
            return done(env, started, FAILED, "the program index rebuild failed")

        if options.offline:
            print("[nightly] offline: skipping the source expansion")
        else:
            # Instructor profiles are a catalogue, not a curriculum: one scored
            # course handed over 455 unrelated slugs, most of them other publishers'
            # courses. Programs are the bounded, deliberate lever, so they are what
            # runs unattended; `--instructors` stays available by hand.
            try:
                grown = expand.main(["--write", "--programs"])
            except Exception as error:  # noqa: BLE001 - discovery is an input, not a prerequisite
                print(f"[nightly] the expansion failed: {error}")
                grown = 1
            if grown != 0:
                print("[nightly] crawling the sources we already have")

            # The course sitemap holds ~23,000 slugs and the crawl can read far faster
            # than program expansion supplies them. Sampling it decides which courses
            # the budget spends itself on; the cache refreshes itself weekly (one
            # request) so new courses reach the queue without a manual `--refresh`.
            if options.new_courses:
                try:
                    added = add.main(["--courses", str(options.new_courses)])
                except Exception as error:  # noqa: BLE001 - discovery is an input
                    print(f"[nightly] course sampling failed: {error}")
                    added = 1
                if added != 0:
                    print("[nightly] crawling the sources we already have")

            # Guided Projects: a small, separate queue. Discovery reads the sitemap
            # (cached, so at most one request) and appends what is missing; the crawl
            # below reads `--project-limit` of them, so they neither starve behind
            # the course queue nor take its budget.
            if options.project_limit:
                try:
                    found = add.main(["--projects", str(options.project_limit)])
                except Exception as error:  # noqa: BLE001 - discovery is an input
                    print(f"[nightly] project discovery failed: {error}")
                    found = 1
                if found != 0:
                    print("[nightly] crawling the sources we already have")

        argv = ["--offline"] if options.offline else []
        if options.limit:
            argv += ["--limit", str(options.limit)]
        # Always passed, including 0: omitting it means "no cap", which is not the
        # same as "read no new courses". Zero has to mean zero here too.
        argv += ["--new-limit", str(options.new_courses)]
        # Always passed, including 0: without the flag the crawler falls back to one
        # shared budget, and queued projects would quietly spend course slots. Zero
        # has to mean zero for "0 disables them" to be true.
        argv += ["--project-limit", str(options.project_limit)]
        if crawl.main(argv) != 0:
            return done(env, started, FAILED, "the crawl exited non-zero")

        # Derived from text already stored, so it costs no request; re-deriving every
        # run means an improved detector re-tags the back catalogue, not just new reads.
        if language.main(["--write"]) != 0:
            return done(env, started, FAILED, "the language pass exited non-zero")

        for module in (logos, logo_hires):
            if module.main([]) != 0:
                return done(env, started, FAILED, f"{module.__name__} exited non-zero")

        synced = subprocess.run(("node", "web/scripts/sync-data.mjs"), cwd=REPO)
        if synced.returncode != 0:
            return done(env, started, FAILED, "copying the data into the site failed")

        after = load_scores()
        # Coverage is read from the sitemap caches and the files just written. An
        # offline run may have no cache and must not fetch, so it goes without.
        coverage = None
        if not options.offline:
            try:
                coverage = completeness.build()
            except Exception as error:  # noqa: BLE001 - a report must not fail a crawl
                print(f"[nightly] coverage skipped: {error}")
        new_paths = [path for path in changed() if path not in baseline]
        summary = diff_summary(before, after)
        rate_limited = rate_limited or summary["rate_limited"]
        decision = decide(
            new_paths, summary, crawl.summarize(before), rehearsal=options.no_git
        )
        refusal_detail = refusal[0] if refusal else "reason unknown"
        if index_refused and decision.code == OK:
            # Commit the night's data, but say out loud that the index was not
            # refreshed: a silent refusal is how a directory stalls unseen.
            decision = Decision(
                PARTIAL, f"program index refused: {refusal_detail}", alert=decision.alert
            )
        elif index_refused and decision.code == NOTHING:
            return done(
                env,
                started,
                PARTIAL,
                f"program index refused: {refusal_detail}",
            )

        commit_hash = None
        pr_url = None
        if decision.commit and options.no_git:
            # A rehearsal: the pipeline ran for real, but the data stays in the
            # working tree so nothing is pushed from a clone being edited.
            print("[nightly] rehearsal: the data is left uncommitted")
        elif decision.commit:
            branch = f"{BRANCH_PREFIX}{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M')}"
            try:
                git("switch", "-c", branch)
                commit_hash = commit(
                    [path for path in new_paths if allowed(path)],
                    commit_message(summary),
                    commit_body(summary, decision),
                )
            except GitError as error:
                return done(env, started, GIT, f"commit failed: {error}", summary=summary)
            if not options.no_push:
                try:
                    push(env, branch)
                except (GitError, KeyError) as error:
                    # The crawl's output is already in the state volume, so this is
                    # not a lost night: the next run publishes it. Partial, not git.
                    return done(
                        env,
                        started,
                        PARTIAL,
                        f"crawl kept, publish pending: {error}",
                        summary=summary,
                        commit_hash=commit_hash,
                        rate_limited=rate_limited,
                    )
                try:
                    pr_url = open_pull_request(
                        env,
                        branch,
                        "Nightly crawl",
                        pr_body(summary, decision, started[:10], coverage),
                    )
                    for number in close_superseded(env, branch):
                        print(f"[nightly] closed #{number}, superseded by {branch}")
                except Exception as error:  # noqa: BLE001 - the push already landed
                    print(f"[nightly] the pull request was not opened: {error}")

        if report.site:
            print("[nightly] the deployed data has a problem:")
            for problem in report.site:
                print(f"[nightly]   ! {problem}")

        return done(
            env,
            started,
            decision.code,
            decision.reason,
            summary=summary,
            commit_hash=commit_hash,
            pr_url=pr_url,
            rate_limited=rate_limited,
            alert=decision.alert,
        )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m starisk.nightly",
        description="One unattended crawl: smoke, discover, crawl, gate, commit, PR.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="check config, connectivity and the live pages; write nothing",
    )
    parser.add_argument(
        "--env-file",
        metavar="PATH",
        help="read the dotenv file instead of exporting it (host runs only)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"course fetches per run (default {DEFAULT_LIMIT}; 0 means uncapped)",
    )
    parser.add_argument(
        "--new-courses",
        type=int,
        default=DEFAULT_NEW_COURSES,
        dest="new_courses",
        help=(
            "new courses read per run; the rest of --limit refreshes the oldest "
            f"records (default {DEFAULT_NEW_COURSES}; 0 stops growing the corpus)"
        ),
    )
    parser.add_argument(
        "--discover-limit",
        type=int,
        default=groupings.DISCOVER_PER_RUN,
        dest="discover_limit",
        help=(
            "programs discovered per run, across both sitemaps "
            f"(default {groupings.DISCOVER_PER_RUN})"
        ),
    )
    parser.add_argument(
        "--fetch-limit",
        type=int,
        default=groupings.FETCH_PER_RUN,
        dest="fetch_limit",
        help=(
            "program pages fetched per run, 0 for no cap "
            f"(default {groupings.FETCH_PER_RUN})"
        ),
    )
    parser.add_argument(
        "--project-limit",
        type=int,
        default=DEFAULT_PROJECT_LIMIT,
        dest="project_limit",
        help=(
            "Guided Projects discovered and read per run "
            f"(default {DEFAULT_PROJECT_LIMIT}; 0 disables them)"
        ),
    )
    parser.add_argument("--no-push", action="store_true", help="commit on the branch, do not push")
    parser.add_argument(
        "--no-git",
        action="store_true",
        help="run on the current checkout without committing or pushing",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="re-parse cached pages instead of making requests",
    )
    parser.add_argument(
        "--no-cooldown",
        action="store_true",
        help="run even if the previous run was rate-limited",
    )
    parser.add_argument(
        "--force-index",
        action="store_true",
        help="publish the program index even if the rebuild looks stale",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    return run(parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
