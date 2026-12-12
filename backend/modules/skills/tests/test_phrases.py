import math
import random
from copy import deepcopy

import pytest

from modules.skills import services


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C++ and Python", {"cpp", "python"}),
        ("C+", set()),
        ("in R,", {"r"}),
        ("React", set()),
        ("storage", set()),
        ("rag and PYTHON", {"rag", "python"}),
        ("large language models", {"llm"}),
        ("large\nlanguage\nmodels", {"llm"}),
        ("largelanguage models", set()),
        ("xC++ C++x R2 _R R_", set()),
        ("", set()),
    ],
)
def test_tag_matches_literal_aliases_on_token_boundaries(text, expected):
    skills = [
        services.SkillDef("cpp", "C plus plus", ("C++",)),
        services.SkillDef("python", "Python", ("Python",)),
        services.SkillDef("r", "R language", ("R",)),
        services.SkillDef("rag", "Retrieval augmented generation", ("RAG",)),
        services.SkillDef("llm", "LLM", ("large language models",)),
    ]
    assert services.tag(text, skills) == expected


def test_tag_returns_each_id_once_and_ignores_empty_aliases():
    skills = [services.SkillDef("r", "R language", ("R", "r", "", " "))]
    assert services.tag("R and r", skills) == {"r"}
    assert services.tag("R language", []) == set()
    assert services.tag("unrelated", skills) == set()


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("  Large Language Models. ", "large language models"),
        ("LLMs", "llm"),
        ("GPUs", "gpu"),
        ("LLMs and GPUs", "llm and gpu"),
        ("LLMS", "llms"),
        ("AWS", "aws"),
        ("class", "class"),
        ("Kubernetes", "kubernetes"),
        ("analysis", "analysis"),
        ("status", "status"),
        ("gas", "gas"),
        ("...Deep\n  Learning!!!", "deep learning"),
        ("Models and vectors", "models and vectors"),
        ("  C++  ", "c++"),
        (" (C#). ", "c#"),
        ("Node.js", "node.js"),
        ("...Node.js...", "node.js"),
        ("", ""),
        (" ... ", ""),
        ("S", "s"),
    ],
)
def test_normalize_phrase(phrase, expected):
    assert services.normalize_phrase(phrase) == expected


def test_cluster_phrases_uses_cosine_and_inclusive_threshold():
    phrases = ["first", "boundary", "other", "scaled"]
    vectors = [[1, 0], [3, 4], [0, 1], [2, 0]]
    expected = [["first", "boundary", "scaled"], ["other"]]
    assert services.cluster_phrases(phrases, vectors, threshold=0.6) == expected
    assert services.cluster_phrases(phrases, vectors, threshold=0.6) == expected


def test_cluster_phrases_compares_with_heads_not_other_members():
    # Neighbors have cosine .8, but the first and third have cosine .28.
    assert services.cluster_phrases(
        ["head", "neighbor", "neighbor of neighbor"],
        [[1, 0], [4, 3], [7, 24]],
        threshold=0.8,
    ) == [["head", "neighbor"], ["neighbor of neighbor"]]


def test_cluster_phrases_joins_first_matching_head():
    assert services.cluster_phrases(
        ["first", "second", "both"], [[1, 0], [0, 1], [3, 4]], threshold=0.6
    ) == [["first", "both"], ["second"]]


def test_cluster_phrases_default_threshold_and_zero_vectors():
    assert services.cluster_phrases(
        ["head", "below", "above", "zero"],
        [[1, 0], [4, 3], [12, 5], [0, 0]],
    ) == [["head", "above"], ["below"], ["zero"]]
    assert services.cluster_phrases([], []) == []


@pytest.mark.parametrize("scale", [1e-200, 1e200])
def test_cluster_phrases_handles_extreme_nonzero_vector_magnitudes(scale):
    assert services.cluster_phrases(
        ["head", "same direction", "orthogonal"],
        [[scale, 0], [scale, 0], [0, scale]],
    ) == [["head", "same direction"], ["orthogonal"]]


@pytest.mark.parametrize(
    ("phrases", "vectors"),
    [(["missing"], []), ([], [[1]]), (["a", "b"], [[1], [1, 2]])],
)
def test_cluster_phrases_rejects_mismatched_lengths(phrases, vectors):
    with pytest.raises(ValueError):
        services.cluster_phrases(phrases, vectors)


