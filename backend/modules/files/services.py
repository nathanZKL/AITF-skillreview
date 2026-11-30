"""Store bytes with lowercase ASCII keys using letters, digits, /._-.

Keys allow 512 characters total and 255 per component. Filesystem roots must be
server-controlled; validation cannot prevent concurrent local filesystem edits.
Callers must not call put() or delete() inside their own transaction.
"""

import hashlib
import os
import re
from pathlib import Path
from posixpath import dirname, join
from uuid import uuid4

from django.core.files.base import ContentFile
from django.core.files.storage import FileSystemStorage, default_storage
from django.db import transaction

from .models import StoredFile


def _validate_key(key):
    if (
        not isinstance(key, str)
        or len(key) > 512
        or not re.fullmatch(r"[a-z0-9_./-]+", key)
        or ".." in key
        or any(part in {"", "."} or len(part) > 255 for part in key.split("/"))
    ):
        raise ValueError(
            "Invalid storage key: use lowercase ASCII paths (512 total, 255 per part)"
        )
    if isinstance(default_storage, FileSystemStorage):
        path = Path(default_storage.location)
        for part in key.split("/"):
            path /= part
            if path.is_symlink():
                raise ValueError("Invalid storage key: symbolic links are forbidden")


def _save(key, content, content_type):
    upload = ContentFile(content)
    upload.content_type = content_type
    if isinstance(default_storage, FileSystemStorage):
        # Stage beside the target so a failed write cannot truncate the old file.
        temporary = join(dirname(key), f".{uuid4().hex}.tmp")
        try:
            temporary = default_storage.save(temporary, upload)
            os.replace(default_storage.path(temporary), default_storage.path(key))
        finally:
            default_storage.delete(temporary)
    else:
        saved_key = default_storage.save(key, upload)
        if saved_key != key:
            default_storage.delete(saved_key)
            raise ValueError("The storage backend must support overwriting keys")


@transaction.atomic(durable=True)
def put(key: str, content: bytes, content_type: str) -> StoredFile:
    _validate_key(key)
    if (
        not isinstance(content_type, str)
        or not content_type
        or len(content_type) > 255
        or not content_type.isascii()
        or not content_type.isprintable()
    ):
        raise ValueError("Content type must be 1 to 255 printable ASCII characters")
    metadata = {
        "content_type": content_type,
        "size": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }
    stored, created = StoredFile.objects.select_for_update().get_or_create(
        key=key, defaults=metadata
    )
    if (
        not created
        and stored.sha256 == metadata["sha256"]
        and default_storage.exists(key)
        and default_storage.size(key) == stored.size
    ):
        return stored
    # shortcut: SQL commit failure cannot undo blobs; add recovery before production.
    _save(key, content, content_type)
    if not created:
        for field, value in metadata.items():
            setattr(stored, field, value)
        stored.save(update_fields=list(metadata))
    return stored


def open(key: str) -> bytes:
    _validate_key(key)
    with default_storage.open(key, "rb") as stored:
        return stored.read()


def url(key: str, expires=300) -> str:
    _validate_key(key)
    if isinstance(default_storage, FileSystemStorage):
        return default_storage.url(key)
    return default_storage.url(key, expire=expires)


@transaction.atomic(durable=True)
def delete(key: str):
    _validate_key(key)
    stored = StoredFile.objects.select_for_update().filter(key=key).first()
    if stored is not None:
        stored.delete()
    transaction.on_commit(lambda: default_storage.delete(key))
