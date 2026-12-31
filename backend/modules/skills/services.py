import math
import re
import string
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from functools import cache
from pathlib import Path

import numpy as np
import spacy
from spacy.matcher import PhraseMatcher
from spacy.tokens import Doc


@dataclass(frozen=True)
class SkillDef:
    id: str
    name: str
    aliases: tuple[str, ...]


@dataclass(frozen=True)
class SkillCounts:
    skill_id: str
    tagged: int
    total: int
    recent_tagged: int
    recent_total: int
    prior_tagged: int
    prior_total: int
    coverage: float | None
    expert: float | None = None


@dataclass(frozen=True)
class ScoreRow:
    skill_id: str
    demand: float
    growth: float
    gap: float
    expert: float
    total: float
    rank: int
    growth_label: str


@dataclass(frozen=True)
class Move:
    skill_id: str
    rank_a: int
    rank_b: int
    changed_parts: list[str]


@dataclass(frozen=True)
class MentionRow:
    key: str
    employer: str
    month: str
    cluster_ids: frozenset[str]


@dataclass(frozen=True)
class MonthCounts:
    month: str
    mentions: int
    employers: frozenset[str]
    total: int


@dataclass(frozen=True)
class GrowthStats:
    z: float | None
    label: str


@dataclass(frozen=True)
class BarResult:
    passes: bool
    emerging: bool
    z: float | None
    burst_months: list[str]
    postings_12m: int
    employers_12m: int


def tag(text: str, skills: list[SkillDef]) -> set[str]:
    matched = set()
    for skill in skills:
        for alias in skill.aliases:
            words = alias.split()
            if not words:
                continue
            pattern = r"(?<!\w)" + r"\s+".join(map(re.escape, words)) + r"(?!\w)"
            if re.search(pattern, text, re.IGNORECASE):
                matched.add(skill.id)
                break
    return matched


def normalize_phrase(p: str) -> str:
    punctuation = string.punctuation.replace("+", "").replace("#", "")
    words = p.strip(string.whitespace + punctuation).split()
    return " ".join(
        (word[:-1] if re.fullmatch(r"[A-Z]{2,}s", word) else word).lower()
        for word in words
    )


def cluster_phrases(
    phrases: list[str], vectors: list[list[float]], threshold: float = 0.85
) -> list[list[str]]:
    if len(phrases) != len(vectors):
        raise ValueError("phrases and vectors must have equal lengths")
    if vectors and any(len(vector) != len(vectors[0]) for vector in vectors):
        raise ValueError("vectors must have equal dimensions")
    if not vectors:
        return []

    normalized = np.array(vectors, dtype=np.float64)
    if not np.isfinite(normalized).all():
        raise ValueError("vectors must contain only finite values")
    # Scale before taking norms to handle both huge and subnormal finite rows.
    scales = np.max(np.abs(normalized), axis=1, keepdims=True, initial=0.0)
    np.divide(normalized, scales, out=normalized, where=scales != 0)
    norms = np.linalg.norm(normalized, axis=1, keepdims=True)
    np.divide(normalized, norms, out=normalized, where=norms != 0)

    clusters = []
    heads = np.empty((min(16, len(vectors)), normalized.shape[1]), dtype=np.float64)
    for phrase, vector in zip(phrases, normalized):
        count = len(clusters)
        matches = np.flatnonzero(heads[:count] @ vector >= threshold)
        if matches.size:
            clusters[matches[0]].append(phrase)
        else:
            if count == len(heads):
                expanded = np.empty(
                    (2 * len(heads), normalized.shape[1]), dtype=np.float64
                )
                expanded[:count] = heads
                heads = expanded
            heads[count] = vector
            clusters.append([phrase])
    return clusters


