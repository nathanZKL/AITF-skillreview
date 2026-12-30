"""Synthetic documents only; no files from the real syllabus collection."""

import hashlib
import io
import multiprocessing
import os
import socket
import struct
import sys
import time
import zipfile
import zlib
from dataclasses import FrozenInstanceError, replace
from pathlib import Path

import pytest
from docx import Document

from modules.syllabi import services

TEXT = (
    "Course Description\nMECH4035, MECH-4035 and MECH 4035; CSCI 1234.\n"
    "Learning Outcomes\nFall 2025 FA25 SP26 Spring2025 F'19\n"
    + "Students practice analytical reasoning and engineering design. "
    * 6
)


def docx_bytes(text=TEXT):
    output = io.BytesIO()
    doc = Document()
    for line in text.split("\n"):
        doc.add_paragraph(line)
    doc.save(output)
    return output.getvalue()


def odt_bytes(xml=None, text=TEXT):
    if xml is None:
        paragraphs = "".join(f"<text:p>{line}</text:p>" for line in text.split("\n"))
        xml = (
            '<office:document-content xmlns:office="urn:oasis:names:tc:'
            'opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:'
            'opendocument:xmlns:text:1.0"><office:body><office:text>'
            f"{paragraphs}</office:text></office:body></office:document-content>"
        ).encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("content.xml", xml)
    return output.getvalue()


def pdf_bytes(text=TEXT, pages=1, compressed=False):
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = (
        b"BT /F1 10 Tf 30 750 Td 12 TL "
        + b" T* ".join(f"({line}) Tj".encode() for line in escaped.split("\n"))
        + b" ET"
    )
    if compressed:
        stream = zlib.compress(stream)
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {pages} /Kids [".encode()
        + b" ".join(f"{5 + n} 0 R".encode() for n in range(pages))
        + b"] >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream)}".encode()
        + (b" /Filter /FlateDecode" if compressed else b"")
        + b" >>\nstream\n"
        + stream
        + b"\nendstream",
    ]
    objects += [
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 3 0 R >> >> /Contents 4 0 R >>"
        for _ in range(pages)
    ]
    output = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for number, obj in enumerate(objects, 1):
        offsets.append(len(output))
        output.extend(f"{number} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref = len(output)
    output.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode())
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(
        f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(output)


def sleep_parser(kind, content):
    Path(content.decode()).write_text(str(os.getpid()))
    time.sleep(30)


def dead_parser(kind, content):
    os._exit(7)


def limits_parser(kind, content):
    import resource

    return str(resource.getrlimit(resource.RLIMIT_AS)[0]), None, False


@pytest.mark.parametrize(
    "name,build,kind",
    [
        ("Syllabus.pdf", pdf_bytes, "pdf"),
        ("syllabus.docx", docx_bytes, "docx"),
        ("syllabus.odt", odt_bytes, "odt"),
    ],
)
def test_extracts_synthetic_formats_and_text_metadata(name, build, kind):
    payload = build()
    result = services.extract(name, payload)
    assert result.kind == kind
    assert result.status == "ok", result.message
    assert "Course Description" in result.text
    assert "Students practice analytical reasoning" in result.text
    assert result.sha256 == hashlib.sha256(payload).hexdigest()
    assert result.course_codes == ["MECH 4035", "CSCI 1234"]
    assert result.terms == ["2025-fall", "2026-spring", "2025-spring", "2019-fall"]
    assert result.looks_like_syllabus
    assert not result.truncated
    assert not result.message
    if kind == "pdf":
        assert result.pages == 1
        assert result.chars_per_page == len(result.text)
    else:
        assert result.pages is None
        assert result.chars_per_page is None
    with pytest.raises(FrozenInstanceError):
        result.text = "changed"


@pytest.mark.parametrize(
    "name,payload,kind,status",
    [
        ("scan.pdf", pdf_bytes(""), "pdf", "scanned"),
        ("short.pdf", pdf_bytes("tiny"), "pdf", "scanned"),
        ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "doc", "legacy_doc"),
        ("sheet.xlsx", b"random", "spreadsheet", "unsupported"),
        ("sheet.ods", b"random", "spreadsheet", "unsupported"),
        ("sheet.xls", b"random", "spreadsheet", "unsupported"),
        ("sheet.csv", b"random", "spreadsheet", "unsupported"),
        ("file.txt", b"hello", "other", "unsupported"),
        ("bad.pdf", b"random bytes", "pdf", "error"),
        ("bad.docx", b"random bytes", "docx", "error"),
        ("bad.odt", b"random bytes", "odt", "error"),
        ("empty.docx", docx_bytes("  \n "), "docx", "empty"),
        ("empty.odt", odt_bytes(text="  \n "), "odt", "empty"),
    ],
)
def test_classifies_unreadable_empty_and_unsupported_files(name, payload, kind, status):
    result = services.extract(name, payload)
    assert (result.kind, result.status) == (kind, status)
    if status == "error":
        assert result.message


