import hashlib
from io import StringIO
from urllib.parse import parse_qs, urlsplit

import pytest
from django.apps import apps
from django.core.files.storage import storages
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction

from modules.files import services

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def local_storage(settings, tmp_path):
    settings.STORAGES = {
        "default": {
            "BACKEND": "django.core.files.storage.FileSystemStorage",
            "OPTIONS": {"location": str(tmp_path / "store"), "base_url": "/media/"},
        }
    }
    return tmp_path / "store"


def test_round_trip_tracks_metadata_and_deletes(local_storage):
    stored = services.put("synthetic/test.bin", b"synthetic bytes", "text/plain")
    assert stored.key == "synthetic/test.bin"
    assert stored.content_type == "text/plain"
    assert stored.size == 15
    assert stored.sha256 == hashlib.sha256(b"synthetic bytes").hexdigest()
    assert stored.created_at is not None
    stored.refresh_from_db()
    assert services.open(stored.key) == b"synthetic bytes"
    assert (local_storage / stored.key).read_bytes() == b"synthetic bytes"
    assert services.url(stored.key) == "/media/synthetic/test.bin"
    services.delete(stored.key)
    assert not (local_storage / stored.key).exists()
    assert not type(stored).objects.filter(key=stored.key).exists()
    services.delete(stored.key)
    with pytest.raises(FileNotFoundError):
        services.open(stored.key)


def test_identical_content_is_noop_even_if_content_type_differs(local_storage):
    first = services.put("same.bin", b"one", "text/plain")
    before = (local_storage / first.key).stat()
    again = services.put(first.key, b"one", "application/octet-stream")
    assert again.pk == first.pk
    assert again.created_at == first.created_at
    assert again.content_type == "text/plain"
    assert (local_storage / first.key).stat().st_mtime_ns == before.st_mtime_ns
    assert type(first).objects.count() == 1


def test_replacement_keeps_key_and_row(local_storage):
    first = services.put("replace.bin", b"one", "text/plain")
    again = services.put(first.key, b"longer replacement", "application/octet-stream")
    assert again.pk == first.pk
    assert again.created_at == first.created_at
    first.refresh_from_db()
    assert first.content_type == "application/octet-stream"
    assert first.size == 18
    assert first.sha256 == hashlib.sha256(b"longer replacement").hexdigest()
    assert services.open(first.key) == b"longer replacement"
    assert [p.name for p in local_storage.iterdir()] == ["replace.bin"]
    assert type(first).objects.count() == 1


BAD_KEYS = [
    "",
    "/absolute",
    "../escape",
    "a/../escape",
    "a..b",
    "a\\b",
    "a/./b",
    "./a",
    "a//b",
    "a/",
    "a\x00b",
    "a\nb",
    "x" * 513,
    None,
    b"bytes",
]


@pytest.mark.parametrize("key", BAD_KEYS)
@pytest.mark.parametrize("operation", ["put", "open", "url", "delete"])
def test_rejects_bad_keys_before_storage_access(key, operation):
    arguments = (key, b"test", "text/plain") if operation == "put" else (key,)
    with pytest.raises(ValueError):
        getattr(services, operation)(*arguments)


def test_key_length_boundary_and_empty_content():
    key = "a" * 250 + "/" + "b" * 250 + "/" + "c" * 10
    stored = services.put(key, b"", "application/octet-stream")
    assert len(key) == 512
    assert stored.size == 0
    assert services.open(key) == b""
    services.delete(key)


@pytest.mark.parametrize("operation", ["put", "open", "url", "delete"])
@pytest.mark.parametrize("symlink_parent", [False, True])
def test_rejects_symlinks_outside_storage_root(
    local_storage, tmp_path, operation, symlink_parent
):
    local_storage.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "file.bin"
    target.write_bytes(b"untouched")
    if symlink_parent:
        (local_storage / "link").symlink_to(outside, target_is_directory=True)
        key = "link/file.bin"
    else:
        (local_storage / "link").symlink_to(target)
        key = "link"
    arguments = (key, b"changed", "text/plain") if operation == "put" else (key,)
    with pytest.raises(ValueError):
        getattr(services, operation)(*arguments)
    assert target.read_bytes() == b"untouched"


def test_failed_replacement_preserves_content_and_metadata(monkeypatch):
    first = services.put("replace.bin", b"original", "text/plain")

    def fail(*args, **kwargs):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(storages["default"], "save", fail)
    with pytest.raises(OSError, match="synthetic disk failure"):
        services.put(first.key, b"replacement", "application/octet-stream")
    first.refresh_from_db()
    assert services.open(first.key) == b"original"
    assert first.size == 8
    assert first.content_type == "text/plain"


