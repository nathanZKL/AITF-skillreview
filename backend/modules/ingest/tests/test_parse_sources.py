import pytest

from modules.ingest import runs


def test_documented_shape_becomes_ordered_pairs():
    sources = {"greenhouse": ["stripe", "figma"], "lever": ["acme"], "hn": True}
    assert runs.parse_sources(sources) == [
        ("greenhouse", "stripe"),
        ("greenhouse", "figma"),
        ("lever", "acme"),
        ("hn", ""),
    ]


def test_empty_sources_give_no_pairs():
    assert runs.parse_sources({}) == []


def test_order_is_greenhouse_then_lever_then_hn_whatever_the_key_order():
    sources = {"hn": True, "lever": ["l"], "greenhouse": ["g"]}
    assert runs.parse_sources(sources) == [
        ("greenhouse", "g"),
        ("lever", "l"),
        ("hn", ""),
    ]


def test_hn_false_adds_nothing():
    assert runs.parse_sources({"hn": False}) == []


def test_same_name_may_appear_under_both_boards_and_companies():
    assert runs.parse_sources({"greenhouse": ["x"], "lever": ["x"]}) == [
        ("greenhouse", "x"),
        ("lever", "x"),
    ]


@pytest.mark.parametrize("value", [[], None, "greenhouse", 1, ["greenhouse"]])
def test_non_object_is_rejected(value):
    with pytest.raises(ValueError, match="Job sources must be an object."):
        runs.parse_sources(value)


def test_unknown_key_is_rejected_by_name():
    with pytest.raises(ValueError) as error:
        runs.parse_sources({"indeed": ["x"]})
    assert str(error.value) == "Unknown job source: indeed."


def test_first_unknown_key_in_sorted_order_is_reported():
    with pytest.raises(ValueError) as error:
        runs.parse_sources({"zeta": 1, "indeed": 1, "greenhouse": ["a"]})
    assert str(error.value) == "Unknown job source: indeed."


@pytest.mark.parametrize("kind", ["greenhouse", "lever"])
@pytest.mark.parametrize("value", ["stripe", None, {"a": 1}, 5, True])
def test_names_must_be_given_as_a_list(kind, value):
    with pytest.raises(ValueError):
        runs.parse_sources({kind: value})


@pytest.mark.parametrize("kind", ["greenhouse", "lever"])
@pytest.mark.parametrize("name", [1, None, ["a"], {"a": 1}, b"a"])
def test_a_name_must_be_a_string(kind, name):
    with pytest.raises(ValueError):
        runs.parse_sources({kind: [name]})


@pytest.mark.parametrize("kind", ["greenhouse", "lever"])
@pytest.mark.parametrize(
    "name",
    [
        "evil.com",
        "a/b",
        "../x",
        "x?y",
        "x#y",
        "x@y",
        "x%2F",
        "a b",
        "",
        "a" * 101,
        "x\n",
    ],
)
def test_names_that_could_reach_another_host_or_path_are_rejected(kind, name):
    with pytest.raises(ValueError, match="invalid board or company name"):
        runs.parse_sources({kind: [name]})


def test_a_name_of_100_characters_is_accepted():
    name = "a" * 100
    assert runs.parse_sources({"lever": [name]}) == [("lever", name)]


@pytest.mark.parametrize("value", [1, 0, "true", "false", None, [], [True]])
def test_hn_must_be_exactly_true_or_false(value):
    with pytest.raises(ValueError, match="hn must be true or false."):
        runs.parse_sources({"hn": value})


@pytest.mark.parametrize("kind", ["greenhouse", "lever"])
def test_duplicate_names_are_rejected(kind):
    with pytest.raises(ValueError, match=f"Duplicate {kind} name"):
        runs.parse_sources({kind: ["a", "b", "a"]})


@pytest.mark.parametrize("kind", ["greenhouse", "lever"])
def test_duplicate_names_are_rejected_ignoring_case(kind):
    with pytest.raises(ValueError, match=f"Duplicate {kind} name"):
        runs.parse_sources({kind: ["Stripe", "stripe"]})
