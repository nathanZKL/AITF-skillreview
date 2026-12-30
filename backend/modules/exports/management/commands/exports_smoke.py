import io
import zipfile
from datetime import date, datetime, timezone

from django.core.management.base import BaseCommand, CommandError
from docx import Document as DocxDocument
from icalendar import Calendar
from openpyxl import load_workbook

from modules.exports import renderers, services

TITLE = "Smoke export"


def _document():
    hostile = '=1+1 <img src="http://127.0.0.1:9/x"> @SUM(A1)'
    meta = {
        "department": "SMK Smoke",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "run_id": None,
        "settings_version": None,
        "note": hostile,
    }
    blocks = [
        services.Heading(hostile),
        services.Paragraph(hostile),
        services.Bullets(["one", hostile]),
        services.Table(["Name", "Count"], [[hostile, 1], ["b", None]]),
        # The skills export's eleven columns, with one long unbroken token.
        services.Table(
            [
                "Rank",
                "Key",
                "Skill",
                "Status",
                "Computed total",
                "Override total",
                "Demand",
                "Growth",
                "Growth label",
                "Gap",
                "Expert",
            ],
            [
                [
                    1,
                    "retrievalaugmentedgeneration",
                    "RetrievalAugmentedGeneration",
                    "active",
                    0.8123,
                    0.9,
                    0.7,
                    0.25,
                    "insufficient data",
                    0.5,
                    0.0,
                ]
            ],
        ),
        services.Event("Kickoff", date(2026, 3, 4), date(2026, 3, 5), hostile),
    ]
    return meta, blocks


def _check(fmt, content):
    if fmt == "pdf":
        assert content.startswith(b"%PDF-")
    elif fmt in ("xlsx", "docx"):
        assert content.startswith(b"PK") and zipfile.is_zipfile(io.BytesIO(content))
        (load_workbook if fmt == "xlsx" else DocxDocument)(io.BytesIO(content))
    elif fmt in ("md", "csv"):
        assert content.decode("utf-8-sig").lstrip("# ").startswith(TITLE)
    else:
        assert len(Calendar.from_ical(content).walk("VEVENT")) == 1


class Command(BaseCommand):
    help = "Render one synthetic document in every export format, for real."

    def handle(self, *args, **options):
        meta, blocks = _document()
        failed = []
        for fmt in services.FORMATS:
            try:
                content, _ = renderers.render(fmt, TITLE, meta, blocks)
                _check(fmt, content)
                if fmt == "pdf":
                    html = renderers._pdf_html(TITLE, meta, blocks)
                    if overflow := renderers._pdf_overflow(html):
                        raise ValueError("; ".join(overflow))
            except Exception as exc:
                failed.append(f"{fmt}: {exc!r}")
                continue
            self.stdout.write(f"{fmt} ok {len(content)} bytes")
        if failed:
            raise CommandError("; ".join(failed))
