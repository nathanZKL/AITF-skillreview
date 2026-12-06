from dataclasses import FrozenInstanceError
from itertools import permutations

import pytest

from modules.skills import services

# (recent, recent_total, prior, prior_total, min_count, z, label); the cases and
# labels mirror test_scoring.py::test_growth_floor_windows_labels_and_zero_
# standard_error.
# z is None when the floor or an empty window blocks the test.
GROWTH_CASES = [
    # p = .15, se = sqrt(.15 * .85 * .02), z = .1 / se.
    (20, 100, 10, 100, 5, 1.98030, "rising"),
    (10, 100, 20, 100, 5, -1.98030, "falling"),
    # p = .055, se = sqrt(.055 * .945 * .02), z = .01 / se.
    (6, 100, 5, 100, 5, 0.31016, "flat"),
    (4, 100, 0, 100, 5, None, "not enough data"),
    # p = .025, se = sqrt(.025 * .975 * .02), z = .05 / se.
    (5, 100, 0, 100, 5, 2.26455, "rising"),
    (0, 0, 10, 100, 5, None, "not enough data"),
    (10, 100, 0, 0, 5, None, "not enough data"),
    (0, 0, 0, 0, 5, None, "not enough data"),
    (0, 100, 0, 100, 5, None, "not enough data"),
    # Pooled p is 0 or 1, so se is 0 and z is defined as 0.
    (0, 100, 0, 100, 0, 0.0, "flat"),
    (100, 100, 100, 100, 5, 0.0, "flat"),
    # Both shares are .2, so the difference is 0.
    (20, 100, 10, 50, 5, 0.0, "flat"),
]


def row(key, employer, month, *clusters):
    return services.MentionRow(key, employer, month, frozenset(clusters))


def mc(month, mentions, employers, total):
    return services.MonthCounts(month, mentions, frozenset(employers), total)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("MentionRow", ("k", "a", "2024-01", frozenset())),
        ("MonthCounts", ("2024-01", 0, frozenset(), 0)),
        ("GrowthStats", (None, "flat")),
        ("BarResult", (False, False, None, [], 0, 0)),
    ],
)
def test_trend_records_are_frozen(name, args):
    obj = getattr(services, name)(*args)
    first_field = next(iter(obj.__dataclass_fields__))
    with pytest.raises(FrozenInstanceError):
        setattr(obj, first_field, "changed")


# monthly_counts


def test_monthly_counts_counts_mentions_employers_and_total():
    rows = [
        row("3", "a", "2024-01"),
        row("2", "b", "2024-01", "y", "x"),
        row("1", "a", "2024-01", "x"),
    ]
    # The cluster-free row still counts toward the month total of 3.
    assert services.monthly_counts(rows) == {
        "x": [mc("2024-01", 2, {"a", "b"}, 3)],
        "y": [mc("2024-01", 1, {"b"}, 3)],
    }


def test_monthly_counts_keys_are_sorted():
    rows = [row("1", "a", "2024-01", "z"), row("2", "a", "2024-01", "a")]
    assert list(services.monthly_counts(rows)) == ["a", "z"]


def test_monthly_counts_without_rows_or_clusters_is_empty():
    assert services.monthly_counts([]) == {}
    assert services.monthly_counts([row("1", "a", "2024-01")]) == {}


def test_monthly_counts_fills_gaps_across_a_year_boundary():
    rows = [
        row("1", "a", "2023-11", "x"),
        row("2", "b", "2023-12"),
        row("3", "a", "2024-02", "y"),
    ]
    # Both clusters span 2023-11..2024-02; 2024-01 has no postings so total is 0.
    assert services.monthly_counts(rows) == {
        "x": [
            mc("2023-11", 1, {"a"}, 1),
            mc("2023-12", 0, set(), 1),
            mc("2024-01", 0, set(), 0),
            mc("2024-02", 0, set(), 1),
        ],
        "y": [
            mc("2023-11", 0, set(), 1),
            mc("2023-12", 0, set(), 1),
            mc("2024-01", 0, set(), 0),
            mc("2024-02", 1, {"a"}, 1),
        ],
    }