@pytest.mark.parametrize(
    "term,expected",
    [
        ("Fall 2025", "2025-fall"),
        ("FA25", "2025-fall"),
        ("SP26", "2026-spring"),
        ("Spring2025", "2025-spring"),
        ("F'19", "2019-fall"),
    ],
)
def test_normalizes_each_term_form(term, expected):
    assert services.extract("term.odt", odt_bytes(text=term)).terms == [expected]


def test_codes_come_from_text_with_boundaries_and_appearance_order():
    result = services.extract(
        "MECH9999.odt",
        odt_bytes(
            text=(
                "cven-1000 BIOE1001 CSCY 1002 ELEC-1003 cven 1000 "
                "MECH1004X XMECH1005 MECH10060"
            )
        ),
    )
    assert result.course_codes == ["CVEN 1000", "BIOE 1001", "CSCY 1002", "ELEC 1003"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("a document with no headings", False),
        ("Course Description", False),
        ("Course Description\nLearning Outcomes", True),
        ("Learning Objectives\nGrading", True),
        ("Schedule\nPrerequisites", True),
        ("Textbook\nInstructor", True),
        ("Office Hours\nGrading", True),
        ("Learning Outcomes\nLearning Objectives", False),
        ("Evaluation Rubric\nAccuracy: 1-5\nClarity: 1-5\nCompleteness: 1-5", False),
        ("We will schedule meetings with the instructor as needed.", False),
    ],
)
def test_requires_two_distinct_syllabus_headings(text, expected):
    result = services.extract("headings.odt", odt_bytes(text=text))
    assert result.looks_like_syllabus is expected


def test_payload_and_page_limits():
    assert (
        services.extract("large.pdf", b"x" * (25 * 1024**2 + 1)).status == "unsupported"
    )
    assert services.extract("pages.pdf", pdf_bytes(pages=201)).status == "unsupported"


@pytest.mark.parametrize("kind", ["docx", "odt"])
def test_zip_limit_checks_directory_sizes_before_reading_entries(kind):
    # The central directory is readable, but the compressed stream is corrupt.
    payload = bytearray(odt_bytes())
    central = payload.index(b"PK\x01\x02")
    struct.pack_into("<I", payload, central + 24, 50 * 1024**2 + 1)
    name_size, extra_size = struct.unpack_from("<HH", payload, 26)
    payload[30 + name_size + extra_size] = 0xFF
    result = services.extract(f"bomb.{kind}", bytes(payload))
    assert result.status == "unsupported", result.message


def test_timeout_kills_and_reaps_spawned_parser(monkeypatch, tmp_path):
    marker = tmp_path / "child-pid"
    monkeypatch.setattr(services, "_parse_document", sleep_parser)
    before = {child.pid for child in multiprocessing.active_children()}
    started = time.monotonic()
    result = services.extract("sleep.docx", str(marker).encode(), timeout=1)
    assert time.monotonic() - started < 5
    assert (result.status, result.message) == ("error", "parse timed out")
    assert marker.exists(), "parser hook must have started in the child"
    with pytest.raises(ProcessLookupError):
        os.kill(int(marker.read_text()), 0)
    assert {child.pid for child in multiprocessing.active_children()} == before


def test_child_exit_returns_error(monkeypatch):
    monkeypatch.setattr(services, "_parse_document", dead_parser)
    result = services.extract("dead.docx", b"payload", timeout=2)
    assert result.status == "error"
    assert result.message