def growth_stats(
    recent_tagged: int,
    recent_total: int,
    prior_tagged: int,
    prior_total: int,
    min_count: int = 5,
) -> GrowthStats:
    tagged = recent_tagged + prior_tagged
    if not (recent_total and prior_total) or tagged < min_count:
        return GrowthStats(None, "not enough data")
    difference = recent_tagged / recent_total - prior_tagged / prior_total
    pooled = tagged / (recent_total + prior_total)
    se = math.sqrt(pooled * (1 - pooled) * (1 / recent_total + 1 / prior_total))
    z = difference / se if se else 0.0
    return GrowthStats(
        z, "rising" if z >= 1.96 else "falling" if z <= -1.96 else "flat"
    )


def score(
    counts: list[SkillCounts], weights: dict[str, float], min_count: int = 5
) -> list[ScoreRow]:
    parts = ("demand", "growth", "gap", "expert")
    if weights.keys() != set(parts):
        raise ValueError("weights must contain demand, growth, gap and expert")
    if any(
        type(value) not in (int, float) or not 0 <= value <= 1
        for value in weights.values()
    ):
        raise ValueError("weights must be finite numbers between 0 and 1")
    if not math.isclose(sum(weights.values()), 1.0, rel_tol=0, abs_tol=1e-9):
        raise ValueError("weights must sum to 1.0")

    rows = []
    for item in counts:
        growth = 0.5
        label = growth_stats(
            item.recent_tagged,
            item.recent_total,
            item.prior_tagged,
            item.prior_total,
            min_count,
        ).label
        if label != "not enough data":
            difference = (
                item.recent_tagged / item.recent_total
                - item.prior_tagged / item.prior_total
            )
            growth = max(0.0, min(1.0, difference * 10 + 0.5))
        values = {
            "demand": item.tagged / item.total if item.total else 0.0,
            "growth": growth,
            "gap": 1 - item.coverage if item.coverage is not None else 0.5,
            "expert": item.expert or 0.0,
        }
        total = sum(weights[part] * values[part] for part in parts)
        rows.append(
            ScoreRow(
                skill_id=item.skill_id,
                **{part: round(value, 6) for part, value in values.items()},
                total=round(total, 6),
                rank=0,
                growth_label=label,
            )
        )
    rows.sort(key=lambda row: (-row.total, row.skill_id))
    return [replace(row, rank=rank) for rank, row in enumerate(rows, start=1)]


def compare(a: list[ScoreRow], b: list[ScoreRow]) -> list[Move]:
    before = {row.skill_id: row for row in a}
    after = {row.skill_id: row for row in b}
    if before.keys() != after.keys():
        raise ValueError("score lists must contain the same skills")
    moves = []
    for skill_id in sorted(before):
        old, new = before[skill_id], after[skill_id]
        changed = [
            part
            for part in ("demand", "growth", "gap", "expert")
            if round(getattr(old, part), 6) != round(getattr(new, part), 6)
        ]
        if old.rank != new.rank or changed:
            moves.append(Move(skill_id, old.rank, new.rank, changed))
    return moves


_RECOGNIZED = re.compile(
    r"requirements|qualifications|responsibilities|what you(?:'ll| will) do"
    r"|(?:what )?you have|skills|tech stack"
)


_BULLET = re.compile(r"(?:[-*\u2022]|\d{1,2}[.)])(?:\s+|$)")


def _heading(line: str) -> bool | None:
    # None: not a heading; otherwise whether it is a recognized one.
    name = line.replace("\u2019", "'").strip("#*_: \t").lower()
    recognized = bool(_RECOGNIZED.fullmatch(name))
    # Explicit markup is a heading at any length; the word limit is for bare lines.
    if re.match(r"#+\s", line) or re.fullmatch(r"(\*\*|__).+\1", line):
        return recognized
    if len(line.split()) <= 8 and (recognized or line.endswith(":")):
        return recognized
    return None