def test_monthly_counts_cap_drops_the_largest_keys_for_any_input_order():
    rows = [
        row("k3", "a", "2024-01", "x"),
        row("k1", "a", "2024-01", "y"),
        row("k2", "a", "2024-01"),
    ]
    # k3 is over the cap of 2, so its mention of x vanishes but x stays a key.
    expected = {
        "x": [mc("2024-01", 0, set(), 2)],
        "y": [mc("2024-01", 1, {"a"}, 2)],
    }
    for ordering in permutations(rows):
        assert services.monthly_counts(list(ordering), cap=2) == expected


def test_monthly_counts_cap_applies_per_employer_and_month():
    rows = [
        *(row(f"j{i}", "a", "2024-01", "x") for i in range(3)),
        row("jb", "b", "2024-01", "x"),
        *(row(f"f{i}", "a", "2024-02", "x") for i in range(3)),
    ]
    # a keeps 2 per month; b's single row is untouched.
    assert services.monthly_counts(rows, cap=2) == {
        "x": [mc("2024-01", 3, {"a", "b"}, 3), mc("2024-02", 2, {"a"}, 2)]
    }


def test_monthly_counts_default_cap_is_20():
    rows = [row(f"k{i:02d}", "a", "2024-01") for i in range(1, 21)]
    rows.append(row("k21", "a", "2024-01", "x"))
    assert services.monthly_counts(rows) == {"x": [mc("2024-01", 0, set(), 20)]}


@pytest.mark.parametrize("month", ["2024-1", "202401"])
def test_monthly_counts_rejects_malformed_month(month):
    with pytest.raises(ValueError):
        services.monthly_counts([row("1", "a", month, "x")])


# growth_stats


@pytest.mark.parametrize(
    ("recent", "recent_total", "prior", "prior_total", "minimum", "z", "label"),
    GROWTH_CASES,
)
def test_growth_stats_z_and_label(
    recent, recent_total, prior, prior_total, minimum, z, label
):
    got = services.growth_stats(
        recent, recent_total, prior, prior_total, min_count=minimum
    )
    assert got.label == label
    if z is None:
        assert got.z is None
    else:
        assert got.z == pytest.approx(z, abs=1e-4)


def test_growth_stats_default_min_count_is_5():
    assert services.growth_stats(2, 100, 2, 100) == services.GrowthStats(
        None, "not enough data"
    )
    assert services.growth_stats(3, 100, 2, 100).z is not None


@pytest.mark.parametrize(
    ("recent", "recent_total", "prior", "prior_total", "minimum", "z", "label"),
    GROWTH_CASES,
)
def test_score_growth_label_equals_growth_stats_label(
    recent, recent_total, prior, prior_total, minimum, z, label
):
    counts = services.SkillCounts(
        "skill", 30, 200, recent, recent_total, prior, prior_total, None
    )
    weights = {"demand": 0.4, "growth": 0.2, "gap": 0.3, "expert": 0.1}
    scored = services.score([counts], weights, min_count=minimum)[0]
    stats = services.growth_stats(
        recent, recent_total, prior, prior_total, min_count=minimum
    )
    assert scored.growth_label == stats.label


# bursts


def spiked(spikes, base=2, high=20, n=36):
    return [high if i in spikes else base for i in range(n)]


def test_bursts_flags_exactly_the_planted_spike():
    # p0 = 126 / 3600 = .035, p1 = .07; each spike month saves about 10.9 nats
    # against a 3.6 nat (ln 36) entry cost, and each calm month costs 2.2 to stay.
    got = services.bursts(spiked({20, 21, 22}), [100] * 36)
    assert [i for i, burst in enumerate(got) if burst] == [20, 21, 22]
    assert len(got) == 36


def test_bursts_flat_series_has_no_burst():
    assert services.bursts([5] * 36, [100] * 36) == [False] * 36


