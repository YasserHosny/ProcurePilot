"""The supplier or product an analyst question names, found in the workspace's own catalogue
(PPS-273).

Deterministic and in code, like the period resolver: the intent model returns ids only when a
question carries one, and people type names. Matched on normalised text (Arabic letter forms,
diacritics, digits and case fold together; `matching.rfq_fit.normalise_text`), best match first:

1. the whole name, or one of the product's confirmed aliases;
2. the name without its bracketed part («أرز بسمتي (كيس 10 كجم)» → «أرز بسمتي»);
3. a run of the name's words with a word of 4+ letters that no other name has («الذهبي» of
   «الذهبي للتموين»; a word every supplier's name shares names none of them);
4. failing those, a close misspelling of the name without its bracketed part.

Every entry that ties for the best match is returned; more than one is ambiguous and the answer
asks which, it never picks one.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from procurepilot_api.modules.matching.rfq_fit import normalise_text, trigram_similarity

_WORD = re.compile(r"[^\W_]+", flags=re.UNICODE)
_BRACKETED = re.compile(r"\([^()]*\)|\[[^\[\]]*\]")
_MIN_WORD = 4
_TYPO_SIMILARITY = Decimal("0.6")


@dataclass(frozen=True)
class CatalogueEntry:
    """A supplier or product of the workspace: its id, display name and other wordings."""

    id: UUID
    name: str
    aliases: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Mention:
    """Where a question names catalogue entries: one entry is a match, several are ambiguous."""

    phrase: str
    entries: tuple[CatalogueEntry, ...]


def find_mention(text: str, catalogue: Sequence[CatalogueEntry]) -> Mention | None:
    """The best-matching entries `text` names, or None if it names none."""
    question = _words(text)
    if not question:
        return None

    owners: dict[tuple[str, ...], set[UUID]] = {}
    for entry in catalogue:
        for run in _all_runs(entry):
            owners.setdefault(run, set()).add(entry.id)
    best: tuple[int, int] = (0, 0)  # (rule, letters matched): higher is better
    found: dict[UUID, tuple[CatalogueEntry, str]] = {}
    for entry in catalogue:
        score, phrase = _best_match(question, entry, owners)
        if score > best:
            best, found = score, {entry.id: (entry, phrase)}
        elif score == best and score > (0, 0):
            found[entry.id] = (entry, phrase)

    if not found:
        return _misspelling(question, catalogue)
    # An ambiguity names the shortest phrase they share; a single match names its own.
    phrase = min((p for _e, p in found.values()), key=len)
    return Mention(phrase=phrase, entries=tuple(e for e, _p in found.values()))


def _best_match(
    question: list[str], entry: CatalogueEntry, owners: dict[tuple[str, ...], set[UUID]]
) -> tuple[tuple[int, int], str]:
    whole = [_words(entry.name), *(_words(alias) for alias in entry.aliases)]
    stem = _words(_BRACKETED.sub(" ", entry.name))
    for rule, forms in ((3, whole), (2, [stem])):
        hits = [form for form in forms if form and _contains(question, form)]
        if hits:
            longest = max(hits, key=_letters)
            return (rule, _letters(longest)), " ".join(longest)
    parts = [
        part
        for form in whole + [stem]
        for part in _runs(form)
        if any(len(word) >= _MIN_WORD and not word.isdigit() for word in part)
        and owners.get(tuple(part)) == {entry.id}
        and _contains(question, part)
    ]
    if parts:
        longest = max(parts, key=_letters)
        return (1, _letters(longest)), " ".join(longest)
    return (0, 0), ""


def _misspelling(question: list[str], catalogue: Sequence[CatalogueEntry]) -> Mention | None:
    best = _TYPO_SIMILARITY
    found: list[tuple[CatalogueEntry, str]] = []
    for entry in catalogue:
        stem = _words(_BRACKETED.sub(" ", entry.name))
        if not stem:
            continue
        for start in range(len(question) - len(stem) + 1):
            window = question[start : start + len(stem)]
            similarity = trigram_similarity(" ".join(window), " ".join(stem))
            if similarity > best:
                best, found = similarity, [(entry, " ".join(window))]
            elif similarity == best and similarity > _TYPO_SIMILARITY and entry not in [
                e for e, _p in found
            ]:
                found.append((entry, " ".join(window)))
    if not found:
        return None
    return Mention(phrase=found[0][1], entries=tuple(e for e, _p in found))


def _all_runs(entry: CatalogueEntry) -> set[tuple[str, ...]]:
    forms = [_words(entry.name), _words(_BRACKETED.sub(" ", entry.name))]
    forms += [_words(alias) for alias in entry.aliases]
    return {tuple(run) for form in forms for run in _runs(form)}


def _words(text: str) -> list[str]:
    return _WORD.findall(normalise_text(text))


def _letters(words: list[str]) -> int:
    return sum(len(word) for word in words)


def _runs(words: list[str]) -> list[list[str]]:
    return [words[i:j] for i in range(len(words)) for j in range(i + 1, len(words) + 1)]


def _contains(haystack: list[str], needle: list[str]) -> bool:
    size = len(needle)
    return any(haystack[i : i + size] == needle for i in range(len(haystack) - size + 1))
