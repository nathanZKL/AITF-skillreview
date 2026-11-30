from django.core.files.storage import FileSystemStorage, default_storage


def test_tests_never_use_the_s3_store():
    assert isinstance(default_storage, FileSystemStorage)
