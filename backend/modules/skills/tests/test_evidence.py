import pytest

from modules.skills import services


def test_evidence_keeps_only_sections_under_recognized_headings():
    text = "\n".join(
        [
            "Acme is hiring.",
            "## Requirements",
            "- 3 years of Python.",
            "- Knows node.js well! Likes SQL?",
            "About us:",
            "We are a startup.",
            "**What you'll do**",
            "Build things.",
        ]
    )
    # The intro and the "About us:" section are outside any recognized heading.
    assert services.evidence_sentences(text) == [
        "3 years of Python.",
        "Knows node.js well!",
        "Likes SQL?",
        "Build things.",
    ]


@pytest.mark.parametrize(
    "heading",
    [
        "Requirements",
        "## Requirements",
        "# requirements",
        "REQUIREMENTS:",
        "**Qualifications**",
        "__Responsibilities__",
        "What You'll Do",
        "What you'll do:",
        "What you’ll do",
        "what you will do",
        "What you have",
        "You have:",
        "Skills:",
        "Tech stack",
        "**Tech Stack**",
    ],
)
def test_evidence_recognizes_heading_forms(heading):
    assert services.evidence_sentences(f"Intro line\n{heading}\nPython") == ["Python"]


def test_evidence_unrecognized_heading_ends_a_kept_section():
    text = "Requirements\nPython\nAbout us:\nWe love pizza\n# Perks\nFree lunch"
    assert services.evidence_sentences(text) == ["Python"]


def test_evidence_second_recognized_heading_starts_a_new_kept_section():
    text = "Intro\nRequirements\nPython\nAbout us:\nPizza\nTech stack:\nRust"
    assert services.evidence_sentences(text) == ["Python", "Rust"]


def test_evidence_keeps_everything_without_recognized_heading():
    text = "Acme | Remote\n\nWe use Python. And SQL!\nAbout us:\nFounded 2020"
    # "About us:" is a heading, so it is dropped, but it filters nothing.
    assert services.evidence_sentences(text) == [
        "Acme | Remote",
        "We use Python.",
        "And SQL!",
        "Founded 2020",
    ]


def test_evidence_inline_text_after_colon_is_not_a_heading():
    # "Requirements: ..." has text after the colon, so it is a plain line.
    assert services.evidence_sentences("Requirements: Python, SQL") == [
        "Requirements: Python, SQL"
    ]


def test_evidence_long_colon_line_is_not_a_heading():
    # 12 words, over the 8 word limit, so the kept section continues.
    long_line = "This line has more than eight words and ends with a colon:"
    text = f"Requirements\nPython\n\n{long_line}\n\nSQL"
    assert services.evidence_sentences(text) == ["Python", long_line, "SQL"]


def test_evidence_explicit_markup_heading_of_any_length_ends_a_kept_section():
    for heading in (
        "## About the company and why you should join us",
        "**About the company and why you should join us today**",
    ):
        text = f"Requirements\nPython\n{heading}\nFree yoga and lunch."
        assert services.evidence_sentences(text) == ["Python"]


def test_evidence_joins_wrapped_lines_but_keeps_item_boundaries():
    text = "\n".join(
        [
            "Requirements:",
            "Experience with large",
            "language models. Knows SQL",
            "well.",
            "- Python and",
            "  PyTorch",
            "* Go",
            "1. Rust",
            "",
            "Docker",
        ]
    )
    assert services.evidence_sentences(text) == [
        "Experience with large language models.",
        "Knows SQL well.",
        "Python and PyTorch",
        "Go",
        "Rust",
        "Docker",
    ]


def test_wrapped_multi_word_alias_is_matched_end_to_end():
    skills = [services.SkillDef("llm", "LLM", ("large language models",))]
    sentences = services.evidence_sentences(
        "Requirements:\nExperience with large\nlanguage models."
    )
    assert services.dictionary_match(sentences, skills) == [{"llm"}]


def test_evidence_splits_sentences_but_not_inside_tokens():
    text = "Built it. Ran it! Did it? We use node.js daily."
    assert services.evidence_sentences(text) == [
        "Built it.",
        "Ran it!",
        "Did it?",
        "We use node.js daily.",
    ]


def test_evidence_strips_bullets_and_collapses_whitespace_keeping_case():
    text = "- Python\n* SQL\n•   Uses   Rust \t and  Go  "
    assert services.evidence_sentences(text) == ["Python", "SQL", "Uses Rust and Go"]


@pytest.mark.parametrize("text", ["", "   ", "\n \n", "Requirements", "Requirements\n"])
def test_evidence_without_content_gives_empty_list(text):
    assert services.evidence_sentences(text) == []


def test_drop_boilerplate_drops_at_three_postings_keeps_at_two():
    eeo = "We are an equal opportunity employer."
    perk = "Free snacks."
    postings = [
        ("a", [eeo, perk, "Python"]),
        ("a", [eeo, perk, "SQL"]),
        ("a", [eeo, "Rust"]),
    ]
    # eeo is in 3 of a's postings, perk in only 2.
    assert services.drop_boilerplate(postings) == [
        [perk, "Python"],
        [perk, "SQL"],
        ["Rust"],
    ]