@pytest.mark.skipif(
    sys.platform != "linux",
    reason="RLIMIT_AS is enforced on Linux workers; macOS does not enforce it",
)
def test_linux_child_enforces_one_gib_address_space(monkeypatch):
    monkeypatch.setattr(services, "_parse_document", limits_parser)
    result = services.extract("limits.docx", b"payload")
    assert result.status == "ok", result.message
    assert int(result.text) <= 1024**3


def test_inflated_pdf_is_capped_without_parent_failure():
    payload = pdf_bytes("A" * 2_000_001, compressed=True)
    assert len(payload) < 10_000
    result = services.extract("inflate.pdf", payload, timeout=15)
    assert result.truncated or result.status == "error"
    assert len(result.text) <= 2_000_000
    if result.truncated:
        assert len(result.text) == 2_000_000


def test_malformed_pdf_with_broken_xref_and_truncated_stream():
    payload = pdf_bytes()
    payload = payload[: payload.index(b"stream\n") + 15] + b"\nxref\nBROKEN\n%%EOF"
    result = services.extract("malformed.pdf", payload)
    assert result.status == "error"
    assert result.message


@pytest.mark.parametrize("form", ["external", "padded", "utf16"])
def test_odt_declarations_are_rejected_without_external_access(form):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.settimeout(0.1)
        port = listener.getsockname()[1]
        declaration = (
            f'<!DOCTYPE x [<!ENTITY a SYSTEM "http://127.0.0.1:{port}/x">]>'
            if form == "external"
            else '<!DOCTYPE x [<!ENTITY a "EXPANDED">]>'
        )
        xml = (" " * (4096 if form == "padded" else 0)) + declaration + "<x>&a;</x>"
        payload = xml.encode("utf-16" if form == "utf16" else "utf-8")
        result = services.extract("hostile.odt", odt_bytes(xml=payload))
        assert result.status == "unsupported", result.message
        assert not result.text
        with pytest.raises(TimeoutError):
            listener.accept()


def test_odt_external_entity_on_port_nine_is_rejected():
    xml = b'<!DOCTYPE x [<!ENTITY a SYSTEM "http://127.0.0.1:9/x">]><x>&a;</x>'
    assert services.extract("hostile.odt", odt_bytes(xml=xml)).status == "unsupported"


def extraction(text, sha=None, codes=()):
    return services.Extraction(
        sha256=sha or hashlib.sha256(text.encode()).hexdigest(),
        kind="docx",
        status="ok",
        text=text,
        truncated=False,
        pages=None,
        chars_per_page=None,
        course_codes=list(codes),
        terms=[],
        looks_like_syllabus=False,
        message="",
    )


def test_exact_duplicate_group_keeps_first_tie():
    payload = docx_bytes("same text")
    first = services.extract("first.docx", payload)
    second = services.extract("second.docx", payload)
    assert services.group_duplicates([("b", first), ("a", second), ("c", first)]) == [
        services.DuplicateGroup("exact", ["b", "a", "c"], "b")
    ]


def test_near_duplicate_uses_word_five_grams():
    text = " ".join(f"word{i}" for i in range(100))
    edited = text + " extra"
    items = [("first", extraction(text)), ("second", extraction(edited))]
    assert services.group_duplicates(items) == [
        services.DuplicateGroup("near", ["first", "second"], "second")
    ]
    # Equal vocabulary in reversed order is not a 5-gram match.
    assert (
        services.group_duplicates(
            [
                ("first", extraction(text)),
                ("reversed", extraction(" ".join(text.split()[::-1]))),
            ]
        )
        == []
    )


def test_short_version_shares_a_course_and_keeps_longer_text():
    items = [
        ("short", extraction("brief", codes=["MECH 4035"])),
        (
            "long",
            extraction("A substantially longer course document", codes=["MECH 4035"]),
        ),
    ]
    assert services.group_duplicates(items) == [
        services.DuplicateGroup("short_version", ["short", "long"], "long")
    ]
    assert (
        services.group_duplicates(
            [("short", replace(items[0][1], course_codes=["CSCI 1000"])), items[1]]
        )
        == []
    )