def evidence_sentences(text: str) -> list[str]:
    everything, kept = [], []
    found = in_kept = False
    item = None
    for raw in text.splitlines():
        line = raw.strip()
        recognized = _heading(line) if line else None
        if recognized is not None:
            in_kept = recognized
            found = found or recognized
        if not line or recognized is not None:
            item = None
            continue
        bullet = _BULLET.match(line)
        if bullet or item is None:
            # A bullet starts a new item; other lines continue a wrapped one.
            item = [line[bullet.end() :] if bullet else line]
            everything.append(item)
            if in_kept:
                kept.append(item)
        else:
            item.append(line)
    sentences = []
    for item in kept if found else everything:
        for part in re.split(r"(?<=[.!?])\s+", " ".join(item)):
            part = " ".join(part.split())
            if part:
                sentences.append(part)
    return sentences


def drop_boilerplate(
    postings: list[tuple[str, list[str]]], min_repeats: int = 3
) -> list[list[str]]:
    def norm(sentence: str) -> str:
        return " ".join(sentence.lower().split())

    counts = Counter(
        (employer, norm(sentence))
        for employer, sentences in postings
        for sentence in {norm(s) for s in sentences}
    )
    return [
        [s for s in sentences if counts[(employer, norm(s))] < min_repeats]
        for employer, sentences in postings
    ]


@cache
def _nlp():
    return spacy.blank("en")


def _doc(text: str) -> Doc:
    # Word runs and single punctuation marks, so boundaries match tag's \w rule.
    tokens = list(re.finditer(r"\w+|[^\w\s]", text))
    return Doc(
        _nlp().vocab,
        words=[t.group() for t in tokens],
        spaces=[text[t.end() : t.end() + 1].isspace() for t in tokens],
    )


def dictionary_match(sentences: list[str], entries: list[SkillDef]) -> list[set[str]]:
    ids = defaultdict(set)
    for entry in entries:
        for alias in entry.aliases:
            alias = " ".join(alias.split()).lower()
            if alias:
                ids[alias].add(entry.id)
    matcher = PhraseMatcher(_nlp().vocab, attr="LOWER")
    for alias in sorted(ids):
        matcher.add(alias, [_doc(alias)])
    results = []
    for sentence in sentences:
        doc = _doc(" ".join(sentence.split()))
        text = doc.text
        found = set()
        for match_id, start, end in matcher(doc):
            span = doc[start:end]
            alias = _nlp().vocab.strings[match_id]
            before = text[span.start_char - 1 : span.start_char]
            after = text[span.end_char : span.end_char + 1]
            # The spacing must match too: "C + +" is not "C++".
            if span.text.lower() == alias and not re.search(r"\w", before + after):
                found |= ids[alias]
        results.append(found)
    return results


def monthly_counts(
    rows: list[MentionRow], cap: int = 20
) -> dict[str, list[MonthCounts]]:
    if any(not re.fullmatch(r"\d{4}-\d{2}", row.month) for row in rows):
        raise ValueError("month must look like YYYY-MM")
    if not rows:
        return {}
    groups = defaultdict(list)
    for row in rows:
        groups[(row.employer, row.month)].append(row)
    kept = [
        row
        for group in groups.values()
        for row in sorted(group, key=lambda r: r.key)[:cap]
    ]
    totals = Counter(row.month for row in kept)
    mentions = defaultdict(Counter)
    employers = defaultdict(lambda: defaultdict(set))
    for row in kept:
        for cluster in row.cluster_ids:
            mentions[cluster][row.month] += 1
            employers[cluster][row.month].add(row.employer)
    first, last = min(row.month for row in rows), max(row.month for row in rows)
    months = []
    year, month = int(first[:4]), int(first[5:])
    while f"{year:04d}-{month:02d}" <= last:
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    clusters = sorted({c for row in rows for c in row.cluster_ids})
    return {
        cluster: [
            MonthCounts(
                m,
                mentions[cluster][m],
                frozenset(employers[cluster][m]),
                totals[m],
            )
            for m in months
        ]
        for cluster in clusters
    }


