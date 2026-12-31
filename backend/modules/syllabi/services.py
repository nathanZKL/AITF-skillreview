"""Bounded, isolated document extraction and deterministic quality heuristics."""

import hashlib
import io
import json
import math
import pickle
import re
import subprocess
import sys
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from xml.parsers import expat

MAX_BYTES = 25 * 1024**2
MAX_ZIP_BYTES = 50 * 1024**2
MAX_TEXT = 2_000_000
PASSAGE_CHARS = 800
DIMENSIONS = 768
# nomic-embed-text needs these task prefixes to rank well.
DOC_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


@dataclass(frozen=True)
class Extraction:
    sha256: str
    kind: str
    status: str
    text: str = ""
    truncated: bool = False
    pages: int | None = None
    chars_per_page: float | None = None
    course_codes: list[str] = field(default_factory=list)
    terms: list[str] = field(default_factory=list)
    looks_like_syllabus: bool = False
    message: str = ""


@dataclass(frozen=True)
class DuplicateGroup:
    kind: str
    names: list[str]
    keep: str


class _Unsupported(Exception):
    pass


class _TextLimit(Exception):
    pass


class _Text:
    def __init__(self, limit=MAX_TEXT):
        self.output = io.StringIO()
        self.limit = limit

    def write(self, text):
        remaining = self.limit - self.output.tell()
        self.output.write(text[:remaining])
        if len(text) > remaining:
            raise _TextLimit

    def value(self):
        return self.output.getvalue()


def _parse_pdf(content):
    import pdfplumber
    from pdfminer.pdfdevice import PDFDevice
    from pdfminer.pdffont import PDFUnicodeNotDefined
    from pdfminer.pdfinterp import PDFPageInterpreter
    from pdfminer.pdfpage import PDFPage

    class TextDevice(PDFDevice):
        def render_string(self, state, sequence, colorspace, graphics):
            if preview.output.tell():
                preview.write("\n")
            for part in sequence:
                if isinstance(part, bytes):
                    for code in state.font.decode(part):
                        try:
                            character = state.font.to_unichr(code)
                        except PDFUnicodeNotDefined:
                            continue
                        preview.write(character)

    text = _Text()
    pages = None
    try:
        with pdfplumber.open(io.BytesIO(content)) as document:
            page_objects = list(islice(PDFPage.create_pages(document.doc), 201))
            pages = len(page_objects)
            if pages > 200:
                raise _Unsupported("PDF exceeds 200 pages")
            for index, page in enumerate(document.pages):
                if index:
                    text.write("\n")
                preview = _Text(MAX_TEXT - text.output.tell())
                try:
                    device = TextDevice(document.rsrcmgr)
                    PDFPageInterpreter(document.rsrcmgr, device).process_page(
                        page.page_obj
                    )
                except _TextLimit:
                    text.write(preview.value())
                    raise
                # Avoid millions of layout objects on unusually dense pages.
                # shortcut: huge pages use content order; revisit for column layouts.
                value = (
                    preview.value()
                    if len(preview.value()) > 50_000
                    else page.extract_text() or ""
                )
                text.write(value)
                page.close()
    except _TextLimit:
        return text.value(), pages, True
    return text.value(), pages, False


def _parse_odt(archive, text):
    parser = expat.ParserCreate(namespace_separator="}")
    paragraph_depth = 0
    text_ns = "urn:oasis:names:tc:opendocument:xmlns:text:1.0}"

    def forbidden(*args):
        raise _Unsupported("ODT DTD and entity declarations are forbidden")

    def start(name, attributes):
        nonlocal paragraph_depth
        if name in {text_ns + "p", text_ns + "h"}:
            if text.output.tell():
                text.write("\n")
            paragraph_depth += 1
        elif paragraph_depth and name in {text_ns + "tab", text_ns + "line-break"}:
            text.write("\t" if name.endswith("tab") else "\n")
        elif paragraph_depth and name == text_ns + "s":
            # Bound the repeat count before allocating the whitespace.
            count = int(attributes.get(text_ns + "c", "1"))
            if count < 1:
                raise ValueError("Invalid ODT whitespace count")
            text.write(" " * min(count, MAX_TEXT + 1))

    def end(name):
        nonlocal paragraph_depth
        if name in {text_ns + "p", text_ns + "h"}:
            paragraph_depth -= 1

    def characters(value):
        if paragraph_depth:
            text.write(value)

    parser.StartDoctypeDeclHandler = forbidden
    parser.EntityDeclHandler = forbidden
    parser.ExternalEntityRefHandler = forbidden
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.Parse(archive.read("content.xml"), True)


