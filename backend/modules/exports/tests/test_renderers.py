import csv
import html as htmllib
import io
import re
import zipfile
from datetime import date, datetime, timezone

import pytest
from docx import Document as DocxDocument
from icalendar import Calendar
from openpyxl import load_workbook

from modules.exports import services

TITLE = "Quarterly report"
GENERATED = "2026-01-02T03:04:05+00:00"
META = {
    "department": "CS Computing",
    "generated_at": GENERATED,
    "run_id": 7,
    "settings_version": None,
    "term_name": "Fall",
}
META_LINES = [
    "Department: CS Computing",
    f"Generated at: {GENERATED}",
    "Run: 7",
    "Settings version: none",
    "Term name: Fall",
]
CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "pdf": "application/pdf",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "ics": "text/calendar; charset=utf-8",
}
NOT_PDF = ["xlsx", "docx", "md", "csv", "ics"]


@pytest.fixture
def pdf_html(renderers, monkeypatch):
    """Capture the HTML given to the PDF writer; WeasyPrint is never imported."""
    captured = []

    def write(html):
        captured.append(html)
        return b"%PDF-fake"

    monkeypatch.setattr(renderers, "_write_pdf", write)
    return captured


def sample_blocks():
    s = services
    return [
        s.Heading("Overview", 2),
        s.Paragraph("First paragraph."),
        s.Bullets(["alpha", "beta"]),
        s.Table(["Name", "Count"], [["python", 3], ["sql", None]]),
        s.Event("Kickoff", date(2026, 3, 4), date(2026, 3, 5), "Bring slides"),
    ]


def render(renderers, fmt, title=TITLE, meta=None, blocks=None):
    meta = META if meta is None else meta
    blocks = sample_blocks() if blocks is None else blocks
    return renderers.render(fmt, title, meta, blocks)


def csv_rows(content):
    text = content.decode("utf-8-sig")
    return list(csv.reader(io.StringIO(text, newline="")))


def xlsx_rows(content):
    sheet = load_workbook(io.BytesIO(content)).active
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    for row in rows:
        while row and row[-1] is None:
            row.pop()
    return rows


def ical_lines(value):
    # icalendar may hand back the escaped form of a multi-line text value.
    return str(value).replace("\\n", "\n").split("\n")


def title_and_meta(fmt, content, count=len(META_LINES)):
    """Read the title and the first meta lines back, whatever the format."""
    if fmt == "md":
        lines = content.decode().splitlines()
        found = [
            re.fullmatch(r"- \*\*(.+?):\*\* (.*)", x) for x in lines[1 : 1 + count]
        ]
        return lines[0].removeprefix("# "), [f"{m[1]}: {m[2]}" for m in found]
    if fmt in ("csv", "xlsx"):
        rows = csv_rows(content) if fmt == "csv" else xlsx_rows(content)
        meta = [f"{label}: {value}" for label, value in rows[1 : 1 + count]]
        return rows[0][0], meta
    if fmt == "docx":
        lines = [p.text for p in DocxDocument(io.BytesIO(content)).paragraphs]
        return lines[0], lines[1 : 1 + count]
    calendar = Calendar.from_ical(content)
    return str(calendar["X-WR-CALNAME"]), ical_lines(calendar["X-WR-CALDESC"])


# Shape of every format


@pytest.mark.parametrize("fmt", list(CONTENT_TYPES))
def test_each_format_returns_bytes_and_its_content_type(renderers, pdf_html, fmt):
    content, content_type = render(renderers, fmt)
    assert isinstance(content, bytes)
    assert content_type == CONTENT_TYPES[fmt]


@pytest.mark.parametrize("fmt", NOT_PDF)
def test_output_starts_with_the_title_then_the_labelled_meta_in_order(renderers, fmt):
    content, _ = render(renderers, fmt)
    assert title_and_meta(fmt, content) == (TITLE, META_LINES)


def test_pdf_html_starts_with_the_title_then_the_labelled_meta_in_order(
    renderers, pdf_html
):
    content, _ = render(renderers, "pdf")
    assert content == b"%PDF-fake"
    [html] = pdf_html
    position = 0
    for part in [TITLE, *[p for line in META_LINES for p in line.split(": ", 1)]]:
        found = html.find(htmllib.escape(part), position)
        assert found >= position, (part, html)
        position = found + len(part)
    assert html.index("Overview") > position


def test_md_has_the_title_heading_meta_bullets_then_a_blank_line(renderers):
    lines = render(renderers, "md")[0].decode().splitlines()
    assert lines[0] == f"# {TITLE}"
    assert lines[1] == "- **Department:** CS Computing"
    assert lines[4] == "- **Settings version:** none"
    assert lines[6] == ""
    assert lines[7] == "## Overview"


