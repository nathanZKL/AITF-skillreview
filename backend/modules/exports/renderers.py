import csv
import hashlib
import html
import io
import re
from collections import Counter
from datetime import date, datetime

from docx import Document as DocxDocument
from icalendar import Calendar, vText
from icalendar import Event as IcsEvent
from openpyxl import Workbook

from .services import Bullets, Event, Heading, Paragraph, Table

CONTENT_TYPES = {
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
    "md": "text/markdown; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "ics": "text/calendar; charset=utf-8",
}
LABELS = {
    "run_id": "Run",
    "settings_version": "Settings version",
    "department": "Department",
    "generated_at": "Generated at",
}
ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
# Excel with a ";" list separator starts a new cell after each ";".
SEMICOLON_FORMULA = re.compile(r";(?=[=+\-@\t\r])")


def _clean(value):
    """The one place text is made safe for XML-based and text formats."""
    return ILLEGAL.sub("", str(value))


def _text(value):
    if value is None:
        return "none"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return _clean(value)


def _label(key):
    return LABELS.get(key) or _clean(key.replace("_", " ").capitalize())


def _meta(meta):
    return [(_label(key), _text(value)) for key, value in meta.items()]


def _level(block):
    return min(max(int(block.level), 1), 3)


def _event_line(event):
    line = f"{_text(event.title)}: {_text(event.start)}"
    if event.end is not None:
        line += f" to {_text(event.end)}"
    line += "."
    if event.description:
        line += f" {_text(event.description)}"
    return line


def _cell(value):
    if isinstance(value, str):
        return _clean(value)
    return value


def _grid(title, meta, blocks):
    """Rows shared by csv and xlsx: title, meta, then each block after a blank row."""
    rows = [[title], *([label, value] for label, value in _meta(meta))]
    for block in blocks:
        rows.append([])
        match block:
            case Heading(text=text) | Paragraph(text=text):
                rows.append([text])
            case Bullets(items=items):
                rows.extend([item] for item in items)
            case Table(columns=columns, rows=table_rows):
                rows.append(list(columns))
                rows.extend(list(row) for row in table_rows)
            case Event():
                end = "" if block.end is None else block.end.isoformat()
                rows.append(
                    [block.title, block.start.isoformat(), end, block.description]
                )
            case _:
                raise ValueError(f"Unknown block: {type(block).__name__}.")
    return [[_cell(value) for value in row] for row in rows]


def _csv_text(value):
    value = SEMICOLON_FORMULA.sub(";'", value)
    return "'" + value if value.startswith(FORMULA_START) else value


def _csv(title, meta, blocks):
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    for row in _grid(_clean(title), meta, blocks):
        writer.writerow(
            [_csv_text(value) if isinstance(value, str) else value for value in row]
        )
    return out.getvalue().encode("utf-8-sig")


def _xlsx(title, meta, blocks):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Export"
    for row in _grid(_clean(title), meta, blocks):
        sheet.append(row)
        for cell in sheet[sheet.max_row] if row else ():
            if isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                # Stored as a shared string, so a spreadsheet never evaluates it.
                cell.data_type = "s"
                cell.quotePrefix = True
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def _md_text(value):
    # One line, no HTML: user text cannot fake a meta line or load an image.
    text = html.escape(_text(value), quote=False)
    return text.replace("\r", " ").replace("\n", " ")


def _md_cell(value):
    return _md_text(value).replace("\\", "\\\\").replace("|", "\\|")


def _md(title, meta, blocks):
    lines = [f"# {_md_text(title)}"]
    lines += [
        f"- **{_md_text(label)}:** {_md_text(value)}" for label, value in _meta(meta)
    ]
    for block in blocks:
        lines.append("")
        match block:
            case Heading(text=text):
                lines.append(f"{'#' * _level(block)} {_md_text(text)}")
            case Paragraph(text=text):
                lines.append(_md_text(text))
            case Bullets(items=items):
                lines += [f"- {_md_text(item)}" for item in items]
            case Table(columns=columns, rows=rows):
                lines.append("| " + " | ".join(map(_md_cell, columns)) + " |")
                lines.append("|" + " --- |" * len(columns))
                lines += [
                    "| " + " | ".join(_md_cell(value) for value in row) + " |"
                    for row in rows
                ]
            case Event():
                lines.append(f"- {_md_text(_event_line(block))}")
            case _:
                raise ValueError(f"Unknown block: {type(block).__name__}.")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _docx(title, meta, blocks):
    document = DocxDocument()
    document.add_heading(_clean(title), 0)
    for label, value in _meta(meta):
        document.add_paragraph(f"{label}: {value}")
    for block in blocks:
        match block:
            case Heading(text=text):
                document.add_heading(_clean(text), _level(block))
            case Paragraph(text=text):
                document.add_paragraph(_clean(text))
            case Bullets(items=items):
                for item in items:
                    document.add_paragraph(_clean(item), style="List Bullet")
            case Table(columns=columns, rows=rows):
                table = document.add_table(
                    rows=1, cols=len(columns), style="Table Grid"
                )
                for cell, name in zip(table.rows[0].cells, columns):
                    cell.text = _clean(name)
                for row in rows:
                    cells = table.add_row().cells
                    for cell, value in zip(cells, row):
                        cell.text = "" if value is None else _text(value)
            case Event():
                document.add_paragraph(_event_line(block))
            case _:
                raise ValueError(f"Unknown block: {type(block).__name__}.")
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def _ics(title, meta, blocks):
    calendar = Calendar()
    calendar.add("prodid", "-//AITF//Exports//EN")
    calendar.add("version", "2.0")
    calendar.add("x-wr-calname", vText(_clean(title)))
    lines = [f"{label}: {value}" for label, value in _meta(meta)]
    calendar.add("x-wr-caldesc", vText("\n".join(lines)))
    stamp = datetime.fromisoformat(meta["generated_at"])
    seen = Counter()
    for block in (b for b in blocks if isinstance(b, Event)):
        identity = block.key or f"{_clean(block.title)}|{block.start}|{block.end}"
        # The count keeps exact duplicates apart without depending on list order.
        seen[identity] += 1
        uid = hashlib.sha256(
            f"{_clean(meta['department'])}|{identity}|{seen[identity]}".encode()
        ).hexdigest()
        event = IcsEvent()
        event.add("uid", f"{uid}@aitf")
        event.add("dtstamp", stamp)
        event.add("dtstart", block.start)
        if block.end is not None:
            event.add("dtend", block.end)
        event.add("summary", vText(_clean(block.title)))
        event.add("description", vText(_clean(block.description)))
        calendar.add_component(event)
    return calendar.to_ical()


