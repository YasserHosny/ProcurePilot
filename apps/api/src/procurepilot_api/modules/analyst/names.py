"""The supplier or product an analyst question names, found in the workspace's own catalogue
(PPS-273).

Deterministic and in code, like the period resolver: the intent model returns ids only when a
question carries one, and people type names. Matched on normalised text (Arabic letter forms,
diacritics, digits and case fold together; `matching.rfq_fit.normalise_text`), best match first:

1. the whole name, or one of the product's confirmed aliases;
2. the name without its bracketed part («أرز بسمتي (كيس 10 كجم)» → «أرز بسمتي»);
3. a run of the name's words with a word of 4+ letters that no other name has and that isn't one
   of the words questions are asked with («الذهبي» of «الذهبي للتموين»; «spend» of «Spend
   Solutions» names nothing);
4. failing those, a close misspelling of the name without its bracketed part.

A bracketed pack the question gives («(20 kg)») must be the product's own: otherwise only the
product's whole name or an alias can match it. Every entry that ties for the best match is
returned, and so is every entry the question names separately («Acme and Continental Foods»); the
answer then asks which, it never picks one.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from uuid import UUID

from procurepilot_api.modules.matching.rfq_fit import normalise_text, trigram_similarity

_WORD = re.compile(r"[^\W_]+", flags=re.UNICODE)
_BRACKETED = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]")
_MIN_WORD = 4
_TYPO_SIMILARITY = Decimal("0.6")
# Words a question is asked with, never a name on their own (normalised, en + ar).
_QUESTION_WORDS = frozenset(
    normalise_text(word)
    for word in (
        "spend spent spending saving savings saved save cost costs total much many what which "
        "with from have about this last month quarter year week today supplier suppliers vendor "
        "vendors order orders purchase purchases quote quotes quotation quotations status stock "
        "risk score performance reliability reorder forecast product products item items "
        "الانفاق انفقنا انفقت التوفير وفرنا المورد الموردين الطلب الطلبات الشراء اوامر "
        "امر الشهر السنه العام الربع الاسبوع الماضي الماضيه الحالي هذا هذه كم مع على من في "
        "المنتج المنتجات المخزون التكلفه"
    ).split()
)


@dataclass(frozen=True)
class CatalogueEntry:
    """A supplier or product of the workspace: its id, display name and other wordings."""

    id: UUID
    name: str
    aliases: tuple[str, ...] = field(default=())


@dataclass(frozen=True)
class Mention:
    """Where a question names catalogue entries: one entry is a match; several are either one
    phrase that fits them all, or (`separate`) several names given apart."""

    phrase: str
    entries: tuple[CatalogueEntry, ...]
    separate: bool = False


@dataclass(frozen=True)
class _Hit:
    entry: CatalogueEntry
    score: tuple[int, int]  # (rule, letters matched): higher is better
    phrase: str
    span: range  # the question's words it covers


def find_mention(text: str, catalogue: Sequence[CatalogueEntry]) -> Mention | None:
    """The best-matching entries `text` names, or None if it names none."""
    question = _words(text)
    if not question:
        return None
    packs = {normalise_text(m) for m in _bracketed(text)}
    owners: dict[tuple[str, ...], set[UUID]] = {}
    for entry in catalogue:
        for run in _all_runs(entry):
            owners.setdefault(run, set()).add(entry.id)

    hits = [
        hit
        for entry in catalogue
        if (hit := _best_match(question, packs, entry, owners)) is not None
    ]
    if not hits:
        return _misspelling(question, packs, catalogue)
    best = max(hit.score for hit in hits)
    top = [hit for hit in hits if hit.score == best]
    # Another name the question gives apart from the best one: ask about each, don't drop it.
    apart = [
        hit
        for hit in hits
        if hit not in top
        and hit.score[0] >= 2
        and not any(set(hit.span) & set(t.span) for t in top)
    ]
    if apart:
        chosen = sorted(top + apart, key=lambda h: h.span.start)  # as the question gives them
        return Mention(
            phrase=", ".join(h.phrase for h in chosen),
            entries=tuple(h.entry for h in chosen),
            separate=True,
        )
    # An ambiguity names the shortest phrase they share; a single match names its own.
    return Mention(
        phrase=min((h.phrase for h in top), key=len), entries=tuple(h.entry for h in top)
    )


def _best_match(
    question: list[str],
    packs: set[str],
    entry: CatalogueEntry,
    owners: dict[tuple[str, ...], set[UUID]],
) -> _Hit | None:
    whole = [_words(entry.name), *(_words(alias) for alias in entry.aliases)]
    hit = _longest(question, entry, 3, [form for form in whole if form])
    if hit is not None:
        return hit
    if _other_pack(packs, entry):
        return None  # the question asks for another pack of this product
    stem = _words(_BRACKETED.sub(" ", entry.name))
    hit = _longest(question, entry, 2, [stem] if stem else [])
    if hit is not None:
        return hit
    parts = [
        part
        for form in whole + [stem]
        for part in _runs(form)
        if any(
            len(word) >= _MIN_WORD and not word.isdigit() and word not in _QUESTION_WORDS
            for word in part
        )
        and owners.get(tuple(part)) == {entry.id}
    ]
    return _longest(question, entry, 1, parts)


def _longest(
    question: list[str], entry: CatalogueEntry, rule: int, forms: list[list[str]]
) -> _Hit | None:
    hits = [(form, at) for form in forms if (at := _find(question, form)) >= 0]
    if not hits:
        return None
    form, at = max(hits, key=lambda h: _letters(h[0]))
    return _Hit(entry, (rule, _letters(form)), " ".join(form), range(at, at + len(form)))


def _misspelling(
    question: list[str], packs: set[str], catalogue: Sequence[CatalogueEntry]
) -> Mention | None:
    best = _TYPO_SIMILARITY
    found: list[tuple[CatalogueEntry, str]] = []
    for entry in catalogue:
        stem = _words(_BRACKETED.sub(" ", entry.name))
        if not stem or _other_pack(packs, entry):
            continue
        for start in range(len(question) - len(stem) + 1):
            window = " ".join(question[start : start + len(stem)])
            similarity = trigram_similarity(window, " ".join(stem))
            if similarity > best:
                best, found = similarity, [(entry, window)]
            elif similarity == best and similarity > _TYPO_SIMILARITY:
                if all(e.id != entry.id for e, _w in found):
                    found.append((entry, window))
    if not found:
        return None
    return Mention(phrase=found[0][1], entries=tuple(e for e, _w in found))


def _other_pack(packs: set[str], entry: CatalogueEntry) -> bool:
    """The question gives a bracketed pack and it isn't one of `entry`'s."""
    own = {normalise_text(m) for m in _bracketed(entry.name)}
    return bool(packs and own and not packs & own)


def _bracketed(text: str) -> list[str]:
    return [a or b for a, b in _BRACKETED.findall(text)]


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


def _find(haystack: list[str], needle: list[str]) -> int:
    size = len(needle)
    if size == 0:
        return -1
    for i in range(len(haystack) - size + 1):
        if haystack[i : i + size] == needle:
            return i
    return -1