def _parse_document(kind, content):
    if kind == "pdf":
        return _parse_pdf(content)
    text = _Text()
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_ZIP_BYTES:
            raise _Unsupported("Archive exceeds 50 MB uncompressed")
        try:
            if kind == "odt":
                _parse_odt(archive, text)
            else:
                from docx import Document
                from docx.text.paragraph import Paragraph

                document = Document(io.BytesIO(content))
                for block in document.iter_inner_content():
                    values = (
                        [block.text]
                        if isinstance(block, Paragraph)
                        else [cell.text for row in block.rows for cell in row.cells]
                    )
                    for value in values:
                        if text.output.tell():
                            text.write("\n")
                        text.write(value)
        except _TextLimit:
            return text.value(), None, True
    return text.value(), None, False


def _parse_result(kind, content, parser):
    try:
        if sys.platform == "linux":
            import resource

            resource.setrlimit(resource.RLIMIT_AS, (1024**3, 1024**3))
        text, pages, truncated = parser(kind, content)
        text = _clean(text)
        if kind == "pdf" and pages and len(text) / pages < 200:
            status = "scanned"
        else:
            status = "ok" if text.strip() else "empty"
        codes = list(
            dict.fromkeys(f"{m[1].upper()} {m[2]}" for m in _COURSE.finditer(text))
        )
        terms = []
        for match in _TERM.finditer(text):
            year = (
                int(match["year"]) if match["year"] else 2000 + int(match["short_year"])
            )
            name = match["season"] or match["abbreviation"]
            name = name.lower()
            season = (
                "fall"
                if name.startswith("f")
                else "summer"
                if name.startswith("su")
                else "spring"
            )
            term = f"{year:04d}-{season}"
            if term not in terms:
                terms.append(term)
        headings = sum(
            bool(re.search(r"^[ \t]*" + heading + r"\b", text, re.I | re.M))
            for heading in _HEADINGS
        )
        return {
            "status": status,
            "text": text,
            "pages": pages,
            "truncated": truncated,
            "chars_per_page": len(text) / pages if pages else None,
            "course_codes": codes,
            "terms": terms,
            "looks_like_syllabus": headings >= 2,
            "message": _MESSAGES.get(status, ""),
        }
    except _Unsupported as error:
        return {"status": "unsupported", "message": _clean(str(error))}
    except Exception as error:
        return {
            "status": "error",
            "message": _clean(str(error))[:500] or type(error).__name__,
        }