def _html(html_text):
    # WeasyPrint needs Pango, so it is imported only when a PDF is made.
    from weasyprint import HTML
    from weasyprint.urls import URLFetcher

    class NoFetch(URLFetcher):
        def fetch(self, url, headers=None):
            raise ValueError(f"Exports may not load {url}")

    return HTML(string=html_text, url_fetcher=NoFetch(fail_on_errors=True))


def _write_pdf(html_text: str) -> bytes:
    from weasyprint.urls import FatalURLFetchingError

    try:
        return _html(html_text).write_pdf()
    except FatalURLFetchingError as exc:
        # A BaseException, which job error handling would not catch.
        raise ValueError(f"Exports may not load any URL: {exc}") from None


def _pdf_overflow(html_text):
    """Describe every laid-out box that reaches past its page's right edge."""
    found = []
    for number, page in enumerate(_html(html_text).render().pages, 1):
        for box in page._page_box.descendants():
            right = box.position_x + box.margin_width()
            if right > page.width + 0.5:
                found.append(
                    f"page {number}: {type(box).__name__} ends at {right:.0f}px"
                    f" on a {page.width:.0f}px page"
                )
    return found


STYLE = (
    "@page{size:A4;margin:15mm}"
    "body{font-family:sans-serif;font-size:10pt}"
    # Fixed layout keeps every column on the page; long tokens wrap anywhere.
    "table{width:100%;table-layout:fixed;border-collapse:collapse}"
    "th,td{border:1px solid #888;padding:2px 4px;text-align:left;"
    "overflow-wrap:anywhere;word-break:break-word}"
)


def _pdf_html(title, meta, blocks):
    def esc(value):
        return html.escape(_text(value), quote=True)

    parts = [
        f"<h1>{esc(title)}</h1>",
        *(f"<p>{esc(label)}: {esc(value)}</p>" for label, value in _meta(meta)),
    ]
    for block in blocks:
        match block:
            case Heading(text=text):
                parts.append(f"<h{_level(block)}>{esc(text)}</h{_level(block)}>")
            case Paragraph(text=text):
                parts.append(f"<p>{esc(text)}</p>")
            case Bullets(items=items):
                items = "".join(f"<li>{esc(item)}</li>" for item in items)
                parts.append(f"<ul>{items}</ul>")
            case Table(columns=columns, rows=rows):
                head = "".join(f"<th>{esc(name)}</th>" for name in columns)
                body = "".join(
                    "<tr>"
                    + "".join(
                        f"<td>{'' if value is None else esc(value)}</td>"
                        for value in row
                    )
                    + "</tr>"
                    for row in rows
                )
                parts.append(
                    f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
                )
            case Event():
                parts.append(f"<p>{esc(_event_line(block))}</p>")
            case _:
                raise ValueError(f"Unknown block: {type(block).__name__}.")
    return (
        f'<!doctype html><html><head><meta charset="utf-8"><style>{STYLE}</style>'
        f"</head><body>{''.join(parts)}</body></html>"
    )


def _pdf(title, meta, blocks):
    return _write_pdf(_pdf_html(title, meta, blocks))


RENDERERS = {
    "xlsx": _xlsx,
    "docx": _docx,
    "pdf": _pdf,
    "md": _md,
    "csv": _csv,
    "ics": _ics,
}


def render(fmt, title, meta, blocks):
    """Return (bytes, content type) for one of the six formats."""
    return RENDERERS[fmt](title, meta, blocks), CONTENT_TYPES[fmt]