def _legacy_cluster_phrases(phrases, vectors, threshold):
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
            # Equivalence is required only outside the approved boundary band.
            assert abs(similarity - threshold) > 1e-9
            if similarity >= threshold:
                cluster.append(phrase)
                break
        else:
            clusters.append([phrase])
            heads.append((vector, norm))
    return clusters


@pytest.mark.parametrize("threshold", [0.25, 0.6, 0.85])
def test_cluster_phrases_matches_seeded_legacy_reference(threshold):
    rng = random.Random(20261206)
    phrases = [f"phrase {index}" for index in range(300)]
    vectors = []
    for index in range(300):
        if index % 5 == 4:
            vector = [value + rng.gauss(0, 0.01) for value in vectors[index - 4]]
        else:
            vector = [rng.gauss(0, 1) for _ in range(32)]
        vectors.append(vector)

    expected = _legacy_cluster_phrases(phrases, vectors, threshold)
    assert any(len(cluster) > 1 for cluster in expected)
    assert services.cluster_phrases(phrases, vectors, threshold) == expected


@pytest.mark.parametrize(
    ("cosine", "expected"),
    [
        (0.6 + 1e-6, [["head", "phrase"]]),
        (0.6 - 1e-6, [["head"], ["phrase"]]),
        (0.6, [["head", "phrase"]]),
    ],
)
def test_cluster_phrases_threshold_boundary_band(cosine, expected):
    vector = [3, 4] if cosine == 0.6 else [cosine, math.sqrt(1.0 - cosine**2)]
    assert (
        services.cluster_phrases(
            ["head", "phrase"],
            [[1.0, 0.0], vector],
            threshold=0.6,
        )
        == expected
    )


def test_cluster_phrases_prefers_first_head_over_more_similar_head():
    assert services.cluster_phrases(
        ["first", "second", "both"],
        [[1.0, 0.0], [0.0, 1.0], [3, 4]],
        threshold=0.6,
    ) == [["first", "both"], ["second"]]


@pytest.mark.parametrize(
    "vectors",
    [
        [[0.0, 0.0], [1.0, 0.0]],
        [[1.0, 0.0], [0.0, 0.0]],
        [[0.0, 0.0], [0.0, 0.0]],
        [[], []],
    ],
)
@pytest.mark.parametrize("threshold", [0.0, 0.85])
def test_cluster_phrases_zero_phrase_and_head_similarity(vectors, threshold):
    expected = [["first", "second"]] if threshold == 0 else [["first"], ["second"]]
    assert services.cluster_phrases(["first", "second"], vectors, threshold) == expected


@pytest.mark.parametrize("scale", [1e308, 5e-324])
def test_cluster_phrases_normalizes_multicomponent_extreme_magnitudes(scale):
    assert services.cluster_phrases(
        ["head", "same direction", "partial direction", "orthogonal"],
        [
            [scale] * 4 + [0.0] * 4,
            [scale] * 4 + [0.0] * 4,
            [scale] * 2 + [0.0] * 6,
            [0.0] * 4 + [scale] * 4,
        ],
    ) == [["head", "same direction"], ["partial direction"], ["orthogonal"]]


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf])
@pytest.mark.parametrize("position", [0, 1])
def test_cluster_phrases_rejects_nonfinite_components(value, position):
    vectors = [[1.0, 0.0], [1.0, 0.0]]
    vectors[position][1] = value
    with pytest.raises(ValueError):
        services.cluster_phrases(["first", "second"], vectors)


@pytest.mark.parametrize("phrases", [[], ["only"], ["head", "member", "other"]])
def test_cluster_phrases_preserves_inputs_and_returns_plain_lists(phrases):
    vectors = [[1.0, 0.0], [2.0, 0.0], [0.0, 1.0]][: len(phrases)]
    original_phrases = phrases.copy()
    original_vectors = deepcopy(vectors)

    result = services.cluster_phrases(phrases, vectors)

    assert phrases == original_phrases
    assert vectors == original_vectors
    assert type(result) is list
    assert all(type(cluster) is list for cluster in result)
    assert all(type(phrase) is str for cluster in result for phrase in cluster)