def _clean(text):
    """PostgreSQL text holds neither NUL nor unpaired surrogates."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode("utf-8")


def _child_main():
    """Entry point of the parser child: a pickled job on stdin, JSON on stdout."""
    kind, parser, content = pickle.load(sys.stdin.buffer)
    output = sys.stdout.buffer
    # Library prints must not corrupt the result stream.
    sys.stdout = sys.stderr
    output.write(json.dumps(_parse_result(kind, content, parser)).encode())
    output.flush()


# A plain subprocess, not multiprocessing: Celery prefork children are daemonic.
_CHILD = (
    "import json, sys; sys.path[:0] = json.loads(sys.argv[1]); "
    "from modules.syllabi.services import _child_main; _child_main()"
)
_MESSAGES = {
    "scanned": "The PDF has almost no text per page, so it looks scanned. "
    "Upload a text PDF or a DOCX file.",
    "legacy_doc": "Old Word .doc files cannot be read. Save it as DOCX or PDF.",
    "empty": "The document contains no text.",
    "unsupported": "Unsupported file type. Upload a PDF, DOCX or ODT file.",
}


_COURSE = re.compile(r"\b(CSCI|CSCY|ELEC|MECH|BIOE|CVEN)\s*(?:-\s*)?(\d{4})\b", re.I)
_TERM = re.compile(
    r"\b(?:(?P<season>(?i:Fall|Spring|Summer))\s*(?P<year>\d{4})"
    r"|(?P<abbreviation>FA|SP|SU|F['’])(?P<short_year>\d{2}))\b"
)
_HEADINGS = (
    r"course\s+description",
    r"learning\s+(?:outcomes|objectives)",
    r"grading",
    r"schedule",
    r"prerequisites",
    r"textbook",
    r"instructor",
    r"office\s+hours",
)


def extract(filename: str, content: bytes, timeout: float = 60) -> Extraction:
    """Never raise on corrupt input; kill and reap a parser that exceeds timeout."""
    digest, kind = "", "other"
    try:
        digest = hashlib.sha256(content).hexdigest()
        suffix = Path(filename).suffix.lower().lstrip(".")
        kind = (
            "spreadsheet"
            if suffix in {"xlsx", "xls", "ods", "csv"}
            else suffix
            if suffix in {"pdf", "docx", "odt", "doc"}
            else "other"
        )
        if len(content) > MAX_BYTES:
            return Extraction(digest, kind, "unsupported", message="File exceeds 25 MB")
        if kind == "doc":
            return Extraction(
                digest, kind, "legacy_doc", message=_MESSAGES["legacy_doc"]
            )
        if kind not in {"pdf", "docx", "odt"}:
            return Extraction(
                digest, kind, "unsupported", message=_MESSAGES["unsupported"]
            )
        if not math.isfinite(timeout) or timeout <= 0:
            return Extraction(digest, kind, "error", message="Invalid parse timeout")
        job = pickle.dumps((kind, _parse_document, content))
        # -I and the empty env keep the worker's settings out of the child's environ.
        # shortcut: the child shares the worker's user and network; sandbox it
        # (no network, own uid) before production.
        with subprocess.Popen(
            [sys.executable, "-I", "-c", _CHILD, json.dumps(sys.path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
        ) as process:
            try:
                output, _ = process.communicate(job, timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                return Extraction(digest, kind, "error", message="parse timed out")
            except BaseException:
                process.kill()
                raise
        if not output:
            return Extraction(
                digest, kind, "error", message="Parser exited without result"
            )
        result = json.loads(output)
        if not _valid_result(result):
            return Extraction(
                digest, kind, "error", message="Parser gave no valid result"
            )
        return Extraction(digest, kind, **result)
    except Exception as error:
        return Extraction(
            digest, kind, "error", message=str(error)[:500] or type(error).__name__
        )


def _valid_result(result):
    """The child parsed hostile bytes, so check its answer like any input."""
    if not isinstance(result, dict):
        return False
    lists = [result.get(key, []) for key in ("course_codes", "terms")]
    return (
        result.get("status") in {"ok", "scanned", "empty", "unsupported", "error"}
        and all(type(result.get(key, "")) is str for key in ("text", "message"))
        and all(type(v) is list and all(type(i) is str for i in v) for v in lists)
    )


def group_duplicates(items: list[tuple[str, Extraction]]) -> list[DuplicateGroup]:
    """Compare each group's keep in later passes; anchor short versions on long text."""
    grams = []
    for _, item in items:
        words = re.findall(r"\w+", item.text.lower())
        grams.append({tuple(words[i : i + 5]) for i in range(len(words) - 4)})

    def matches(kind, a, b):
        left, right = items[a][1], items[b][1]
        if kind == "exact":
            return bool(left.sha256) and left.sha256 == right.sha256
        if not left.text.strip() or not right.text.strip():
            return False
        if kind == "short_version":
            return len(right.text) < 0.4 * len(left.text) and bool(
                set(left.course_codes) & set(right.course_codes)
            )
        left_count, right_count = len(grams[a]), len(grams[b])
        if not left_count or min(left_count, right_count) < 0.8 * max(
            left_count, right_count
        ):
            return False
        common = len(grams[a] & grams[b])
        return common / (left_count + right_count - common) >= 0.8

    remaining = set(range(len(items)))
    groups = []
    for kind in ("exact", "short_version", "near"):
        keeps = set()
        anchors = sorted(
            remaining,
            key=lambda i: (-len(items[i][1].text) if kind == "short_version" else 0, i),
        )
        for index in anchors:
            if index not in remaining:
                continue
            members = sorted(
                [index]
                + [
                    other
                    for other in remaining
                    if other != index
                    and (kind == "short_version" or other > index)
                    and matches(kind, index, other)
                ]
            )
            if len(members) > 1:
                keep = max(members, key=lambda i: len(items[i][1].text))
                groups.append(
                    (
                        members[0],
                        DuplicateGroup(
                            kind, [items[i][0] for i in members], items[keep][0]
                        ),
                    )
                )
                remaining.difference_update(members)
                keeps.add(keep)
        remaining.update(keeps)
    return [group for _, group in sorted(groups, key=lambda pair: pair[0])]