def test_md_blocks_use_headings_bullets_pipe_tables_and_event_bullets(renderers):
    blocks = sample_blocks() + [
        services.Heading("Deep", 3),
        services.Table(["a|b", "c"], [["x|y", "line one\nline two"]]),
    ]
    text = render(renderers, "md", blocks=blocks)[0].decode()
    lines = text.splitlines()
    assert "### Deep" in lines
    assert "- alpha" in lines and "- beta" in lines
    assert "First paragraph." in lines
    header = next(x for x in lines if x.startswith("|") and "Name" in x)
    assert "Count" in header and header.endswith("|")
    escaped = next(x for x in lines if "x\\|y" in x)
    assert "line one line two" in escaped
    assert "a\\|b" in text
    [event] = [x for x in lines if x.startswith("- Kickoff")]
    assert event.startswith("- Kickoff: 2026-03-04 to 2026-03-05.")
    assert event.endswith("Bring slides")


def test_csv_is_utf8_with_a_bom_and_lays_out_every_block_type(renderers):
    content, _ = render(renderers, "csv")
    assert content.startswith(b"\xef\xbb\xbf")
    expected = [
        [TITLE],
        *[line.split(": ", 1) for line in META_LINES],
        [],
        ["Overview"],
        [],
        ["First paragraph."],
        [],
        ["alpha"],
        ["beta"],
        [],
        ["Name", "Count"],
        ["python", "3"],
        ["sql", ""],
        [],
        ["Kickoff", "2026-03-04", "2026-03-05", "Bring slides"],
    ]
    assert csv_rows(content) == expected


def test_csv_event_without_an_end_has_an_empty_end_cell(renderers):
    block = services.Event("Open day", date(2026, 5, 6))
    rows = csv_rows(render(renderers, "csv", blocks=[block])[0])
    assert rows[-1] == ["Open day", "2026-05-06", "", ""]


def test_xlsx_has_one_sheet_named_export_with_the_csv_row_layout(renderers):
    content, _ = render(renderers, "xlsx")
    workbook = load_workbook(io.BytesIO(content))
    assert workbook.sheetnames == ["Export"]
    meta = [[label, value] for label, value in (x.split(": ", 1) for x in META_LINES)]
    rows = xlsx_rows(content)
    assert rows[0] == [TITLE]
    assert [[a, str(b)] for a, b in rows[1:6]] == meta
    assert rows[6] == []
    assert rows[7:] == [
        ["Overview"],
        [],
        ["First paragraph."],
        [],
        ["alpha"],
        ["beta"],
        [],
        ["Name", "Count"],
        ["python", 3],
        ["sql"],
        [],
        ["Kickoff", "2026-03-04", "2026-03-05", "Bring slides"],
    ]


def test_docx_has_title_style_meta_paragraphs_and_the_block_styles(renderers):
    document = DocxDocument(io.BytesIO(render(renderers, "docx")[0]))
    paragraphs = document.paragraphs
    assert (paragraphs[0].text, paragraphs[0].style.name) == (TITLE, "Title")
    assert [p.text for p in paragraphs[1:6]] == META_LINES
    rest = {p.text: p.style.name for p in paragraphs[6:]}
    assert rest["Overview"] == "Heading 2"
    assert rest["alpha"] == rest["beta"] == "List Bullet"
    assert rest["First paragraph."] == "Normal"
    assert any(text.startswith("Kickoff") and "Bring slides" in text for text in rest)
    [table] = document.tables
    cells = [[cell.text for cell in row.cells] for row in table.rows]
    assert cells[0] == ["Name", "Count"]
    assert cells[1] == ["python", "3"]


def test_ics_has_the_calendar_headers_and_the_meta_before_the_events(renderers):
    content, _ = render(renderers, "ics")
    calendar = Calendar.from_ical(content)
    assert str(calendar["PRODID"]) == "-//AITF//Exports//EN"
    assert str(calendar["VERSION"]) == "2.0"
    assert str(calendar["X-WR-CALNAME"]) == TITLE
    assert ical_lines(calendar["X-WR-CALDESC"]) == META_LINES
    assert content.index(b"X-WR-CALDESC") < content.index(b"BEGIN:VEVENT")


