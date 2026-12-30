import dataclasses

import pytest

from modules.exports import services

VALID_KINDS = ["a", "skills-2", "a_b-c9", "a" + "b" * 49]
INVALID_KINDS = ["", "Upper", "1abc", "-dash", "has space", "x/y", "a.b", "a" * 51]


def provider(department_id, params):
    raise AssertionError("never called")


def test_formats_are_the_six_known_ones_in_order():
    assert services.FORMATS == ("xlsx", "docx", "pdf", "md", "csv", "ics")


@pytest.mark.parametrize("kind", VALID_KINDS)
def test_register_accepts_a_valid_kind_and_registered_returns_it(registry, kind):
    services.register(kind, ["csv", "md"], provider)
    formats, found = services.registered(kind)
    assert formats == frozenset({"csv", "md"})
    assert found is provider


def test_registered_is_none_for_an_unknown_kind(registry):
    assert services.registered("never-registered") is None


@pytest.mark.parametrize("kind", INVALID_KINDS)
def test_register_rejects_a_kind_that_breaks_the_pattern(registry, kind):
    with pytest.raises(ValueError):
        services.register(kind, ("csv",), provider)


@pytest.mark.parametrize("kind", [None, 5])
def test_register_rejects_a_kind_that_is_not_text(registry, kind):
    with pytest.raises((ValueError, TypeError)):
        services.register(kind, ("csv",), provider)


@pytest.mark.parametrize("formats", [(), [], ("xls",), ("csv", "nope"), "csv", None])
def test_register_rejects_formats_that_are_not_a_nonempty_subset(registry, formats):
    with pytest.raises(ValueError):
        services.register("bad-formats", formats, provider)
    assert services.registered("bad-formats") is None


@pytest.mark.parametrize("candidate", [None, "text", 3])
def test_register_rejects_a_provider_that_is_not_callable(registry, candidate):
    with pytest.raises(ValueError):
        services.register("bad-provider", ("csv",), candidate)
    assert services.registered("bad-provider") is None


def test_registering_a_kind_again_replaces_it(registry):
    def other(department_id, params):
        raise AssertionError("never called")

    services.register("again", ("csv",), provider)
    services.register("again", ("ics", "pdf"), other)
    assert services.registered("again") == (frozenset({"ics", "pdf"}), other)


def test_a_rejected_registration_keeps_the_previous_one(registry):
    services.register("kept", ("csv",), provider)
    with pytest.raises(ValueError):
        services.register("kept", ("nope",), provider)
    assert services.registered("kept") == (frozenset({"csv"}), provider)


def test_the_skills_kind_is_registered_after_django_setup_with_three_formats():
    formats, provider = services.registered("skills")
    assert formats == frozenset({"xlsx", "csv", "pdf"})
    assert (provider.__module__, provider.__name__) == (
        "modules.skills.export",
        "skills_document",
    )


def test_block_defaults_and_immutability():
    assert services.Heading("Title").level == 2
    event = services.Event("Kickoff", start=None)
    assert (event.end, event.description) == (None, "")
    with pytest.raises(dataclasses.FrozenInstanceError):
        services.Heading("Title").text = "Other"
