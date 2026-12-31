import pytest
from django.contrib.auth import get_user_model
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory, force_authenticate
from rest_framework.views import APIView

from aitf.api import ApiViewMixin, DepartmentRequired, department_param
from modules.departments import services as departments
from modules.history.services import VersionConflict
from modules.identity import services as identity

pytestmark = pytest.mark.django_db


@pytest.fixture
def access(tmp_path):
    (tmp_path / "departments.yaml").write_text(
        "units:\n"
        "- {code: CAMP, name: Campus, kind: campus}\n"
        "- {code: COLL, name: College, kind: college, parent: CAMP}\n"
        "- {code: CS, name: Computing, kind: department, parent: COLL}\n"
        "- {code: ME, name: Mechanics, kind: department, parent: COLL}\n"
    )
    (tmp_path / "users.yaml").write_text(
        "users:\n"
        "- {username: faculty, name: Faculty, role: faculty, departments: [CS]}\n"
        "- {username: admin, name: Admin, role: admin, departments: []}\n"
    )
    departments.load_config(tmp_path)
    identity.load_config(tmp_path)
    users = get_user_model().objects
    return {
        "cs": departments.department_by_code("CS"),
        "me": departments.department_by_code("ME"),
        "faculty": users.get(username="faculty"),
        "admin": users.get(username="admin"),
    }


@pytest.mark.parametrize(
    "value",
    [None, "", "abc", "1.5", "-1", " 1", "0", 0, -3, 1.0, True, "9" * 19, [1], {}],
)
def test_missing_or_garbage_department_is_required(access, value):
    with pytest.raises(DepartmentRequired) as caught:
        department_param(value, access["admin"])
    assert caught.value.status_code == 400
    assert caught.value.get_codes() == "department_required"


def test_department_outside_user_scope_is_forbidden(access):
    with pytest.raises(PermissionDenied):
        department_param(str(access["me"].pk), access["faculty"])


def test_department_in_scope_returns_int(access):
    cs = access["cs"].pk
    assert department_param(str(cs), access["faculty"]) == cs
    assert department_param(cs, access["faculty"]) == cs


def test_admin_sees_every_department(access):
    me = access["me"].pk
    assert department_param(str(me), access["admin"]) == me


def test_unknown_department_is_forbidden_even_for_admin(access):
    with pytest.raises(PermissionDenied):
        department_param("999999", access["admin"])


class _View(ApiViewMixin, APIView):
    error = None

    def get(self, request):
        if self.error is not None:
            raise self.error
        return Response({"ok": True})


def _get(user=None, error=None):
    request = APIRequestFactory().get("/probe")
    if user is not None:
        force_authenticate(request, user=user)
    return _View.as_view(error=error)(request)


def test_signed_out_request_is_401(access):
    response = _get()
    assert response.status_code == 401
    assert response["WWW-Authenticate"] == "Session"
    assert set(response.data["error"]) >= {"code", "message"}


def test_signed_in_request_passes(access):
    response = _get(access["faculty"])
    assert response.status_code == 200
    assert response.data == {"ok": True}


def test_version_conflict_is_409_with_current(access):
    response = _get(access["faculty"], VersionConflict({"version": 3}))
    assert response.status_code == 409
    assert response.data["error"]["code"] == "version_conflict"
    assert response.data["error"]["message"] == str(VersionConflict({}))
    assert response.data["error"]["details"] == {}
    assert response.data["current"] == {"version": 3}


def test_other_errors_use_the_envelope(access):
    response = _get(access["faculty"], DepartmentRequired())
    assert response.status_code == 400
    assert response.data["error"]["code"] == "department_required"
    assert response.data["error"]["message"] == "A department is required."
    assert "current" not in response.data


class _Echo(ApiViewMixin, APIView):
    def post(self, request):
        return Response({"ok": request.data is not None})


def _post(access, body, content_type="application/json"):
    request = APIRequestFactory().post("/probe", body, content_type=content_type)
    force_authenticate(request, user=access["faculty"])
    return _Echo.as_view()(request)


def _nested(depth):
    return "[" * depth + "]" * depth


@pytest.mark.parametrize(
    "body",
    [
        _nested(12000),
        _nested(33),
        '{"a": ' + _nested(32) + "}",
        '{"a": NaN}',
        '{"a": -Infinity}',
        '{"a": ' + "9" * 5000 + "}",
        '{"a": "' + "x" * 1_048_577 + '"}',
        "{not json",
    ],
    ids=[
        "12000-nested",
        "depth-33",
        "depth-33-in-object",
        "nan",
        "infinity",
        "huge-int",
        "over-1mb",
        "malformed",
    ],
)
def test_json_breaking_a_limit_is_a_400_in_the_envelope(access, body):
    response = _post(access, body)
    assert response.status_code == 400
    assert set(response.data["error"]) >= {"code", "message"}


def test_json_at_the_depth_limit_is_accepted(access):
    assert _post(access, _nested(32)).status_code == 200
    assert _post(access, '{"a": ' + _nested(31) + "}").status_code == 200


def test_json_size_limit_does_not_read_the_whole_stream(access):
    parsed = []

    class Stream:
        def read(self, size=-1):
            parsed.append(size)
            return b"[" * (size if size > 0 else 10**7)

    from aitf.api import LimitedJSONParser

    with pytest.raises(Exception):
        LimitedJSONParser().parse(Stream(), "application/json", {})
    assert parsed == [1_048_577]