def test_drop_boilerplate_min_repeats_is_configurable():
    postings = [("a", ["x", "y"]), ("a", ["x", "z"])]
    assert services.drop_boilerplate(postings, min_repeats=2) == [["y"], ["z"]]
    assert services.drop_boilerplate(postings) == [["x", "y"], ["x", "z"]]


def test_drop_boilerplate_counts_each_posting_once():
    # Three copies inside one posting, one other posting: 2 postings, kept.
    postings = [("a", ["x", "x", "x"]), ("a", ["x"])]
    assert services.drop_boilerplate(postings) == [["x", "x", "x"], ["x"]]
    # One employer, one posting repeating the sentence: still kept.
    assert services.drop_boilerplate([("a", ["x"] * 5)]) == [["x"] * 5]


def test_drop_boilerplate_counts_per_employer():
    s = "We value diversity."
    postings = [("a", [s]), ("b", [s]), ("c", [s])]
    assert services.drop_boilerplate(postings) == [[s], [s], [s]]
    # 2 + 2 across two employers is 4 overall but only 2 for each employer.
    postings = [("a", [s]), ("a", [s]), ("b", [s]), ("b", [s])]
    assert services.drop_boilerplate(postings) == [[s]] * 4


def test_drop_boilerplate_only_boilerplate_employer_loses_the_sentence():
    s = "Join us."
    postings = [("a", [s, "A1"]), ("b", [s, "B1"]), ("a", [s, "A2"]), ("a", [s, "A3"])]
    assert services.drop_boilerplate(postings) == [["A1"], [s, "B1"], ["A2"], ["A3"]]


def test_drop_boilerplate_matches_case_and_whitespace_variants():
    postings = [
        ("a", ["We are hiring", "Keep  Me"]),
        ("a", ["we ARE  hiring"]),
        ("a", ["WE\tare hiring"]),
    ]
    # Kept sentences are returned untouched, with their original spacing.
    assert services.drop_boilerplate(postings) == [["Keep  Me"], [], []]


def test_drop_boilerplate_empty_input():
    assert services.drop_boilerplate([]) == []
    assert services.drop_boilerplate([("a", [])]) == [[]]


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
def test_dictionary_match_agrees_with_tag(text, expected):
    skills = [
        services.SkillDef("cpp", "C plus plus", ("C++",)),
        services.SkillDef("python", "Python", ("Python",)),
        services.SkillDef("r", "R language", ("R",)),
        services.SkillDef("rag", "Retrieval augmented generation", ("RAG",)),
        services.SkillDef("llm", "LLM", ("large language models",)),
    ]
    assert services.dictionary_match([text], skills) == [services.tag(text, skills)]
    assert services.dictionary_match([text], skills) == [expected]


def test_dictionary_match_ignores_empty_aliases():
    skills = [services.SkillDef("r", "R language", ("R", "r", "", " "))]
    assert services.dictionary_match(["R and r", "unrelated"], skills) == [{"r"}, set()]


def test_dictionary_match_gives_one_set_per_sentence_in_order():
    skills = [
        services.SkillDef("py", "Python", ("Python",)),
        services.SkillDef("sql", "SQL", ("SQL",)),
    ]
    sentences = ["SQL first", "nothing", "Python and SQL", "Python"]
    assert services.dictionary_match(sentences, skills) == [
        {"sql"},
        set(),
        {"py", "sql"},
        {"py"},
    ]


def test_dictionary_match_without_sentences_or_entries():
    skills = [services.SkillDef("py", "Python", ("Python",))]
    assert services.dictionary_match([], skills) == []
    assert services.dictionary_match([], []) == []
    assert services.dictionary_match(["Python", ""], []) == [set(), set()]


@pytest.mark.parametrize(
    "text",
    [
        "C++/Python",
        "C#/.NET and node.js,",
        "ASP.NET and C#",
        "(R) or [Python]",
        "Python+SQL",
        "k8s/RAG-based",
        "C + + and c ++",
        "C++C++ #C# C#x",
        "R&D, R/D, R.",
        "large  language\tmodels; Large Language Models!",
        "large-language models",
        "Python's R's",
        "über-R, R_x, x.R",
    ],
)
def test_dictionary_match_agrees_with_tag_at_punctuation_boundaries(text):
    skills = [
        services.SkillDef("cpp", "C plus plus", ("C++",)),
        services.SkillDef("csharp", "C sharp", ("C#",)),
        services.SkillDef("dotnet", ".NET", (".NET",)),
        services.SkillDef("node", "Node", ("node.js",)),
        services.SkillDef("python", "Python", ("Python",)),
        services.SkillDef("r", "R language", ("R",)),
        services.SkillDef("rag", "Retrieval augmented generation", ("RAG",)),
        services.SkillDef("llm", "LLM", ("large language models",)),
    ]
    assert services.dictionary_match([text], skills) == [services.tag(text, skills)]


def test_dictionary_match_finds_slash_separated_aliases():
    skills = [
        services.SkillDef("cpp", "C++", ("C++",)),
        services.SkillDef("python", "Python", ("Python",)),
    ]
    assert services.dictionary_match(["C++/Python"], skills) == [{"cpp", "python"}]
