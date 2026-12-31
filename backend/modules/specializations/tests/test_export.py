import pytest
from django.apps import apps

from modules.exports import services as exports
from modules.specializations.models import Specialization

pytestmark = pytest.mark.django_db(transaction=True)

COLUMNS = ["Module", "Skill", "Key", "Level", "Depth"]


def document(department, params=None):
    _, provider = exports.registered("specializations")
    return provider(department.pk, params or {})


def headings(doc):
    return [b.text for b in doc.blocks if isinstance(b, exports.Heading)]


def paragraphs(doc):
    return [b.text for b in doc.blocks if isinstance(b, exports.Paragraph)]


def tables(doc):
    return [b for b in doc.blocks if isinstance(b, exports.Table)]


def test_the_provider_is_registered_for_xlsx_docx_and_pdf():
    formats, provider = exports.registered("specializations")
    assert set(formats) == {"xlsx", "docx", "pdf"}
    assert callable(provider)


def test_without_specializations_the_document_says_so(world):
    doc = document(world.cs)
    assert doc.title == "Specializations"
    assert doc.meta == {
        "department_id": world.cs.pk,
        "ids": [],
        "run_id": None,
        "settings_version": None,
        "syllabus_state": None,
    }
    assert paragraphs(doc) == ["No specializations yet."]
    assert tables(doc) == []


def test_every_non_rejected_row_is_listed_by_id_with_its_modules(api, world):
    first = api.make(
        "First",
        ("Basics", ["k01", "k02"]),
        ("More", ["k03"]),
        summary="Sum one.",
        reason="Why one.",
        level="specialist",
        depth="originate",
    )
    second = api.do(
        api.make("Second", ("Only", ["k04"]), type="certificate"), "confirm"
    )
    api.do(api.make("Third", ("Gone", ["k05"])), "reject")
    api.create("Bare")
    doc = document(world.cs)
    assert doc.meta["ids"] == [first["id"], second["id"], doc.meta["ids"][2]]
    assert len(doc.meta["ids"]) == 3 and doc.meta["department_id"] == world.cs.pk
    # Several rows: no one basis for the file; each row states its own.
    assert (doc.meta["run_id"], doc.meta["settings_version"]) == (None, None)
    assert headings(doc) == ["First", "Second", "Bare"]
    text = paragraphs(doc)
    assert "Pathway · Proposed · Level Specialist · Depth Originate" in text
    assert "Certificate · Confirmed · Level Applied · Depth Replicate" in text
    assert "Sum one." in text and "Why one." in text
    assert text.count(f"Based on run {world.run.pk}, settings version 3.") == 3
    first_table, second_table, bare_table = tables(doc)
    assert first_table.columns == COLUMNS
    assert first_table.rows[0][:3] == ["Basics", "K01", "k01"]
    assert [r[0] for r in first_table.rows] == ["Basics", "Basics", "More"]
    assert [r[2] for r in first_table.rows] == ["k01", "k02", "k03"]
    assert [r[2] for r in second_table.rows] == ["k04"]
    assert bare_table.rows == []
    assert not any("Third" == h for h in headings(doc))


def test_the_levels_and_depths_of_skills_are_shown_in_title_case(api, world):
    spec = api.create("Path", level="aware", depth="encounter")
    body = {
        "version": 1,
        "modules": [
            {
                "title": "A",
                "skills": [
                    {
                        "skill": world.skills["k01"].pk,
                        "level": "integrated",
                        "depth": "compose",
                    }
                ],
            }
        ],
    }
    api.ok(api.put(spec["id"], body))
    [table] = tables(document(world.cs))
    assert table.rows == [["A", "K01", "k01", "Integrated", "Compose"]]


def test_a_single_row_by_id(api, world):
    one = api.make("One", ("A", ["k01"]))
    api.make("Two", ("B", ["k02"]))
    doc = document(world.cs, {"id": one["id"]})
    assert doc.meta == {
        "department_id": world.cs.pk,
        "ids": [one["id"]],
        "run_id": world.run.pk,
        "settings_version": 3,
        "syllabus_state": None,
    }
    assert headings(doc) == ["One"]


def test_a_single_rejected_row_may_still_be_asked_for_by_id(api, world):
    # Only the unfiltered listing leaves rejected rows out.
    spec = api.do(api.make("Out", ("A", ["k01"])), "reject")
    assert headings(document(world.cs, {"id": spec["id"]})) == ["Out"]


def test_an_id_of_another_department_or_a_missing_row_is_a_value_error(api, world):
    other = api.ok(
        api.post(
            "",
            {"department": world.me.pk, "type": "pathway", "name": "Gears"},
            user=world.multi,
        ),
        201,
    )
    with pytest.raises(ValueError):
        document(world.cs, {"id": other["id"]})
    with pytest.raises(ValueError):
        document(world.cs, {"id": 999999})


def test_a_single_row_states_its_pinned_basis_not_the_latest(api, world):
    one = api.make("One", ("A", ["k01"]))
    apps.get_model("ingest", "Run").objects.create(
        department=world.cs, status="succeeded", settings={"version": 9}
    )
    doc = document(world.cs, {"id": one["id"]})
    assert (doc.meta["run_id"], doc.meta["settings_version"]) == (world.run.pk, 3)


def test_a_row_without_a_run_says_so(api, world):
    spec = api.make("One", ("A", ["k01"]))
    Specialization.objects.filter(pk=spec["id"]).update(
        basis={"run_id": None, "settings_version": None, "syllabus_state": None}
    )
    assert "Based on no finished run." in paragraphs(document(world.cs))


@pytest.mark.parametrize("params", [{"id": "1"}, {"id": True}, {"other": 1}])
def test_bad_params_are_a_value_error(api, world, params):
    with pytest.raises(ValueError):
        document(world.cs, params)
