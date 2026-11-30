from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError, EndpointConnectionError
from django.core.files.storage import FileSystemStorage
from storages.backends.s3 import S3Storage

from modules.files import services


class StubClient:
    def __init__(self, buckets=(), failures=()):
        self.buckets = set(buckets)
        self.failures = list(failures)
        self.created = []

    def head_bucket(self, Bucket):
        if self.failures:
            raise self.failures.pop(0)
        if Bucket not in self.buckets:
            raise ClientError({"Error": {"Code": "404"}}, "HeadBucket")

    def create_bucket(self, Bucket):
        self.created.append(Bucket)
        self.buckets.add(Bucket)


class StubS3Storage(S3Storage):
    def __init__(self, client):
        super().__init__(bucket_name="synthetic-bucket")
        self.client = client

    @property
    def connection(self):
        return SimpleNamespace(meta=SimpleNamespace(client=self.client))


@pytest.fixture
def use_storage(monkeypatch):
    def use(storage):
        monkeypatch.setattr(services, "default_storage", storage)
        monkeypatch.setattr(services.time, "sleep", lambda seconds: None)

    return use


def test_creates_missing_bucket(use_storage, tmp_path):
    client = StubClient()
    use_storage(StubS3Storage(client))
    services.load_config(tmp_path)
    assert client.created == ["synthetic-bucket"]


def test_existing_bucket_is_left_alone(use_storage, tmp_path):
    client = StubClient(buckets={"synthetic-bucket"})
    use_storage(StubS3Storage(client))
    services.load_config(tmp_path)
    assert client.created == []


def test_filesystem_storage_does_nothing(use_storage, tmp_path):
    use_storage(FileSystemStorage(location=tmp_path / "store"))
    services.load_config(tmp_path)
    assert not (tmp_path / "store").exists()


def test_waits_for_the_store_to_start(use_storage, tmp_path):
    starting = ClientError(
        {"Error": {"Code": "503"}, "ResponseMetadata": {"HTTPStatusCode": 503}},
        "HeadBucket",
    )
    client = StubClient(
        failures=[EndpointConnectionError(endpoint_url="http://minio:9000"), starting]
    )
    use_storage(StubS3Storage(client))
    services.load_config(tmp_path)
    assert client.created == ["synthetic-bucket"]


def test_unreachable_store_fails_with_a_clear_error(use_storage, tmp_path):
    down = EndpointConnectionError(endpoint_url="http://minio:9000")
    use_storage(StubS3Storage(StubClient(failures=[down] * 100)))
    with pytest.raises(RuntimeError, match="File store is not reachable"):
        services.load_config(tmp_path)


def test_access_denied_is_not_retried_or_created(use_storage, tmp_path):
    denied = ClientError(
        {"Error": {"Code": "403"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
        "HeadBucket",
    )
    client = StubClient(failures=[denied])
    use_storage(StubS3Storage(client))
    with pytest.raises(ClientError):
        services.load_config(tmp_path)
    assert client.created == []
