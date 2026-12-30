import re
from dataclasses import dataclass
from datetime import date, datetime

FORMATS = ("xlsx", "docx", "pdf", "md", "csv", "ics")
KIND = re.compile(r"[a-z][a-z0-9_-]{0,49}")


@dataclass(frozen=True)
class Heading:
    text: str
    level: int = 2


@dataclass(frozen=True)
class Paragraph:
    text: str


@dataclass(frozen=True)
class Bullets:
    items: list[str]


@dataclass(frozen=True)
class Table:
    columns: list[str]
    rows: list[list]


@dataclass(frozen=True)
class Event:
    title: str
    start: date | datetime
    end: date | datetime | None = None
    description: str = ""
    # A stable identity, such as a plan id, so the calendar UID survives edits.
    key: str = ""


@dataclass(frozen=True)
class Document:
    title: str
    meta: dict
    blocks: list


BLOCK_TYPES = (Heading, Paragraph, Bullets, Table, Event)
_PROVIDERS = {}


def register(kind, formats, provider):
    """Add or replace the provider of `kind`: provider(department_id, params)."""
    if not isinstance(kind, str) or not KIND.fullmatch(kind):
        raise ValueError("kind must match [a-z][a-z0-9_-]{0,49}.")
    if isinstance(formats, str) or not formats or not set(formats) <= set(FORMATS):
        raise ValueError(f"formats must be a non-empty subset of {FORMATS}.")
    if not callable(provider):
        raise ValueError("provider must be callable.")
    _PROVIDERS[kind] = (frozenset(formats), provider)


def registered(kind):
    return _PROVIDERS.get(kind)