def detect_course(text: str) -> str | None:
    """The one code that appears, or the one that appears strictly most often."""
    top = Counter(f"{m[1].upper()} {m[2]}" for m in _COURSE.finditer(text)).most_common(
        2
    )
    if top and (len(top) == 1 or top[0][1] > top[1][1]):
        return top[0][0]
    return None


def split_passages(text, size=PASSAGE_CHARS):
    """Pack paragraphs into passages of about `size` chars; cut only oversized ones."""
    pieces = []
    for paragraph in re.split(r"\n\s*\n", text):
        paragraph = paragraph.strip()
        if len(paragraph) <= size:
            pieces.append(paragraph)
            continue
        for line in paragraph.splitlines():  # PDF text often has no blank lines
            line = line.strip()
            pieces.extend(line[i : i + size] for i in range(0, len(line), size))
    out, current = [], ""
    for piece in filter(str.strip, pieces):
        if current and len(current) + 1 + len(piece) > size:
            out.append(current)
            current = piece
        else:
            current = f"{current}\n{piece}" if current else piece
    if current:
        out.append(current)
    return out


def check_vector(vector) -> list[float]:
    """Return the vector as floats, or raise ValueError unless it is usable."""
    if (
        not isinstance(vector, (list, tuple))
        or len(vector) != DIMENSIONS
        or any(type(v) not in (int, float) or not math.isfinite(v) for v in vector)
        or not any(vector)
    ):
        raise ValueError(f"A vector needs {DIMENSIONS} finite numbers, not all zero.")
    return [float(v) for v in vector]


def indexed_courses(department_id: int) -> list[dict]:
    """Courses with a current indexed syllabus, ordered by code."""
    from . import _queries

    return _queries.indexed_courses(department_id)


def rank_courses(department_id: int, vector: list[float]) -> list[dict]:
    """Per course with a current syllabus: its 3 best passages, best course first."""
    from . import _queries

    return _queries.rank_courses(department_id, vector)


def course_passages(course_id: int) -> list[dict]:
    """The passages of the course's current indexed syllabus, in text order."""
    from . import _queries

    return _queries.course_passages(course_id)


def syllabus_state(department_id: int) -> str:
    """A hash that changes when a department's current indexed syllabi change."""
    from . import _queries

    return _queries.syllabus_state(department_id)


def current_syllabi(department_id: int) -> dict[int, int]:
    """{course_id: syllabus_id} for the department's current indexed syllabi."""
    from . import _queries

    return _queries.current_syllabi(department_id)


def syllabus_index(department_id: int) -> dict:
    """{"state": hash, "syllabi": {course_id: syllabus_id}} from one consistent read."""
    from . import _queries

    return _queries.syllabus_index(department_id)


def courses(department_id: int, ids=None) -> list[dict]:
    """{id, code, title} of the department's courses (or only `ids`), by code."""
    from . import _queries

    return _queries.courses(department_id, ids)
