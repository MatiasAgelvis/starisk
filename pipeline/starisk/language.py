"""Tag each record with the language of the text we already store.

Course pages do not carry the language of instruction — the program pages do
("Taught in English", "Taught in French (AI Dubbing)"), the course pages do not — so
this reads `title` + `description` instead. That is the language of the *listing*,
which is not the same claim as the language of the audio, and the site must not
print it as one.

Stdlib only, in two steps:

- Script first: Japanese kana, Han, Hangul, Arabic, Hebrew, Greek, Thai, Devanagari,
  Cyrillic. A script with enough characters decides on its own; Ukrainian is told
  apart from Russian by its own letters.
- Then stopwords, for the Latin-script languages that share our alphabet. A
  language is named only when the winner beats the runner-up by a clear margin.

Anything without that margin is left untagged. An absent `language` means "we could
not tell", never "English" — the site treats a missing field as unknown, and the
filter only hides what it positively knows is something else.

    cd pipeline
    python3 -m starisk.language            # report, write nothing
    python3 -m starisk.language --write     # tag data/scores.json
"""

from __future__ import annotations

import argparse
import collections
import json
import re

# Ordered: kana before Han so a Japanese page is not filed as Chinese.
SCRIPTS = (
    ("ja", re.compile(r"[\u3040-\u30ff]")),
    ("zh", re.compile(r"[\u4e00-\u9fff]")),
    ("ko", re.compile(r"[\uac00-\ud7af]")),
    ("ar", re.compile(r"[\u0600-\u06ff]")),
    ("he", re.compile(r"[\u0590-\u05ff]")),
    ("el", re.compile(r"[\u0370-\u03ff]")),
    ("th", re.compile(r"[\u0e00-\u0e7f]")),
    ("hi", re.compile(r"[\u0900-\u097f]")),
)
CYRILLIC = re.compile(r"[\u0400-\u04ff]")
UKRAINIAN_ONLY = re.compile(r"[іїєґІЇЄҐ]")

STOPWORDS = {
    "en": (
        "the",
        "and",
        "with",
        "this",
        "that",
        "you",
        "your",
        "course",
        "learn",
        "from",
        "will",
        "plus",
    ),
    "es": (
        "que",
        "para",
        "con",
        "como",
        "una",
        "los",
        "las",
        "del",
        "más",
        "puedes",
        "curso",
        "sobre",
        "proyecto",
        "aprenderás",
        "podrás",
        "tus",
        "este",
        "esta",
    ),
    "pt": (
        "você",
        "não",
        "uma",
        "com",
        "para",
        "como",
        "mais",
        "curso",
        "das",
        "dos",
        "aulas",
        "sobre",
        "que",
        "projeto",
        "seu",
        "sua",
        "este",
        "esta",
    ),
    "fr": (
        "pour",
        "avec",
        "comme",
        "une",
        "les",
        "des",
        "plus",
        "cours",
        "vous",
        "dans",
        "est",
        "que",
        "mais",
        "non",
    ),
    "de": ("und", "der", "die", "das", "mit", "für", "nicht", "ein", "eine", "kurs", "werden"),
    "it": ("che", "per", "con", "come", "una", "gli", "non", "più", "corso", "della", "sono"),
    "nl": ("het", "een", "van", "voor", "met", "niet", "zijn", "deze", "cursus"),
    # Indonesian and Turkish are Latin-script and carry no shared function words
    # with the rest, so a handful of high-frequency particles is enough. "de" and
    # "en" are deliberately absent from Turkish: they are everyone's, and a word
    # nobody else lists would have counted at full weight.
    "id": (
        "dan",
        "yang",
        "untuk",
        "dengan",
        "adalah",
        "ini",
        "itu",
        "akan",
        "dari",
        "tidak",
        "kita",
        "anda",
        "bisa",
    ),
    "tr": ("bir", "için", "ile", "gibi", "olarak", "daha", "çok", "bu", "şey", "kadar", "ve"),
    "hu": ("az", "és", "hogy", "nem", "egy", "van", "vagy", "minden", "ezt", "meg", "tanfolyam"),
}

# `\b` is Unicode-aware on `str` patterns, so "más" and "você" match as words.
_PATTERNS = {
    code: re.compile(r"\b(?:" + "|".join(words) + r")\b") for code, words in STOPWORDS.items()
}