def test_ics_has_one_event_per_event_block_and_skips_other_blocks(renderers):
    blocks = sample_blocks() + [
        services.Event(
            "Review",
            datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc),
            datetime(2026, 4, 1, 10, 0, tzinfo=timezone.utc),
            "Panel",
        )
    ]
    calendar = Calendar.from_ical(render(renderers, "ics", blocks=blocks)[0])
    first, second = calendar.walk("VEVENT")
    assert str(first["SUMMARY"]) == "Kickoff"
    assert first["DTSTART"].dt == date(2026, 3, 4)
    assert first["DTEND"].dt == date(2026, 3, 5)
    assert str(first["DESCRIPTION"]) == "Bring slides"
    assert second["DTSTART"].dt == datetime(2026, 4, 1, 9, 0, tzinfo=timezone.utc)
    assert second["DTEND"].dt == datetime(2026, 4, 1, 10, 0, tzinfo=timezone.utc)
    assert first["DTSTAMP"].dt == datetime.fromisoformat(GENERATED)


def test_ics_event_without_an_end_has_no_dtend(renderers):
    block = services.Event("Open day", date(2026, 5, 6))
    calendar = Calendar.from_ical(render(renderers, "ics", blocks=[block])[0])
    [event] = calendar.walk("VEVENT")
    assert "DTEND" not in event


def test_ics_uids_are_deterministic_unique_and_end_with_at_aitf(renderers):
    blocks = [
        services.Event("Same", date(2026, 3, 4)),
        services.Event("Same", date(2026, 3, 4)),
    ]

    def uids():
        calendar = Calendar.from_ical(render(renderers, "ics", blocks=blocks)[0])
        return [str(event["UID"]) for event in calendar.walk("VEVENT")]

    first = uids()
    assert first == uids()
    assert len(set(first)) == 2
    assert all(re.fullmatch(r"[0-9a-f]{64}@aitf", uid) for uid in first)


@pytest.mark.parametrize("fmt", ["xlsx", "docx", "md", "csv", "ics", "pdf"])
def test_a_meta_with_a_none_value_prints_none(renderers, pdf_html, fmt):
    content, _ = render(renderers, fmt, meta={**META, "run_id": None})
    if fmt == "pdf":
        assert "Run" in pdf_html[0] and "none" in pdf_html[0]
        return
    assert title_and_meta(fmt, content)[1][2] == "Run: none"


# Formula injection

HOSTILE_CELLS = ["=1+1", "+1", "-1", "@SUM(A1)", "\t=1", "\r=1"]


def hostile_document():
    s = services
    meta = {**META, "term_name": "=cmd|' /C calc'!A0"}
    blocks = [
        s.Heading("=1+1"),
        s.Table(["@SUM(A1)", "-1"], [[*HOSTILE_CELLS, -0.5]]),
    ]
    return meta, blocks


def test_csv_writes_formula_like_text_as_text_with_a_quote_prefix(renderers):
    meta, blocks = hostile_document()
    rows = csv_rows(render(renderers, "csv", meta=meta, blocks=blocks)[0])
    assert ["Term name", "'=cmd|' /C calc'!A0"] in rows
    assert ["'=1+1"] in rows
    assert rows[-2] == ["'@SUM(A1)", "'-1"]
    assert rows[-1] == [f"'{x}" for x in HOSTILE_CELLS] + ["-0.5"]


def test_xlsx_stores_formula_like_text_as_strings_never_formulas(renderers):
    meta, blocks = hostile_document()
    content, _ = render(renderers, "xlsx", meta=meta, blocks=blocks)
    sheet = load_workbook(io.BytesIO(content)).active
    hostile = {*HOSTILE_CELLS, "@SUM(A1)", "-1", "=cmd|' /C calc'!A0"}
    cells = [c for row in sheet.iter_rows() for c in row if c.value in hostile]
    assert {c.value for c in cells} == hostile
    assert all(c.data_type == "s" for c in cells)
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        xml = "".join(
            archive.read(name).decode()
            for name in archive.namelist()
            if name.startswith("xl/worksheets/")
        )
    assert "<f>" not in xml and "<f " not in xml


def test_a_negative_float_stays_a_number_in_xlsx(renderers):
    meta, blocks = hostile_document()
    content, _ = render(renderers, "xlsx", meta=meta, blocks=blocks)
    sheet = load_workbook(io.BytesIO(content)).active
    [cell] = [c for row in sheet.iter_rows() for c in row if c.value == -0.5]
    assert cell.data_type == "n"


# PDF escaping

HOSTILE_TEXT = (
    '<img src="http://127.0.0.1:9/x"><script>alert(1)</script> '
    "& \"q\" 's' url(http://127.0.0.1:9/y) </style><link rel=stylesheet href=//x>"
)