def test_unrelated_empty_and_short_different_texts_do_not_group():
    assert (
        services.group_duplicates(
            [
                ("one", extraction("birds fly across the northern sky")),
                ("two", extraction("different concepts in computer science today")),
                ("three", extraction("alpha beta")),
                ("four", extraction("gamma delta")),
                ("empty", extraction("")),
                ("blank", extraction("", sha="different")),
            ]
        )
        == []
    )


def test_duplicate_group_order_is_repeatable():
    items = [
        ("z", extraction("same")),
        ("b", extraction("different")),
        ("a", extraction("same")),
        ("c", extraction("different")),
    ]
    expected = [
        services.DuplicateGroup("exact", ["z", "a"], "z"),
        services.DuplicateGroup("exact", ["b", "c"], "b"),
    ]
    assert services.group_duplicates(items) == expected
    assert services.group_duplicates(items) == expected


def blank_lines_parser(kind, content):
    return "\n" * 30_000 + "ordinary document", None, False


def test_blank_lines_do_not_stall_quality_checks(monkeypatch):
    import signal

    def expired(signum, frame):
        raise TimeoutError("quality checks stalled on blank lines")

    monkeypatch.setattr(services, "_parse_document", blank_lines_parser)
    previous = signal.signal(signal.SIGALRM, expired)
    signal.setitimer(signal.ITIMER_REAL, 2)
    try:
        result = services.extract("whitespace.docx", b"payload", timeout=1)
        assert result.status == "ok", result.message
        assert not result.looks_like_syllabus
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


@pytest.mark.parametrize("kind", ["docx", "odt"])
def test_zip_limit_sums_all_entries(kind):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        archive.writestr("one", b"a")
        archive.writestr("two", b"b")
    payload = bytearray(output.getvalue())
    offset = 0
    for _ in range(2):
        central = payload.index(b"PK\x01\x02", offset)
        struct.pack_into("<I", payload, central + 24, 26 * 1024**2)
        offset = central + 46
    result = services.extract(f"sum.{kind}", bytes(payload))
    assert result.status == "unsupported", result.message


@pytest.mark.parametrize("kind,build", [("docx", docx_bytes), ("odt", odt_bytes)])
def test_document_text_is_capped_and_metadata_is_retained(kind, build):
    payload = build(text="MECH4035 Fall 2025\n" + "x" * 2_000_000)
    result = services.extract(f"long.{kind}", payload)
    assert result.status == "ok", result.message
    assert result.truncated
    assert len(result.text) == 2_000_000
    assert result.course_codes == ["MECH 4035"]
    assert result.terms == ["2025-fall"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("one two three four five six seven eight", True),
        ("one two three four five six seven", False),
    ],
)
def test_near_duplicate_jaccard_threshold(text, expected):
    groups = services.group_duplicates(
        [("original", extraction(text)), ("edit", extraction(text + " extra"))]
    )
    assert bool(groups) is expected
    if expected:
        assert groups[0].kind == "near"


def test_short_version_requires_strictly_less_than_forty_percent():
    assert (
        services.group_duplicates(
            [
                ("short", extraction("abcd", codes=["MECH 4035"])),
                ("long", extraction("0123456789", codes=["MECH 4035"])),
            ]
        )
        == []
    )


def test_pdf_unmapped_glyph_does_not_discard_readable_text():
    readable = "Readable syllabus content. " * 20
    result = services.extract("unmapped.pdf", pdf_bytes("\x01" + readable))
    assert result.status == "ok", result.message
    assert readable.strip() in result.text


def course_whitespace_parser(kind, content):
    return "CSCI" + " " * 50_000, None, False


def test_course_whitespace_does_not_stall_quality_checks(monkeypatch):
    monkeypatch.setattr(services, "_parse_document", course_whitespace_parser)
    started = time.monotonic()
    result = services.extract("whitespace.docx", b"payload", timeout=1)
    assert result.status == "ok", result.message
    assert time.monotonic() - started < 2
    assert result.course_codes == []


def test_short_version_keep_is_still_compared_for_near_duplicates():
    text = " ".join(f"word{i}" for i in range(100))
    items = [
        ("A", extraction(text, codes=["MECH 4035"])),
        ("B", extraction(text + " extra", codes=["MECH 4035"])),
        ("S", extraction("brief", codes=["MECH 4035"])),
    ]
    assert services.group_duplicates(items) == [
        services.DuplicateGroup("near", ["A", "B"], "B"),
        services.DuplicateGroup("short_version", ["B", "S"], "B"),
    ]


