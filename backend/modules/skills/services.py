import math
import re
import string
from dataclasses import dataclass, replace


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
    clusters = []
    heads = []
    for phrase, vector in zip(phrases, vectors):
        norm = math.hypot(*vector)
        for cluster, (head, head_norm) in zip(clusters, heads):
            similarity = (
                sum((a / norm) * (b / head_norm) for a, b in zip(vector, head))
                if norm and head_norm
                else 0.0
            )
            if similarity >= threshold:
                cluster.append(phrase)
                break
        else:
            clusters.append([phrase])
            heads.append((vector, norm))
    return clusters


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
        label = "not enough data"
        tagged = item.recent_tagged + item.prior_tagged
        if item.recent_total and item.prior_total and tagged >= min_count:
            difference = (
                item.recent_tagged / item.recent_total
                - item.prior_tagged / item.prior_total
            )
            growth = max(0.0, min(1.0, difference * 10 + 0.5))
            pooled = tagged / (item.recent_total + item.prior_total)
            se = math.sqrt(
                pooled * (1 - pooled) * (1 / item.recent_total + 1 / item.prior_total)
            )
            z = difference / se if se else 0.0
            label = "rising" if z >= 1.96 else "falling" if z <= -1.96 else "flat"
        values = {
            "demand": item.tagged / item.total if item.total else 0.0,
            "growth": growth,
            "gap": 1 - item.coverage if item.coverage is not None else 0.5,
            "expert": 0.0,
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
