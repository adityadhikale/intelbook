"""Draws a report as an A4 PDF (PLAN.md M10, §20.7) with ReportLab. Pure: data in, bytes out."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from threading import Lock
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib.colors import HexColor
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Flowable,
    Frame,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Spacer,
    TableStyle,
)
from reportlab.platypus import Paragraph as Text
from reportlab.platypus import Table as Grid

from app.reports.content import (
    AUTHOR,
    CREATOR,
    DRAFT_NOTE,
    JOINERS,
    Figures,
    Paragraph,
    Report,
    ReportError,
    Section,
    Table,
    clean,
    day,
    shown,
)

FONTS = Path(__file__).parent / "fonts"
REGULAR, BOLD = "IBMPlexSans", "IBMPlexSans-SemiBold"
_LOCK = Lock()  # the library's font registry is shared, and it is not made for threads

NAVY, INK, MUTED = HexColor("#0B1B3A"), HexColor("#1F2937"), HexColor("#5B6472")
LINE, SHADE, ALERT = HexColor("#D5DAE1"), HexColor("#F3F5F8"), HexColor("#9A3412")
MARGIN = 16 * mm
WIDTH = A4[0] - 2 * MARGIN
PADDING = 4
# The library signs its files in comments. The same length keeps every position in the file right.
SIGNATURES = (
    b"ReportLab Generated PDF document (opensource)",
    b"ReportLab generated PDF document -- digest (opensource)",
)


def _style(name: str, size: float, **more: Any) -> ParagraphStyle:
    values = {"fontName": REGULAR, "textColor": INK, "leading": size * 1.35, **more}
    return ParagraphStyle(name, fontSize=size, **values)


BODY = _style("body", 9.5)
SMALL = _style("small", 8, textColor=MUTED)
CELL = _style("cell", 7.6)
NUMBER = _style("number", 7.6, alignment=TA_RIGHT)
CELL_BOLD = _style("cell-bold", 7.6, fontName=BOLD)
NUMBER_BOLD = _style("number-bold", 7.6, fontName=BOLD, alignment=TA_RIGHT)
HEAD = _style("head", 7.4, fontName=BOLD, textColor=NAVY)
HEAD_NUMBER = _style("head-number", 7.4, fontName=BOLD, textColor=NAVY, alignment=TA_RIGHT)
H1 = _style("h1", 16, fontName=BOLD, textColor=NAVY, spaceAfter=8)
H2 = _style("h2", 10.5, fontName=BOLD, textColor=NAVY, spaceAfter=3)
BIG = _style("big", 13, fontName=BOLD, textColor=NAVY)


def _fonts() -> None:
    if REGULAR not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(REGULAR, str(FONTS / "IBMPlexSans-Regular.ttf")))
        pdfmetrics.registerFont(TTFont(BOLD, str(FONTS / "IBMPlexSans-SemiBold.ttf")))
        pdfmetrics.registerFontFamily(
            REGULAR, normal=REGULAR, bold=BOLD, italic=REGULAR, boldItalic=BOLD
        )


# Marks pasted from Word and the web that the font does not have, as the nearest one it has.
MARKS = str.maketrans(
    {
        **dict.fromkeys(
            "\u25cf\u25cb\u25a0\u25a1\u25aa\u25ab\u25e6\u25ba\u25b6\u25c6\u2605\u2606"
            "\uf0b7\uf0a7\uf0d8",
            "\u2022",
        ),
        **dict.fromkeys("\u2714\uf0fc", "\u2713"),
        **dict.fromkeys("\u2717\u2718\uf0fb", "\u00d7"),
        **dict.fromkeys(JOINERS, ""),
        "\t": " ",
    }
)


def _drawable(value: str) -> str:
    """The text without invisible characters. A letter the font does not have would be left out
    without a word, so it stops the report instead."""
    text = clean(value).translate(MARKS)
    known = pdfmetrics.getFont(REGULAR).face.charToGlyph
    if any(c != "\n" and not c.isspace() and ord(c) not in known for c in text):
        start = text.strip().split("\n")[0][:60]
        raise ReportError(
            f"The PDF cannot show the letters or symbols in \u201c{start}\u201d. "
            "Write it in English letters, or use the Excel report."
        )
    return text


def _text(value: str, style: ParagraphStyle) -> Text:
    """Whatever a person typed, as text: the library would read < and & as markup."""
    return Text(escape(_drawable(value)).replace("\n", "<br/>"), style)


def _number(value: str, style: ParagraphStyle, room: float) -> Text:
    """A number on one line: a very large one is drawn smaller, never broken in two."""
    needed = pdfmetrics.stringWidth(value, style.fontName, style.fontSize)
    if needed > room:
        size = style.fontSize * room / needed * 0.99
        style = ParagraphStyle(f"{style.name}-fitted", parent=style, fontSize=size)
    return _text(value, style)


def _table(table: Table) -> list[Flowable]:
    if not table.rows:
        return []
    share = WIDTH / sum(c.width for c in table.columns)
    room = [c.width * share - 2 * PADDING for c in table.columns]
    numeric = [c.kind in ("money", "percent", "quantity") for c in table.columns]
    head = [
        _text(c.title, HEAD_NUMBER if n else HEAD)
        for c, n in zip(table.columns, numeric, strict=True)
    ]
    body = [
        [
            _number(shown(v, c.kind), NUMBER, wide) if n else _text(shown(v, c.kind), CELL)
            for v, c, n, wide in zip(row, table.columns, numeric, room, strict=True)
        ]
        for row in table.rows
    ]
    style: list[Any] = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BACKGROUND", (0, 0), (-1, 0), SHADE),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), PADDING),
        ("RIGHTPADDING", (0, 0), (-1, -1), PADDING),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
    ]
    if table.total is not None:
        body.append(
            [
                _number(shown(v, c.kind), NUMBER_BOLD, wide)
                if n and v is not None
                else _text("" if v is None else shown(v, c.kind), CELL_BOLD)
                for v, c, n, wide in zip(table.total, table.columns, numeric, room, strict=True)
            ]
        )
        style.append(("LINEABOVE", (0, -1), (-1, -1), 0.8, NAVY))
    grid = Grid(
        [head, *body],
        colWidths=[c.width * share for c in table.columns],
        repeatRows=1,
        splitInRow=1,  # a cell taller than a page goes on to the next one
        style=TableStyle(style),
    )
    return [grid]


def _entries(table: Table) -> list[Flowable]:
    """Each row as a heading and its filled-in fields, so long text reads as text."""
    out: list[Flowable] = []
    first, *others = table.columns
    for row in table.rows:
        out += [CondPageBreak(20 * mm), _text(shown(row[0], first.kind), H2)]
        for column, value in zip(others, row[1:], strict=True):
            if value is None or value == "":
                continue
            line = f'<font name="{BOLD}">{escape(column.title)}:</font> '
            text = escape(_drawable(shown(value, column.kind))).replace("\n", "<br/>")
            out.append(Text(line + text, BODY))
        out.append(Spacer(1, 9))
    return out


def _figures(figures: Figures) -> Flowable:
    room = WIDTH / len(figures.items) - 16
    cells = [
        [_text(f.label, SMALL), _number(shown(f.value, f.kind), BIG, room)] for f in figures.items
    ]
    style = [
        ("BACKGROUND", (0, 0), (-1, -1), SHADE),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("LEFTPADDING", (0, 0), (-1, -1), 8),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
    ]
    return Grid([cells], colWidths=[WIDTH / len(cells)] * len(cells), style=TableStyle(style))


def _section(section: Section) -> list[Flowable]:
    out: list[Flowable] = [_text(section.title, H1)]
    for block in section.blocks:
        if isinstance(block, Paragraph):
            out += [_text(block.text, BODY), Spacer(1, 6)]
        elif isinstance(block, Figures):
            out += [_figures(block), Spacer(1, 12)]
        else:
            if block.title:
                out += [CondPageBreak(35 * mm), _text(block.title, H2)]
            if block.note:
                out += [_text(block.note, SMALL), Spacer(1, 4)]
            out += _entries(block) if block.blocks else _table(block)
            out.append(Spacer(1, 12))
    return out


def _cover(report: Report) -> list[Flowable]:
    lead = _style("lead", 12, textColor=MUTED)
    out: list[Flowable] = [
        Spacer(1, 62 * mm),
        _text("Portfolio report", lead),
        Spacer(1, 4),
        _text(report.client_name, _style("client", 26, fontName=BOLD, textColor=NAVY)),
        Spacer(1, 10),
        _text(f"As of {day(report.as_of)}", lead),
        _text(f"Client ID {report.client_code}", lead),
    ]
    if report.is_draft:
        out += [Spacer(1, 14), _text(DRAFT_NOTE, _style("draft", 11, textColor=ALERT))]
    return out


class _Document(BaseDocTemplate):
    def __init__(self, target: BytesIO, report: Report) -> None:
        super().__init__(
            target,
            pagesize=A4,
            leftMargin=MARGIN,
            rightMargin=MARGIN,
            topMargin=22 * mm,
            bottomMargin=20 * mm,
            title=clean(report.title),
            author=AUTHOR,
            creator=CREATOR,
            producer=CREATOR,
            subject="",
            lang="en-IN",
        )
        self.report = report
        frame = Frame(
            MARGIN, 20 * mm, WIDTH, A4[1] - 42 * mm, 0, 0, 0, 0, id="page", showBoundary=0
        )
        self.addPageTemplates(
            [
                PageTemplate("cover", [frame], onPage=self._cover_page),
                PageTemplate("page", [frame], onPage=self._page),
            ]
        )

    def _footer(self, canvas: Any) -> None:
        canvas.setFont(REGULAR, 7.5)
        canvas.setFillColor(MUTED)
        lines = _fit(_drawable(self.report.footer), WIDTH - 20 * mm)
        for i, line in enumerate(lines):
            canvas.drawString(MARGIN, 12 * mm - i * 9, line)
        canvas.drawRightString(A4[0] - MARGIN, 12 * mm, f"Page {canvas.getPageNumber()}")
        if self.report.is_draft:
            canvas.setFillColor(ALERT)
            canvas.drawString(MARGIN, 16 * mm, DRAFT_NOTE)

    def _cover_page(self, canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setFillColor(NAVY)
        canvas.rect(0, A4[1] - 42 * mm, A4[0], 42 * mm, stroke=0, fill=1)
        canvas.setFillColor(HexColor("#FFFFFF"))
        canvas.setFont(BOLD, 24)
        canvas.drawString(MARGIN, A4[1] - 26 * mm, AUTHOR)
        self._footer(canvas)
        canvas.restoreState()

    def _page(self, canvas: Any, _doc: Any) -> None:
        canvas.saveState()
        canvas.setFont(BOLD, 9)
        canvas.setFillColor(NAVY)
        canvas.drawString(MARGIN, A4[1] - 13 * mm, AUTHOR)
        canvas.setFont(REGULAR, 7.5)
        canvas.setFillColor(MUTED)
        name = _fit(_drawable(self.report.client_name), WIDTH - 30 * mm)[0]
        canvas.drawRightString(A4[0] - MARGIN, A4[1] - 13 * mm, name)
        canvas.setStrokeColor(LINE)
        canvas.line(MARGIN, A4[1] - 16 * mm, A4[0] - MARGIN, A4[1] - 16 * mm)
        self._footer(canvas)
        canvas.restoreState()


def _fit(text: str, width: float) -> list[str]:
    """`text` in at most two lines of the footer's size; what is left over is cut."""
    lines, line = [], ""
    for word in text.split():
        longer = f"{line} {word}".strip()
        if line and pdfmetrics.stringWidth(longer, REGULAR, 7.5) > width:
            lines.append(line)
            line = word
        else:
            line = longer
    lines.append(line)
    return lines[:2]


def render_pdf(report: Report) -> bytes:
    with _LOCK:
        _fonts()
        story: list[Flowable] = [NextPageTemplate("page")]
        for section in report.sections:
            if section.key == "cover":
                story += _cover(report)
            else:
                story += [PageBreak(), *_section(section)]
        _drawable(report.footer)  # drawn on every page, where the library would reword an error
        out = BytesIO()
        _Document(out, report).build(story)
    data = out.getvalue()
    for signature in SIGNATURES:
        data = data.replace(signature, b" " * len(signature))
    return data
