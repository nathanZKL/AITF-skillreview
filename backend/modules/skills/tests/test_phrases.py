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
