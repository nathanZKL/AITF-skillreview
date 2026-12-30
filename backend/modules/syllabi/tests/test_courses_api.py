import pytest

from modules.syllabi.models import Course

pytestmark = pytest.mark.django_db


def test_create_normalizes_the_code_and_lists_by_code(desk):
    client = desk.client()
    for raw in ("csci-2000", "CSCI1234", " mech 3000 "):
        response = client.post(
            "/api/v2/courses",
            {"department": desk.cs.pk, "code": raw, "title": "T"},
            format="json",
        )
        assert response.status_code == 201, response.content
    body = response.json()
    assert set(body) == {"id", "department", "code", "title", "version"}
    assert (body["code"], body["version"], body["department"]) == (
        "MECH 3000",
        1,
        desk.cs.pk,
    )
    listed = client.get("/api/v2/courses", {"department": desk.cs.pk}).json()
    assert [c["code"] for c in listed] == ["CSCI 1234", "CSCI 2000", "MECH 3000"]
    assert [c["action"] for c in desk.changes("course", body["id"])] == ["create"]


@pytest.mark.parametrize(
    "code", ["", "C 1234", "CSCI12345", "CSCI 123", "CS-CI 1234", 5, None]
)
def test_create_rejects_bad_codes(desk, code):
    response = desk.client().post(
        "/api/v2/courses", {"department": desk.cs.pk, "code": code}, format="json"
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_code"


def test_create_rejects_a_duplicate_and_a_long_title(desk):
    client = desk.client()
    body = {"department": desk.cs.pk, "code": "CSCI 1234"}
    assert client.post("/api/v2/courses", body, format="json").status_code == 201
    dup = client.post("/api/v2/courses", {**body, "code": "csci1234"}, format="json")
    assert dup.status_code == 400 and dup.json()["error"]["code"] == "course_exists"
    long = client.post(
        "/api/v2/courses",
        {**body, "code": "CSCI 1235", "title": "x" * 256},
        format="json",
    )
    assert long.status_code == 400 and long.json()["error"]["code"] == "invalid_title"


def test_courses_are_limited_to_the_users_departments(desk):
    client = desk.client()
    assert client.get("/api/v2/courses").status_code == 400
    assert client.get("/api/v2/courses", {"department": desk.me.pk}).status_code == 403
    denied = client.post(
        "/api/v2/courses",
        {"department": desk.me.pk, "code": "MECH 1000"},
        format="json",
    )
    assert denied.status_code == 403
    course = Course.objects.create(department=desk.me, code="MECH 1000")
    other = client.patch(
        f"/api/v2/courses/{course.pk}", {"version": 1, "title": "x"}, format="json"
    )
    assert other.status_code == 404


def test_patch_edits_code_and_title_with_a_version(desk):
    course = Course.objects.create(department=desk.cs, code="CSCI 1234", title="Old")
    client = desk.client()
    url = f"/api/v2/courses/{course.pk}"
    response = client.patch(
        url, {"version": 1, "title": "New", "code": "csci-4321"}, format="json"
    )
    assert response.status_code == 200, response.content
    assert (
        response.json()["code"],
        response.json()["title"],
        response.json()["version"],
    ) == (
        "CSCI 4321",
        "New",
        2,
    )
    (change,) = desk.changes("course", course.pk, "update")
    assert change["before"]["title"] == "Old" and change["after"]["title"] == "New"
    stale = client.patch(url, {"version": 1, "title": "Nope"}, format="json")
    assert stale.status_code == 409
    assert stale.json()["current"]["title"] == "New"
    assert (
        client.patch(url, {"version": 2, "code": "bad"}, format="json").json()["error"][
            "code"
        ]
        == "invalid_code"
    )
    Course.objects.create(department=desk.cs, code="CSCI 1000")
    clash = client.patch(url, {"version": 2, "code": "CSCI 1000"}, format="json")
    assert clash.status_code == 400 and clash.json()["error"]["code"] == "course_exists"
    assert Course.objects.get(pk=course.pk).version == 2


def test_create_without_a_department_is_refused(desk):
    response = desk.client().post(
        "/api/v2/courses", {"code": "CSCI 1234"}, format="json"
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "department_required"
    assert Course.objects.count() == 0
