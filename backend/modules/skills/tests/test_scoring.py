from dataclasses import replace
from itertools import permutations

import pytest

from modules.skills import services

WEIGHTS = {"demand": 0.4, "growth": 0.2, "gap": 0.3, "expert": 0.1}


def test_score_matches_hand_computed_parts_and_total():
    counts = services.SkillCounts("skill", 25, 100, 20, 100, 10, 100, 0.25)
    # .4 * .25 + .2 * 1 + .3 * .75 = .525; pooled z is about 1.9803.
    assert services.score([counts], WEIGHTS) == [
        services.ScoreRow("skill", 0.25, 1.0, 0.75, 0.0, 0.525, 1, "rising")
    ]


def test_score_rounds_total_after_calculating_from_unrounded_parts():
    counts = services.SkillCounts("skill", 1, 3, 1, 10, 1, 10, 27 / 28)
    # (2/5)*(1/3) + (1/5)*(1/2) + (3/10)*(1/28) = 41/168.
    # Rounding the parts first would incorrectly produce .244047.
    assert services.score([counts], WEIGHTS) == [
        services.ScoreRow(
            "skill", 0.333333, 0.5, 0.035714, 0.0, 0.244048, 1, "not enough data"
        )
    ]


@pytest.mark.parametrize(
    ("recent", "recent_total", "prior", "prior_total", "minimum", "growth", "label"),
    [
        (20, 100, 10, 100, 5, 1.0, "rising"),
        (10, 100, 20, 100, 5, 0.0, "falling"),
        (6, 100, 5, 100, 5, 0.6, "flat"),
        (4, 100, 0, 100, 5, 0.5, "not enough data"),
        (5, 100, 0, 100, 5, 1.0, "rising"),
        (0, 0, 10, 100, 5, 0.5, "not enough data"),
        (10, 100, 0, 0, 5, 0.5, "not enough data"),
        (0, 0, 0, 0, 5, 0.5, "not enough data"),
        (0, 100, 0, 100, 5, 0.5, "not enough data"),
        (0, 100, 0, 100, 0, 0.5, "flat"),
        (100, 100, 100, 100, 5, 0.5, "flat"),
        (20, 100, 10, 50, 5, 0.5, "flat"),
    ],
)
def test_growth_floor_windows_labels_and_zero_standard_error(
    recent, recent_total, prior, prior_total, minimum, growth, label
):
    counts = services.SkillCounts(
        "skill", 30, 200, recent, recent_total, prior, prior_total, None
    )
    row = services.score([counts], WEIGHTS, min_count=minimum)[0]
    assert row.growth == growth
    assert row.growth_label == label
    assert row.gap == 0.5
    assert row.expert == 0.0


def test_score_total_zero_gives_zero_demand():
    counts = services.SkillCounts("empty", 0, 0, 0, 0, 0, 0, None)
    assert services.score([counts], WEIGHTS) == [
        services.ScoreRow("empty", 0.0, 0.5, 0.5, 0.0, 0.25, 1, "not enough data")
    ]
    assert services.score([], WEIGHTS) == []


@pytest.mark.parametrize(
    "weights",
    [
        {**WEIGHTS, "demand": 0.5},
        {"demand": 1.0},
        {**WEIGHTS, "unknown": 0.0},
        {**WEIGHTS, "demand": float("nan")},
        {"demand": -0.1, "growth": 0.5, "gap": 0.5, "expert": 0.1},
    ],
)
def test_score_rejects_invalid_weights_even_with_empty_counts(weights):
    with pytest.raises(ValueError):
        services.score([], weights)