# A word two languages share cannot separate them: "para", "como", "sobre" and
# "curso" are Spanish *and* Portuguese. Counting them for both is what left a
# plainly Spanish course untagged — es 13, pt 7, no margin. So a word is worth as
# much as it is distinctive: full weight when one language uses it, a third when
# two do, nothing when more.
_SHARED = collections.Counter(word for words in STOPWORDS.values() for word in set(words))
_WEIGHT = {word: 3 if count == 1 else 1 if count == 2 else 0 for word, count in _SHARED.items()}


def _matches(lowered: str) -> dict[str, list[str]]:
    return {code: pattern.findall(lowered) for code, pattern in _PATTERNS.items()}


def _scores(lowered: str) -> dict[str, int]:
    return {code: sum(_WEIGHT[word] for word in words) for code, words in _matches(lowered).items()}


# Characters before a script decides on its own. Deliberately conservative: a
# missing tag is fine, a wrong one is a claim the site would repeat.
SCRIPT_MIN = 3
# A language is named when at least this many *distinct* words point at it, the
# weighted total clears `WORD_MIN`, and it beats the runner-up by `WORD_MARGIN`.
# Distinct words matter because the weights are x3: without this, one "course" or
# "learn" would be enough to call a record English.
WORD_MIN_DISTINCT = 2
WORD_MIN = 3
# The winner must beat the runner-up by 3/2. Two languages sharing function words
# (Spanish and Portuguese above all) mean a clean text still scores something for
# its neighbour; at 2x, obviously Portuguese descriptions came out untagged.
WORD_MARGIN_NUM = 3
WORD_MARGIN_DEN = 2
MAX_TEXT = 4000


def detect(title: str | None = None, description: str | None = None) -> str | None:
    """A BCP-47 primary subtag (`es`), or None when the text does not say."""
    text = " ".join(part for part in (title, description) if part)[:MAX_TEXT]
    if not text.strip():
        return None

    for code, pattern in SCRIPTS:
        if len(pattern.findall(text)) >= SCRIPT_MIN:
            return code

    if CYRILLIC.search(text):
        return "uk" if UKRAINIAN_ONLY.search(text) else "ru"

    lowered = text.lower()
    matches = _matches(lowered)
    scores = {code: sum(_WEIGHT[word] for word in words) for code, words in matches.items()}
    ranked = sorted(scores.values(), reverse=True)
    if ranked[0] < WORD_MIN or ranked[0] * WORD_MARGIN_DEN < ranked[1] * WORD_MARGIN_NUM:
        return None
    best = max(scores, key=lambda code: (scores[code], code))
    return best if len(set(matches[best])) >= WORD_MIN_DISTINCT else None


def tag(scores: dict) -> tuple[int, int]:
    """Set `language` on every record. Returns `(tagged, changed)`."""
    tagged = changed = 0
    for record in scores.values():
        if not isinstance(record, dict):
            continue
        code = detect(record.get("title"), record.get("description"))
        if code is None:
            # Absent, not null: the key means "tagged", and a missing one means we
            # could not tell. Writing nulls would double the size for no more truth.
            if record.pop("language", None) is not None:
                changed += 1
            continue
        tagged += 1
        if record.get("language") != code:
            record["language"] = code
            changed += 1
    return tagged, changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m starisk.language",
        description="Tag records with the language of their listing text.",
    )
    parser.add_argument("--write", action="store_true", help="write data/scores.json")
    options = parser.parse_args(argv)

    # `crawl` imports `detect` from this module, so its helpers come in lazily to keep
    # the import graph acyclic.
    from .crawl import SCORES_PATH, write_atomic

    scores = json.loads(SCORES_PATH.read_text(encoding="utf-8"))
    before = sum(1 for record in scores.values() if isinstance(record, dict) and record.get("language"))
    tagged, changed = tag(scores)

    counts = collections.Counter(
        record["language"]
        for record in scores.values()
        if isinstance(record, dict) and record.get("language")
    )
    summary = ", ".join(f"{code} {count}" for code, count in counts.most_common())
    print(f"language: {tagged} of {len(scores)} tagged ({summary or 'none'})")
    print(f"untagged: {len(scores) - tagged} | changed this run: {changed}")

    if options.write and changed:
        write_atomic(SCORES_PATH, scores)
        print(f"wrote {SCORES_PATH} ({before} tagged before)")
    elif not changed:
        print("nothing to change.")
    else:
        print("report only, re-run with --write to store it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