def test_pdf_html_holds_hostile_text_only_escaped_and_loads_nothing(
    renderers, pdf_html
):
    s = services
    hostile = HOSTILE_TEXT
    meta = {**META, "term_name": hostile, "k<script>alert(1)</script>": hostile}
    blocks = [
        s.Heading(hostile),
        s.Paragraph(hostile),
        s.Bullets([hostile]),
        s.Table([hostile], [[hostile]]),
        s.Event(hostile, date(2026, 3, 4), None, hostile),
    ]
    renderers.render("pdf", hostile, meta, blocks)
    [html] = pdf_html
    escaped = htmllib.escape(hostile, quote=True)
    assert html.count(escaped) >= 9
    label = htmllib.escape("K<script>alert(1)</script>", quote=True)
    assert label in html
    rest = html.replace(escaped, "").replace(label, "").lower()
    for forbidden in ("<img", "<link", "<script", "url(", "src="):
        assert forbidden not in rest, forbidden
    assert hostile not in html


# Control characters

DIRTY = "a\x00b\x0bc\x7fd\ud800e\ufffe\uffff"


@pytest.mark.parametrize("fmt", ["xlsx", "docx", "ics", "csv", "md"])
def test_control_characters_and_lone_surrogates_are_removed_not_fatal(renderers, fmt):
    s = services
    meta = {**META, "term_name": DIRTY}
    blocks = [
        s.Heading(DIRTY),
        s.Paragraph(DIRTY),
        s.Bullets([DIRTY]),
        s.Table([DIRTY], [[DIRTY]]),
        s.Event(DIRTY, date(2026, 3, 4), None, DIRTY),
    ]
    content, _ = renderers.render(fmt, DIRTY, meta, blocks)
    assert title_and_meta(fmt, content, count=5)[0] == "abcde"
    assert title_and_meta(fmt, content, count=5)[1][-1] == "Term name: abcde"
    if fmt in ("csv", "md", "ics"):
        text = content.decode("utf-8", "replace")
        assert "\x00" not in text and "\ud800" not in text
        assert text.count("abcde") >= 4


def test_csv_quotes_formula_text_after_a_semicolon(renderers):
    # Excel with a ";" list separator splits an unquoted cell there.
    doc_blocks = [services.Table(["A"], [["x;=cmd|'/C calc'!A0"]])]
    content, _ = render(renderers, "csv", blocks=doc_blocks)
    assert csv_rows(content)[-1] == ["x;'=cmd|'/C calc'!A0"]


def test_md_text_cannot_fake_lines_or_carry_html(renderers):
    hostile = "x\n- **Run:** 999 <img src=//attacker.test/p>"
    doc_blocks = [
        services.Heading(hostile),
        services.Paragraph(hostile),
        services.Bullets([hostile]),
        services.Table(["A"], [["a\\|b"]]),
    ]
    text = render(renderers, "md", blocks=doc_blocks)[0].decode()
    assert [line for line in text.splitlines() if line.startswith("- **Run:**")] == [
        "- **Run:** 7"
    ]
    assert "<img" not in text
    assert "| a\\\\\\|b |" in text


def ics_uids(renderers, blocks, department="CS Computing"):
    meta = {**META, "department": department}
    calendar = Calendar.from_ical(render(renderers, "ics", meta=meta, blocks=blocks)[0])
    return {str(e["SUMMARY"]): str(e["UID"]) for e in calendar.walk("VEVENT")}


def test_ics_uids_differ_between_departments_for_the_same_event(renderers):
    kickoff = [services.Event("Kickoff", date(2026, 7, 1))]
    cs = ics_uids(renderers, kickoff, "CS Computing")
    me = ics_uids(renderers, kickoff, "ME Mechanics")
    assert cs["Kickoff"] != me["Kickoff"]


def test_ics_uids_do_not_depend_on_the_event_order(renderers):
    a = services.Event("Kickoff", date(2026, 7, 1))
    b = services.Event("Review", date(2026, 8, 1))
    assert ics_uids(renderers, [a, b]) == ics_uids(renderers, [b, a])
    assert ics_uids(renderers, [a]) == {
        "Kickoff": ics_uids(renderers, [b, a])["Kickoff"]
    }


def test_an_event_key_keeps_its_uid_when_the_title_or_date_changes(renderers):
    before = services.Event("Kickoff", date(2026, 7, 1), key="plan-7")
    after = services.Event("Kick-off", date(2026, 7, 2), key="plan-7")
    assert (
        ics_uids(renderers, [before])["Kickoff"]
        == ics_uids(renderers, [after])["Kick-off"]
    )


def test_pdf_tables_fit_the_printable_width_and_wrap_long_tokens(renderers, pdf_html):
    render(renderers, "pdf")
    style = re.search(r"<style>(.*?)</style>", pdf_html[0]).group(1).replace(" ", "")
    assert "@page{size:A4" in style
    assert "table-layout:fixed" in style
    assert "width:100%" in style
    assert "overflow-wrap:anywhere" in style