def bursts(
    counts: list[int], totals: list[int], s: float = 2.0, gamma: float = 1.0
) -> list[bool]:
    if len(counts) != len(totals):
        raise ValueError("counts and totals must have equal lengths")
    n = len(counts)
    if not n or not sum(totals) or sum(counts) in (0, sum(totals)):
        return [False] * n
    p0 = sum(counts) / sum(totals)
    probs = (p0, min(s * p0, 0.9999))
    up = gamma * math.log(n)

    def cost(p: float, r: int, d: int) -> float:
        return -(r * math.log(p) + (d - r) * math.log(1 - p)) if d else 0.0

    best = (0.0, math.inf)
    back = []
    for r, d in zip(counts, totals):
        # Ties go to state 0: flags are True only when state 1 is strictly cheaper.
        down = best[1] < best[0]
        stay = best[1] < best[0] + up
        back.append((down, stay))
        best = (
            min(best) + cost(probs[0], r, d),
            min(best[0] + up, best[1]) + cost(probs[1], r, d),
        )
    state = int(best[1] < best[0])
    states = []
    for down, stay in reversed(back):
        states.append(state)
        state = int(stay) if state else int(down)
    states.reverse()
    return [bool(state) and d > 0 for state, d in zip(states, totals)]


def candidate_bar(
    series: list[MonthCounts],
    status: str,
    min_postings: int = 5,
    min_employers: int = 3,
) -> BarResult:
    if status not in {"known", "gap", "new", "alias_review"}:
        raise ValueError("unknown status")
    if not series:
        return BarResult(False, False, None, [], 0, 0)
    last12 = series[-12:]
    postings = sum(m.mentions for m in last12)
    employers = len(frozenset().union(*(m.employers for m in last12)))
    gate = postings >= min_postings and employers >= min_employers
    z = None
    if len(series) >= 12:
        recent, prior = series[-6:], series[-12:-6]
        z = growth_stats(
            sum(m.mentions for m in recent),
            sum(m.total for m in recent),
            sum(m.mentions for m in prior),
            sum(m.total for m in prior),
        ).z
    flags = bursts([m.mentions for m in series], [m.total for m in series])
    emerging = len(series) >= 12 and (any(flags[-6:]) or (z is not None and z >= 1.96))
    passes = gate and status != "alias_review" and (emerging or status == "gap")
    burst_months = [m.month for m, flag in zip(series, flags) if flag]
    return BarResult(passes, emerging, z, burst_months, postings, employers)


def load_config(config_dir: Path) -> None:
    from . import pipeline

    pipeline.load_config(config_dir)


def skills_for(department_id: int, ids: list[int] | None = None) -> list[dict]:
    """The department's skills, best first, with the latest run's effective numbers."""
    from . import queries

    return queries.skills_for(department_id, ids)


def skill_evidence(skill_id: int, run_id: int, limit: int | None = None) -> dict:
    """Postings of the run tagged with the skill, as the ingest module serves them."""
    from . import queries

    return queries.skill_evidence(skill_id, run_id, limit)


def latest_basis(department_id: int) -> dict:
    """{run_id, settings_version, syllabus_state} of the latest succeeded run."""
    from . import basis

    return basis.latest_basis(department_id)


def skill_labels(department_id: int, ids) -> dict[int, dict]:
    """{id: {id, key, name, status}} of the department's skills in `ids`; one query."""
    from .models import Skill

    rows = Skill.objects.filter(department_id=department_id, pk__in=list(ids))
    return {row["id"]: row for row in rows.values("id", "key", "name", "status")}


def lock_skills(ids: list[int]) -> dict[int, str]:
    """Lock the skills in id order inside the caller's transaction; {id: status}.

    Callers that also lock their own rows take those first, then these. Every
    writer locks skills by id with no_key: a full lock would wait on, and can
    deadlock with, the key share a new row referencing a skill takes.
    """
    from .models import Skill

    rows = Skill.objects.select_for_update(no_key=True).filter(pk__in=list(ids))
    rows = rows.order_by("id")
    return dict(rows.values_list("id", "status"))