def test_bursts_noisy_flat_series_has_no_burst():
    noisy = [5, 4, 6, 5, 3, 7, 5, 6, 4, 5, 5, 7, 3, 5, 6, 4, 5, 5]
    noisy += [7, 4, 3, 6, 5, 5, 4, 6, 7, 5, 3, 5, 4, 6, 5, 5, 7, 4]
    assert len(noisy) == 36
    assert services.bursts(noisy, [100] * 36) == [False] * 36


def test_bursts_zero_total_months_are_never_bursts():
    totals = [100] * 36
    totals[21] = 0  # inside the spike
    totals[23] = 0  # right after the spike
    counts = spiked({20, 22}, high=20)
    counts[21] = counts[23] = 0
    got = services.bursts(counts, totals)
    assert [i for i, burst in enumerate(got) if burst] == [20, 22]


def test_bursts_high_gamma_makes_entering_a_burst_too_costly():
    # Entry cost is 100 * ln 36, about 358, far above the 33 nats a spike saves.
    assert (
        services.bursts(spiked({20, 21, 22}), [100] * 36, gamma=100.0) == [False] * 36
    )


def test_bursts_is_deterministic():
    counts = spiked({10, 11})
    assert services.bursts(counts, [100] * 36) == services.bursts(counts, [100] * 36)


@pytest.mark.parametrize(
    ("counts", "totals"),
    [
        ([], []),
        ([0, 0, 0], [100, 100, 100]),
        ([3, 4], [0, 0]),
        ([5, 5, 5], [5, 5, 5]),  # p0 == 1
    ],
)
def test_bursts_degenerate_inputs_give_all_false(counts, totals):
    assert services.bursts(counts, totals) == [False] * len(counts)


def test_bursts_rejects_unequal_lengths():
    with pytest.raises(ValueError):
        services.bursts([1, 2], [100])


# candidate_bar


def month_name(i):
    year, month = divmod(i, 12)
    return f"{2022 + year}-{month + 1:02d}"


def series(mentions, totals=None, employers=None):
    """Consecutive months from 2022-01; default 3 employers once mentions >= 3."""
    totals = totals or [100] * len(mentions)
    employers = employers or [{f"e{j}" for j in range(min(m, 3))} for m in mentions]
    return [
        mc(month_name(i), m, e, t)
        for i, (m, e, t) in enumerate(zip(mentions, employers, totals))
    ]


# Burst-only: 24 months, base 2 of 100, equal spikes of 20 at months -9 and -3.
def burst_only():
    return series(spiked({15, 21}, n=24))


# z-only: 24 months of 1000; 4% early, 3% for months -12..-7, 5% for the last 6.
def z_only():
    return series([40] * 12 + [30] * 6 + [50] * 6, [1000] * 24)


# Neither: 24 months of 1000 at a constant 4%.
def flat():
    return series([40] * 24, [1000] * 24)


def test_bar_burst_branch_with_low_z():
    # Both 6 month windows hold 5 * 2 + 20 = 30 mentions, so z = 0.
    got = services.candidate_bar(burst_only(), "known")
    assert got.z == pytest.approx(0.0)
    assert got.burst_months == [month_name(15), month_name(21)]
    assert got.emerging is True
    assert got.passes is True
    assert (got.postings_12m, got.employers_12m) == (60, 3)


def test_bar_z_branch_without_burst():
    # recent .05 vs prior .03: p = .04, se = sqrt(.04 * .96 * 2 / 6000), z = .02 / se.
    # At 5% the burst state (p1 = .08) still costs more than the base state.
    got = services.candidate_bar(z_only(), "known")
    assert got.z == pytest.approx(5.59017, abs=1e-4)
    assert got.burst_months == []
    assert got.emerging is True
    assert got.passes is True
    assert got.postings_12m == 480


def test_bar_known_with_neither_branch_fails():
    got = services.candidate_bar(flat(), "known")
    assert got.z == pytest.approx(0.0)
    assert got.burst_months == []
    assert got.emerging is False
    assert got.passes is False
    assert got.postings_12m == 480