def test_score_is_deterministic_under_input_permutations_and_breaks_ties_by_id():
    counts = [
        services.SkillCounts("b", 1, 3, 0, 0, 0, 0, None),
        services.SkillCounts("a", 1, 3, 0, 0, 0, 0, None),
        services.SkillCounts("c", 2, 3, 0, 0, 0, 0, None),
    ]
    expected = [
        services.ScoreRow("c", 0.666667, 0.5, 0.5, 0.0, 0.516667, 1, "not enough data"),
        services.ScoreRow("a", 0.333333, 0.5, 0.5, 0.0, 0.383333, 2, "not enough data"),
        services.ScoreRow("b", 0.333333, 0.5, 0.5, 0.0, 0.383333, 3, "not enough data"),
    ]
    for ordering in permutations(counts):
        assert services.score(list(ordering), WEIGHTS) == expected
        assert (
            services.score(list(ordering), dict(reversed(WEIGHTS.items()))) == expected
        )
    assert services.score(counts, WEIGHTS) == services.score(counts, WEIGHTS)
    assert counts[0].skill_id == "b"


def test_score_ranks_on_rounded_totals():
    counts = [
        services.SkillCounts("b", 5000001, 10000000, 0, 0, 0, 0, None),
        services.SkillCounts("a", 5000000, 10000000, 0, 0, 0, 0, None),
    ]
    rows = services.score(counts, WEIGHTS)
    assert [(row.skill_id, row.total, row.rank) for row in rows] == [
        ("a", 0.45, 1),
        ("b", 0.45, 2),
    ]


def test_changing_one_skills_counts_preserves_every_other_skills_parts():
    counts = [
        services.SkillCounts("a", 50, 100, 25, 50, 25, 50, 0.5),
        services.SkillCounts("b", 30, 100, 15, 50, 15, 50, 0.5),
        services.SkillCounts("c", 10, 100, 5, 50, 5, 50, 0.5),
    ]
    before = services.score(counts, WEIGHTS)
    changed = [
        *counts[:2],
        replace(counts[2], tagged=80, recent_tagged=45, prior_tagged=35),
    ]
    after = services.score(changed, WEIGHTS)
    before_parts = {row.skill_id: row for row in before}
    for row in after:
        if row.skill_id != "c":
            assert (
                replace(row, rank=before_parts[row.skill_id].rank)
                == before_parts[row.skill_id]
            )
    assert services.compare(before, after) == [
        services.Move("a", 1, 2, []),
        services.Move("b", 2, 3, []),
        services.Move("c", 3, 1, ["demand", "growth"]),
    ]


def test_compare_reports_rank_only_moves_sorted_by_skill_id():
    a = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    b = replace(a, skill_id="b", rank=2)
    assert services.compare([b, a], [replace(a, rank=2), replace(b, rank=1)]) == [
        services.Move("a", 1, 2, []),
        services.Move("b", 2, 1, []),
    ]


@pytest.mark.parametrize("part", ["demand", "growth", "gap", "expert"])
def test_compare_reports_each_changed_component_without_rank_move(part):
    row = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    assert services.compare([row], [replace(row, **{part: 0.8})]) == [
        services.Move("a", 1, 1, [part])
    ]


def test_compare_lists_all_changed_components_in_definition_order():
    row = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    changed = replace(row, demand=0.6, growth=0.6, gap=0.6, expert=0.1)
    assert services.compare([row], [changed]) == [
        services.Move("a", 1, 1, ["demand", "growth", "gap", "expert"])
    ]


def test_compare_identical_lists_and_empty_lists_have_no_moves():
    row = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    assert services.compare([row], [row]) == []
    assert services.compare([], []) == []


def test_compare_uses_rounded_components_and_ignores_total_and_label():
    row = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    changed = replace(row, demand=0.50000001, total=0.9, growth_label="rising")
    assert services.compare([row], [changed]) == []


@pytest.mark.parametrize("other_ids", [[], ["b"], ["a", "b"]])
def test_compare_rejects_mismatched_skill_sets(other_ids):
    row = services.ScoreRow("a", 0.5, 0.5, 0.5, 0.0, 0.45, 1, "flat")
    with pytest.raises(ValueError):
        services.compare([row], [replace(row, skill_id=key) for key in other_ids])