def test_exact_duplicate_keep_is_still_compared_for_near_duplicates():
    text = " ".join(f"word{i}" for i in range(100))
    first = extraction(text)
    items = [("A", first), ("copy", first), ("B", extraction(text + " extra"))]
    assert services.group_duplicates(items) == [
        services.DuplicateGroup("exact", ["A", "copy"], "A"),
        services.DuplicateGroup("near", ["A", "B"], "B"),
    ]


def test_short_first_does_not_merge_unrelated_long_documents():
    text = " ".join(f"alpha{i:03d}" for i in range(100))
    unrelated = " ".join(f"omega{i:03d}" for i in range(100))
    items = [
        ("S", extraction("brief", codes=["MECH 4035"])),
        ("A", extraction(text, codes=["MECH 4035"])),
        ("unrelated", extraction(unrelated, codes=["MECH 4035"])),
    ]
    assert services.group_duplicates(items) == [
        services.DuplicateGroup("short_version", ["S", "A"], "A"),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "Scores that fall 10 points below",
        "The spring 25 assessment is complete",
        "FA 25 SP 26 F' 19",
        "fa25 sp26 f'19",
        "Fall25 Spring25",
    ],
)
def test_prose_and_nonstandard_term_forms_do_not_create_terms(text):
    result = services.extract("prose.odt", odt_bytes(text=text))
    assert result.terms == []


@pytest.mark.parametrize(
    "text,expected",
    [
        ("fall 2025", "2025-fall"),
        ("SPRING 2026", "2026-spring"),
        ("Spring2025", "2025-spring"),
    ],
)
def test_full_season_names_accept_only_four_digit_years(text, expected):
    result = services.extract("term.odt", odt_bytes(text=text))
    assert result.terms == [expected]


def _extract_in_daemon(queue):
    result = services.extract("daemon.docx", docx_bytes())
    queue.put((result.status, result.message, result.course_codes))


def test_extract_works_inside_a_daemonic_process():
    # Celery prefork children are daemonic and may not start multiprocessing children.
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    process = context.Process(target=_extract_in_daemon, args=(queue,), daemon=True)
    process.start()
    try:
        status, message, codes = queue.get(timeout=60)
    finally:
        process.join(10)
    assert (status, message) == ("ok", "")
    assert codes == ["MECH 4035", "CSCI 1234"]


@pytest.mark.parametrize(
    "name,payload,status",
    [
        ("scan.pdf", pdf_bytes(""), "scanned"),
        ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1rest", "legacy_doc"),
        ("empty.docx", docx_bytes("  \n "), "empty"),
        ("file.txt", b"hello", "unsupported"),
    ],
)
def test_unreadable_files_explain_themselves(name, payload, status):
    result = services.extract(name, payload)
    assert result.status == status
    assert result.message


def nul_parser(kind, content):
    return "Course\x00 Description \ud800 text", None, False


def test_parsed_text_drops_nul_and_unpaired_surrogates(monkeypatch):
    monkeypatch.setattr(services, "_parse_document", nul_parser)
    result = services.extract("nul.docx", b"payload")
    assert result.status == "ok", result.message
    assert result.text == "Course Description ? text"
    result.text.encode("utf-8")  # PostgreSQL text needs valid UTF-8 without NUL


@pytest.mark.parametrize(
    "output",
    [
        '{"status": "ok", "text": 5}',
        '{"status": "owned", "text": ""}',
        '{"status": "ok", "text": "", "course_codes": [1]}',
        '{"status": "ok", "text": "", "terms": "2025-fall"}',
    ],
)
def test_parent_refuses_a_malformed_child_result(monkeypatch, output):
    monkeypatch.setattr(services, "_CHILD", f"print({output!r})")
    result = services.extract("child.docx", b"payload")
    assert (result.status, result.text) == ("error", "")
    assert result.message


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Summer 2026", "2026-summer"),
        ("summer2026", "2026-summer"),
        ("SU26", "2026-summer"),
    ],
)
def test_summer_terms_are_recognized(text, expected):
    assert services.extract("term.odt", odt_bytes(text=text)).terms == [expected]