def test_bar_gap_passes_without_emerging():
    flat = series([1] * 12, employers=[{f"e{i % 4}"} for i in range(12)])
    got = services.candidate_bar(flat, "gap")
    assert (got.z, got.burst_months, got.emerging) == (pytest.approx(0.0), [], False)
    assert got.passes is True
    assert (got.postings_12m, got.employers_12m) == (12, 4)


def test_bar_new_passes_only_when_emerging():
    assert services.candidate_bar(z_only(), "new").passes is True
    assert services.candidate_bar(burst_only(), "new").passes is True
    assert services.candidate_bar(flat(), "new").passes is False


def test_bar_alias_review_never_passes():
    got = services.candidate_bar(z_only(), "alias_review")
    assert got.emerging is True
    assert got.postings_12m >= 5 and got.employers_12m >= 3
    assert got.passes is False
    assert services.candidate_bar(flat(), "alias_review").passes is False


def gate_series(employers):
    """A 12 month series with one mention per entry, and the given employers."""
    mentions = [1] * len(employers) + [0] * (12 - len(employers))
    names = [{e} for e in employers] + [set()] * (12 - len(employers))
    return series(mentions, employers=names)


@pytest.mark.parametrize(
    ("employers", "postings", "distinct", "passes"),
    [
        (["a", "b", "a", "b", "a"], 5, 2, False),  # too few employers
        (["a", "b", "c", "a"], 4, 3, False),  # too few postings
        (["a", "b", "c", "a", "b"], 5, 3, True),
    ],
)
def test_bar_count_gate(employers, postings, distinct, passes):
    got = services.candidate_bar(gate_series(employers), "gap")
    assert (got.postings_12m, got.employers_12m) == (postings, distinct)
    assert got.passes is passes


def test_bar_gate_thresholds_are_configurable():
    got = services.candidate_bar(
        gate_series(["a", "b"]), "gap", min_postings=2, min_employers=2
    )
    assert got.passes is True


def test_bar_counts_only_the_last_12_months():
    # Two old months with 10 mentions each from employers x, y, z fall outside.
    mentions = [10, 10] + [1] * 12
    employers = [{"x", "y", "z"}] * 2 + [{"a"}] * 12
    got = services.candidate_bar(series(mentions, employers=employers), "gap")
    assert (got.postings_12m, got.employers_12m) == (12, 1)
    assert got.passes is False


def test_bar_short_series_is_never_emerging():
    mentions = [2] * 8 + [30, 30, 30]
    got = services.candidate_bar(series(mentions), "known")
    # The burst is still reported, but 11 months cannot be emerging.
    assert got.z is None
    assert got.burst_months == [month_name(i) for i in (8, 9, 10)]
    assert got.emerging is False
    assert got.passes is False


def test_bar_zero_total_months_give_no_burst_and_no_error():
    totals = [100] * 24
    totals[20] = totals[21] = 0
    mentions = spiked({19, 22}, n=24)
    mentions[20] = mentions[21] = 0
    got = services.candidate_bar(series(mentions, totals), "known")
    assert got.burst_months == [month_name(19), month_name(22)]


def test_bar_z_is_none_when_a_recent_window_has_no_postings():
    mentions = [3] * 6 + [0] * 6
    totals = [100] * 6 + [0] * 6
    got = services.candidate_bar(series(mentions, totals), "known")
    assert got.z is None
    assert got.burst_months == []
    assert got.emerging is False


def test_bar_z_is_none_below_the_growth_floor():
    mentions = [1, 1, 1, 1] + [0] * 8
    got = services.candidate_bar(series(mentions), "known")
    assert got.z is None
    assert got.emerging is False


def test_bar_empty_series():
    assert services.candidate_bar([], "gap") == services.BarResult(
        False, False, None, [], 0, 0
    )


@pytest.mark.parametrize("status", ["bogus", "", "Gap"])
def test_bar_rejects_unknown_status(status):
    with pytest.raises(ValueError):
        services.candidate_bar(flat(), status)