def test_failed_blob_delete_leaves_only_an_orphan(monkeypatch):
    stored = services.put("test.bin", b"original", "text/plain")

    def fail(*args, **kwargs):
        raise OSError("synthetic storage failure")

    monkeypatch.setattr(storages["default"], "delete", fail)
    with pytest.raises(OSError, match="synthetic storage failure"):
        services.delete(stored.key)
    assert not type(stored).objects.filter(pk=stored.pk).exists()
    assert services.open(stored.key) == b"original"


def test_smoke_command_cleans_up_synthetic_object(local_storage):
    output = StringIO()
    call_command("files_smoke", stdout=output)
    assert "succeeded" in output.getvalue().lower()
    assert not apps.get_model("files", "StoredFile").objects.exists()
    assert not local_storage.exists() or not any(
        p.is_file() for p in local_storage.rglob("*")
    )


def test_s3_url_uses_expiry_without_network(settings):
    settings.STORAGES = {
        "default": {
            "BACKEND": "storages.backends.s3.S3Storage",
            "OPTIONS": {
                "endpoint_url": "http://synthetic.invalid:9000",
                "access_key": "synthetic-access",
                "secret_key": "synthetic-secret",
                "bucket_name": "synthetic-bucket",
                "region_name": "us-east-1",
                "signature_version": "s3v4",
                "addressing_style": "path",
            },
        }
    }
    parsed = urlsplit(services.url("synthetic/test.bin", expires=42))
    assert parsed.netloc == "synthetic.invalid:9000"
    assert parsed.path == "/synthetic-bucket/synthetic/test.bin"
    assert parse_qs(parsed.query)["X-Amz-Expires"] == ["42"]


def test_failed_new_write_removes_partial_file_and_metadata(monkeypatch, local_storage):
    storage = storages["default"]

    def partial_write(name, content):
        local_storage.mkdir(parents=True)
        (local_storage / name).write_bytes(b"partial")
        raise OSError("synthetic partial write")

    monkeypatch.setattr(storage, "_save", partial_write)
    with pytest.raises(OSError, match="synthetic partial write"):
        services.put("new.bin", b"complete", "text/plain")
    assert not apps.get_model("files", "StoredFile").objects.exists()
    assert list(local_storage.iterdir()) == []


@pytest.mark.parametrize("content_type", ["x" * 256, "text/\x00plain", "", None, 1])
def test_invalid_content_type_preserves_original(content_type):
    stored = services.put("original.bin", b"original", "text/plain")
    with pytest.raises(ValueError):
        services.put(stored.key, b"replacement", content_type)
    stored.refresh_from_db()
    assert stored.content_type == "text/plain"
    assert stored.size == 8
    assert services.open(stored.key) == b"original"


@pytest.mark.parametrize("key", ["Case.bin", "café.bin", "cafe\u0301.bin", "x" * 256])
@pytest.mark.parametrize("operation", ["put", "open", "url", "delete"])
def test_rejects_nonportable_keys(key, operation):
    arguments = (key, b"test", "text/plain") if operation == "put" else (key,)
    with pytest.raises(ValueError):
        getattr(services, operation)(*arguments)


def test_accepts_component_length_boundary():
    key = "x" * 255
    services.put(key, b"test", "text/plain")
    assert services.open(key) == b"test"
    services.delete(key)


@pytest.mark.parametrize("operation", ["put", "delete"])
def test_mutations_reject_caller_transactions(operation):
    stored = services.put("original.bin", b"old", "text/plain")
    with pytest.raises(RuntimeError, match="durable"):
        with transaction.atomic():
            if operation == "put":
                services.put(stored.key, b"replacement", "text/plain")
            else:
                services.delete(stored.key)
    stored.refresh_from_db()
    assert stored.size == 3
    assert stored.sha256 == hashlib.sha256(b"old").hexdigest()
    assert services.open(stored.key) == b"old"


def test_failed_delete_commit_preserves_row_and_blob(monkeypatch):
    stored = services.put("original.bin", b"old", "text/plain")

    def fail():
        raise DatabaseError("synthetic commit failure")

    with monkeypatch.context() as patch:
        patch.setattr(connection, "commit", fail)
        with pytest.raises(DatabaseError, match="synthetic commit failure"):
            services.delete(stored.key)
    stored.refresh_from_db()
    assert services.open(stored.key) == b"old"


@pytest.mark.parametrize("damaged_content", [None, b"x"])
def test_same_content_put_repairs_missing_or_wrong_size_blob(
    local_storage, damaged_content
):
    stored = services.put("original.bin", b"old", "text/plain")
    path = local_storage / stored.key
    if damaged_content is None:
        path.unlink()
    else:
        path.write_bytes(damaged_content)
    repaired = services.put(stored.key, b"old", "text/plain")
    assert repaired.pk == stored.pk
    assert repaired.size == 3
    assert repaired.sha256 == hashlib.sha256(b"old").hexdigest()
    assert services.open(stored.key) == b"old"
