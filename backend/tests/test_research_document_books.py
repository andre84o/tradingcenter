"""Whole PDF/EPUB books as one `document` source (doc-split-v1).

Contract: docs/research-document-books.md. Fixtures are built in-test:
a multi-page PDF with an outline and embedded images, and a multi-chapter
EPUB with headings and images.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.config import Settings
from app.services.research_ingestion import (
    DOCUMENT_SPLIT_VERSION,
    ResearchIngestionError,
    encode_png,
    image_dimensions,
    parse_document,
    resolve_storage_key,
)

pypdf = pytest.importorskip("pypdf")


# --------------------------------------------------------------- builders


def _png(width: int, height: int, rgb: tuple[int, int, int]) -> bytes:
    return encode_png(
        width=width,
        height=height,
        bit_depth=8,
        color_type=2,
        raw=bytes(rgb) * (width * height),
    )


def _jpeg_header(width: int, height: int) -> bytes:
    # SOI, APP0 (JFIF), SOF0 with dimensions; enough for header parsing.
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def _pdf_book(
    pages: list[list[str]],
    *,
    images: dict[int, list[tuple[int, int, tuple[int, int, int]]]] | None = None,
    outline: list[tuple[str, int, list[tuple[str, int]]]] | None = None,
    password: str | None = None,
    shared_image_pages: tuple[int, ...] = (),
) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
        NumberObject,
        StreamObject,
    )

    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )

    def image_object(width: int, height: int, rgb: tuple[int, int, int]):
        stream = StreamObject()
        stream._data = zlib.compress(bytes(rgb) * (width * height))
        stream.update(
            {
                NameObject("/Type"): NameObject("/XObject"),
                NameObject("/Subtype"): NameObject("/Image"),
                NameObject("/Width"): NumberObject(width),
                NameObject("/Height"): NumberObject(height),
                NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
                NameObject("/BitsPerComponent"): NumberObject(8),
                NameObject("/Filter"): NameObject("/FlateDecode"),
            }
        )
        return writer._add_object(stream)

    shared = image_object(320, 240, (9, 9, 9)) if shared_image_pages else None
    for index, lines in enumerate(pages):
        page = writer.add_blank_page(width=612, height=792)
        resources: dict = {
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})
        }
        ops = "BT /F1 10 Tf 40 760 Td " + " ".join(
            f"({line}) Tj 0 -12 Td" for line in lines
        ) + " ET"
        xobjects = {}
        for number, (width, height, rgb) in enumerate(
            (images or {}).get(index, [])
        ):
            xobjects[NameObject(f"/Im{number}")] = image_object(width, height, rgb)
            ops += f" q {width} 0 0 {height} 40 100 cm /Im{number} Do Q"
        if shared is not None and index in shared_image_pages:
            xobjects[NameObject("/Shared")] = shared
            ops += " q 100 0 0 100 300 100 cm /Shared Do Q"
        if xobjects:
            resources[NameObject("/XObject")] = DictionaryObject(xobjects)
        page[NameObject("/Resources")] = DictionaryObject(resources)
        stream = DecodedStreamObject()
        stream.set_data(ops.encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    for title, page_index, children in outline or []:
        parent = writer.add_outline_item(title, page_index)
        for child_title, child_page in children:
            writer.add_outline_item(child_title, child_page, parent=parent)
    writer.add_metadata({"/Title": "Breakout Handbook", "/Author": "A. Trader"})
    if password is not None:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def _paragraph(seed: str, words: int = 40) -> str:
    return " ".join(f"{seed}{n}" for n in range(words)) + "."


_PDF_PAGES = [
    ["Breakout Handbook", "Front matter about the author."],
    ["Chapter 1 Trends", "Buy when price closes above the 20 day high."],
    ["Trend filters continue here.", "Volume confirms the move."],
    ["Chapter 2 Exits", "Exit when RSI 14 is above 70."],
    ["1.1 Trailing stops", "Trail the stop 2 ATR below the close."],
]
_PDF_OUTLINE = [
    ("Chapter 1 Trends", 1, []),
    ("Chapter 2 Exits", 3, [("1.1 Trailing stops", 4)]),
]


_CONTAINER = (
    '<?xml version="1.0"?>'
    '<container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)


def _opf(spine: list[str]) -> str:
    items = "".join(
        f'<item id="i{n}" href="{href}" media-type="application/xhtml+xml"/>'
        for n, href in enumerate(spine)
    )
    refs = "".join(f'<itemref idref="i{n}"/>' for n in range(len(spine)))
    return (
        '<?xml version="1.0"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" version="3.0">'
        "<metadata><dc:title>Volume Trading</dc:title>"
        "<dc:creator>B. Author</dc:creator></metadata>"
        f"<manifest>{items}</manifest><spine>{refs}</spine></package>"
    )


def _xhtml(body: str, title: str = "Head title") -> str:
    return (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
        f"<title>{title}</title><style>p{{color:red}}</style></head>"
        f"<body>{body}<script>var x = 1;</script></body></html>"
    )


def _epub(
    chapters: dict[str, str],
    *,
    extra: dict[str, bytes | str] | None = None,
    spine: list[str] | None = None,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        archive.writestr("META-INF/container.xml", _CONTAINER)
        archive.writestr(
            "OEBPS/content.opf", _opf(spine or list(chapters))
        )
        for name, content in chapters.items():
            archive.writestr(f"OEBPS/{name}", content)
        for name, content in (extra or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


_CHART = _png(400, 300, (200, 10, 10))
_DIAGRAM = _png(300, 300, (10, 10, 200))
_ICON = _png(16, 16, (0, 0, 0))

_EPUB_CHAPTERS = {
    "cover.xhtml": _xhtml('<div><img src="images/cover.png"/></div>'),
    "ch01.xhtml": _xhtml(
        "<h1>Chapter 1 Volume</h1><p>Volume precedes price.</p>"
        '<p><img src="images/chart.png" alt="chart"/></p>'
        "<h2>Accumulation</h2><p>Look for rising volume on up days.</p>"
        '<p><img src="images/icon.png"/></p>'
    ),
    "text/ch02.xhtml": _xhtml(
        "<h1>Chapter 2 Breakouts</h1><p>A breakout needs 2x average volume.</p>"
        '<p><img src="../images/diagram.png"/></p>'
        '<p><img src="../images/chart.png"/></p>'
    ),
}
_EPUB_IMAGES = {
    "OEBPS/images/cover.png": _png(600, 800, (1, 2, 3)),
    "OEBPS/images/chart.png": _CHART,
    "OEBPS/images/icon.png": _ICON,
    "OEBPS/images/diagram.png": _DIAGRAM,
}


def _parse(kind: str, data: bytes, **overrides: Any):
    options = {
        "section_max_chars": 24000,
        "max_images": 200,
        "image_min_pixels": 40000,
        "max_uncompressed_bytes": 20_000_000,
    }
    options.update(overrides)
    return parse_document(kind, data, **options)


def _assert_covers(parsed) -> None:
    assert "".join(section.text for section in parsed.sections) == parsed.text
    position = 0
    for index, section in enumerate(parsed.sections):
        assert section.segment_index == index
        assert section.char_start == position
        assert section.char_end - section.char_start == len(section.text)
        assert section.text
        assert section.text_sha256 == hashlib.sha256(
            section.text.encode("utf-8")
        ).hexdigest()
        position = section.char_end
    assert position == len(parsed.text)


# ------------------------------------------------------------------- PDF


def test_pdf_outline_chapters_pages_and_full_coverage() -> None:
    data = _pdf_book(_PDF_PAGES, outline=_PDF_OUTLINE)
    parsed = _parse("pdf", data)

    _assert_covers(parsed)
    assert parsed.format == "pdf"
    assert parsed.title == "Breakout Handbook"
    assert parsed.author == "A. Trader"
    assert parsed.page_count == 5
    assert parsed.chapter_count == 2
    # Front matter, chapter 1, chapter 2: chapters fit the cap, one section each.
    assert len(parsed.sections) == 3
    front, first, second = parsed.sections
    assert front.text.startswith("Breakout Handbook")
    assert front.heading_path == ()
    assert front.locator == {"pdf": {"page_start": 1, "page_end": 1}}
    assert first.text.startswith("Chapter 1 Trends")
    assert first.heading_path == ("Chapter 1 Trends",)
    assert first.locator == {"pdf": {"page_start": 2, "page_end": 3}}
    assert "Volume confirms the move." in first.text
    assert second.heading_path == ("Chapter 2 Exits",)
    assert second.locator == {"pdf": {"page_start": 4, "page_end": 5}}
    assert "Trail the stop 2 ATR" in second.text

    metadata = second.segment_metadata("pdf")
    assert metadata["source_kind"] == "document"
    assert metadata["split_version"] == DOCUMENT_SPLIT_VERSION
    assert metadata["locator"]["part"] == 1 and metadata["locator"]["parts"] == 1
    assert metadata["locator"]["heading_path"] == ["Chapter 2 Exits"]


def test_pdf_long_chapter_splits_at_sub_headings_and_pages_with_parts() -> None:
    pages = [
        ["Chapter 1 Trends"] + [_paragraph("a", 20) for _ in range(20)],
        [_paragraph("b", 20) for _ in range(20)],
        ["1.1 Trailing stops"] + [_paragraph("c", 20) for _ in range(20)],
        [_paragraph("d", 20) for _ in range(20)],
    ]
    data = _pdf_book(
        pages,
        outline=[("Chapter 1 Trends", 0, [("1.1 Trailing stops", 2)])],
    )
    parsed = _parse("pdf", data, section_max_chars=2000)

    _assert_covers(parsed)
    assert all(len(section.text) <= 2000 for section in parsed.sections)
    assert len(parsed.sections) >= 4
    assert {section.parts for section in parsed.sections} == {len(parsed.sections)}
    assert [section.part for section in parsed.sections] == list(
        range(1, len(parsed.sections) + 1)
    )
    sub = [s for s in parsed.sections if s.text.startswith("1.1 Trailing stops")]
    assert len(sub) == 1, "a section boundary falls on the sub-heading"
    assert sub[0].heading_path == ("Chapter 1 Trends", "1.1 Trailing stops")
    assert sub[0].locator["pdf"]["page_start"] == 3
    before = parsed.sections[sub[0].segment_index - 1]
    assert before.heading_path == ("Chapter 1 Trends",)


def test_pdf_without_outline_uses_page_runs_and_detected_headings() -> None:
    pages = [
        ["Chapter 1 Trends"] + [_paragraph("a", 20) for _ in range(20)],
        [_paragraph("b", 20) for _ in range(20)],
        ["Chapter 2 Exits"] + [_paragraph("c", 20) for _ in range(20)],
    ]
    parsed = _parse("pdf", _pdf_book(pages), section_max_chars=2500)

    _assert_covers(parsed)
    assert parsed.chapter_count is None
    starts = [s for s in parsed.sections if s.text.startswith("Chapter 2 Exits")]
    assert len(starts) == 1
    assert starts[0].heading_path == ("Chapter 2 Exits",)
    assert starts[0].locator["pdf"]["page_start"] == 3


def test_pdf_figures_are_extracted_skipped_and_attached_to_sections() -> None:
    data = _pdf_book(
        _PDF_PAGES,
        outline=_PDF_OUTLINE,
        images={
            2: [(300, 200, (10, 200, 30)), (20, 20, (1, 1, 1))],
            4: [(300, 200, (10, 200, 30)), (250, 250, (5, 5, 250))],
        },
        shared_image_pages=(3, 4),
    )
    parsed = _parse("pdf", data, max_images=3)

    _assert_covers(parsed)
    assert [figure.locator for figure in parsed.figures] == [
        {"pdf": {"page": 3}},
        {"pdf": {"page": 4}},
        {"pdf": {"page": 5}},
    ]
    first, shared, last = parsed.figures
    assert (first.width, first.height, first.extension) == (300, 200, "png")
    assert image_dimensions(first.data) == ("png", 300, 200)
    assert first.sha256 == hashlib.sha256(first.data).hexdigest()
    assert first.segment_index == 1  # chapter 1 covers pages 2-3
    assert shared.segment_index == 2 and last.segment_index == 2
    assert parsed.image_skipped["too_small"] == 1
    # page 5: identical pixels to page 3 (sha duplicate) and the shared
    # XObject reused from page 4 (object duplicate)
    assert parsed.image_skipped["duplicate"] == 2
    assert parsed.image_skipped["cap"] == 0
    metadata = parsed.document_metadata()
    assert metadata["image_count"] == 3
    assert metadata["section_count"] == 3


def test_pdf_image_cap_is_counted() -> None:
    data = _pdf_book(
        _PDF_PAGES,
        images={1: [(300, 200, (n, 0, 0)) for n in range(1, 5)]},
    )
    parsed = _parse("pdf", data, max_images=2)
    assert len(parsed.figures) == 2
    assert parsed.image_skipped["cap"] == 2


def test_pdf_rejections() -> None:
    with pytest.raises(ResearchIngestionError, match="encrypted"):
        _parse("pdf", _pdf_book(_PDF_PAGES, password="pw"))
    with pytest.raises(ResearchIngestionError, match="could not be read"):
        _parse("pdf", b"%PDF-1.7 truncated garbage")
    with pytest.raises(ResearchIngestionError, match="empty"):
        _parse("pdf", b"")
    with pytest.raises(ResearchIngestionError, match="scanned"):
        _parse("pdf", _pdf_book([[]]))


def test_pdf_book_has_no_character_cap() -> None:
    pages = [[_paragraph(f"p{page}x", 30) for _ in range(30)] for page in range(12)]
    parsed = _parse("pdf", _pdf_book(pages), section_max_chars=5000)
    _assert_covers(parsed)
    assert len(parsed.text) > 60_000
    assert all(len(section.text) <= 5000 for section in parsed.sections)


# ------------------------------------------------------------------ EPUB


def test_epub_chapters_headings_and_full_coverage() -> None:
    parsed = _parse("epub", _epub(_EPUB_CHAPTERS, extra=_EPUB_IMAGES))

    _assert_covers(parsed)
    assert parsed.format == "epub"
    assert parsed.title == "Volume Trading"
    assert parsed.author == "B. Author"
    assert parsed.chapter_count == 2  # the cover has no text
    assert parsed.page_count is None
    assert len(parsed.sections) == 2
    first, second = parsed.sections
    assert first.locator == {
        "epub": {
            "chapter_index": 1,
            "chapter_title": "Chapter 1 Volume",
            "href": "OEBPS/ch01.xhtml",
        }
    }
    assert first.heading_path == ("Chapter 1 Volume",)
    assert "Look for rising volume" in first.text
    assert "var x" not in parsed.text and "color:red" not in parsed.text
    assert second.locator["epub"]["href"] == "OEBPS/text/ch02.xhtml"
    assert second.locator["epub"]["chapter_index"] == 2
    assert second.text.startswith("Chapter 2 Breakouts")


def test_epub_long_chapter_splits_at_h2_and_paragraphs() -> None:
    body = (
        "<h1>Chapter 1 Volume</h1>"
        + "".join(f"<p>{_paragraph('a', 20)}</p>" for _ in range(20))
        + "<h2>Accumulation</h2>"
        + "".join(f"<p>{_paragraph('b', 20)}</p>" for _ in range(20))
        + "<h3>Distribution days</h3>"
        + "".join(f"<p>{_paragraph('c', 20)}</p>" for _ in range(30))
    )
    parsed = _parse(
        "epub", _epub({"ch01.xhtml": _xhtml(body)}), section_max_chars=2000
    )

    _assert_covers(parsed)
    assert all(len(section.text) <= 2000 for section in parsed.sections)
    accumulation = [s for s in parsed.sections if s.text.startswith("Accumulation")]
    assert len(accumulation) == 1
    assert accumulation[0].heading_path == ("Chapter 1 Volume", "Accumulation")
    distribution = [s for s in parsed.sections if s.text.startswith("Distribution days")]
    assert len(distribution) == 1
    assert distribution[0].heading_path == (
        "Chapter 1 Volume",
        "Accumulation",
        "Distribution days",
    )
    tail = parsed.sections[-1]
    assert tail.heading_path == distribution[0].heading_path
    assert tail.part == tail.parts == len(parsed.sections)
    # paragraph boundaries: no section starts mid-word
    for section in parsed.sections[1:]:
        assert parsed.text[section.char_start - 1] in "\n "


def test_single_paragraph_over_cap_is_cut_at_sentences() -> None:
    sentences = " ".join(f"Sentence number {n} explains the setup." for n in range(200))
    parsed = _parse(
        "epub",
        _epub({"ch01.xhtml": _xhtml(f"<p>{sentences}</p>")}),
        section_max_chars=1000,
    )
    _assert_covers(parsed)
    assert len(parsed.sections) > 1
    for section in parsed.sections[:-1]:
        assert section.text.rstrip().endswith(".")


def test_epub_figures_resolved_deduplicated_and_attached() -> None:
    parsed = _parse("epub", _epub(_EPUB_CHAPTERS, extra=_EPUB_IMAGES))

    hrefs = [figure.locator["epub"]["image_href"] for figure in parsed.figures]
    assert hrefs == [
        "OEBPS/images/cover.png",
        "OEBPS/images/chart.png",
        "OEBPS/images/diagram.png",
    ]
    cover, chart, diagram = parsed.figures
    # The text-less cover attaches to the first section after it.
    assert cover.segment_index == 0
    assert cover.locator["epub"]["href"] == "OEBPS/cover.xhtml"
    assert chart.segment_index == 0
    assert chart.locator["epub"]["chapter_index"] == 1
    assert diagram.segment_index == 1
    assert diagram.locator["epub"]["chapter_title"] == "Chapter 2 Breakouts"
    assert (chart.width, chart.height, chart.mime_type) == (400, 300, "image/png")
    assert parsed.image_skipped["too_small"] == 1  # icon
    assert parsed.image_skipped["duplicate"] == 1  # chart reused in ch02
    assert chart.frame_metadata()["image_sha256"] == hashlib.sha256(_CHART).hexdigest()


def test_epub_figure_attaches_to_its_split_section() -> None:
    body = (
        "<h1>Chapter 1</h1>"
        + "".join(f"<p>{_paragraph('a', 20)}</p>" for _ in range(25))
        + "<h2>Setups</h2><p>The setup chart:</p>"
        + '<p><img src="chart.png"/></p>'
        + "".join(f"<p>{_paragraph('b', 20)}</p>" for _ in range(10))
    )
    parsed = _parse(
        "epub",
        _epub({"ch01.xhtml": _xhtml(body)}, extra={"OEBPS/chart.png": _CHART}),
        section_max_chars=2000,
    )
    (figure,) = parsed.figures
    section = parsed.sections[figure.segment_index]
    assert "The setup chart:" in section.text
    assert section.heading_path[-1] == "Setups"


def test_epub_jpeg_dimensions_and_missing_images() -> None:
    jpeg = _jpeg_header(640, 480)
    assert image_dimensions(jpeg) == ("jpg", 640, 480)
    parsed = _parse(
        "epub",
        _epub(
            {
                "ch01.xhtml": _xhtml(
                    '<p>Text.</p><img src="a.jpg"/><img src="missing.png"/>'
                    '<img src="http://example.com/x.png"/><img src="b.svg"/>'
                )
            },
            extra={"OEBPS/a.jpg": jpeg, "OEBPS/b.svg": "<svg/>"},
        ),
    )
    assert [f.extension for f in parsed.figures] == ["jpg"]
    assert parsed.figures[0].mime_type == "image/jpeg"
    assert parsed.image_skipped["missing"] == 2
    assert parsed.image_skipped["unsupported_format"] == 1  # SVG


def _gif_header(width: int, height: int) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00;"


def test_figures_respect_vision_limits() -> None:
    """Only what Research Vision accepts is stored; the rest is counted."""
    assert image_dimensions(_gif_header(300, 300)) == ("gif", 300, 300)
    huge_png = _png(1, 1, (0, 0, 0))
    huge_png = huge_png[:16] + struct.pack(">II", 9000, 600) + huge_png[24:]
    broken_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8
    parsed = _parse(
        "epub",
        _epub(
            {
                "ch01.xhtml": _xhtml(
                    '<p>Text.</p><img src="a.gif"/><img src="huge.png"/>'
                    '<img src="broken.png"/><img src="x.bmp"/>'
                )
            },
            extra={
                "OEBPS/a.gif": _gif_header(300, 300),
                "OEBPS/huge.png": huge_png,
                "OEBPS/broken.png": broken_png,
                "OEBPS/x.bmp": b"BM" + b"\x00" * 60,
            },
        ),
    )
    assert [(f.extension, f.mime_type) for f in parsed.figures] == [
        ("gif", "image/gif")
    ]
    assert parsed.image_skipped["too_large"] == 1
    assert parsed.image_skipped["unknown_size"] == 1
    assert parsed.image_skipped["unsupported_format"] == 1

    pdf = _parse(
        "pdf",
        _pdf_book(_PDF_PAGES, images={1: [(8200, 10, (1, 2, 3))]}),
    )
    assert pdf.figures == ()
    assert pdf.image_skipped["too_large"] == 1


def test_epub_rejections_drm_damage_and_zip_bombs() -> None:
    def encryption(uri: str) -> str:
        return (
            '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
            "<enc:EncryptedData><enc:CipherData>"
            f'<enc:CipherReference URI="{uri}"/>'
            "</enc:CipherData></enc:EncryptedData></encryption>"
        )

    with pytest.raises(ResearchIngestionError, match="DRM"):
        _parse(
            "epub",
            _epub(
                _EPUB_CHAPTERS,
                extra={"META-INF/encryption.xml": encryption("OEBPS/ch01.xhtml")},
            ),
        )
    with pytest.raises(ResearchIngestionError, match="DRM"):
        _parse("epub", _epub(_EPUB_CHAPTERS, extra={"META-INF/rights.xml": "<r/>"}))
    fonts = _parse(
        "epub",
        _epub(
            _EPUB_CHAPTERS,
            extra={"META-INF/encryption.xml": encryption("OEBPS/fonts/a.otf")},
        ),
    )
    assert fonts.chapter_count == 2

    with pytest.raises(ResearchIngestionError, match="could not be read"):
        _parse("epub", b"PK-not-a-zip")
    bomb = {"ch01.xhtml": _xhtml("<p>" + "A" * 300_000 + "</p>")}
    with pytest.raises(ResearchIngestionError, match="size limit"):
        _parse("epub", _epub(bomb), max_uncompressed_bytes=100_000)
    many = {f"OEBPS/x{i}.css": "" for i in range(2001)}
    with pytest.raises(ResearchIngestionError, match="too many entries"):
        _parse("epub", _epub(_EPUB_CHAPTERS, extra=many))
    with pytest.raises(ResearchIngestionError, match="no extractable text"):
        _parse("epub", _epub({"ch01.xhtml": _xhtml("")}))


def test_epub_images_over_budget_are_counted_never_text() -> None:
    big = _png(1000, 1000, (3, 3, 3))  # compresses well; reading costs its size
    chapters = {
        "ch01.xhtml": _xhtml('<p>Text survives.</p><img src="big.png"/>')
    }
    data = _epub(chapters, extra={"OEBPS/big.png": big})
    budget = 2000 + len(_opf(["ch01.xhtml"])) + len(_CONTAINER) + len(chapters["ch01.xhtml"])
    parsed = _parse("epub", data, max_uncompressed_bytes=budget)
    assert "Text survives." in parsed.text
    assert parsed.figures == ()
    assert parsed.image_skipped["budget"] == 1


# ----------------------------------------------------------- endpoint


class _FakeDocumentRepository:
    def __init__(self, existing: dict[str, Any] | None = None) -> None:
        self.existing = existing
        self.created: dict[str, Any] | None = None
        self.completed: dict[str, Any] | None = None
        self.text_completed: dict[str, Any] | None = None
        self.failed: str | None = None
        self.fail_complete = False

    async def find_duplicate_source(self, *, owner_user_id, content_sha256):
        if self.existing and self.existing["source"]["content_sha256"] == content_sha256:
            return self.existing
        return None

    async def create_document_source(self, **kwargs: Any) -> dict[str, Any]:
        self.created = kwargs
        return {"source": {"id": kwargs["source_id"]}, "job": {}}

    async def complete_document_source(self, **kwargs: Any) -> dict[str, Any]:
        if self.fail_complete:
            from app.services.research_repository import ResearchRepositoryError

            raise ResearchRepositoryError("boom")
        self.completed = kwargs
        return {
            "source": {"id": str(kwargs["source_id"])},
            "job": {"stage": "x"},
        }

    async def create_upload_source(self, **kwargs: Any) -> dict[str, Any]:
        self.created = kwargs
        return {"source": {"id": kwargs["source_id"]}, "job": {}}

    async def complete_text_source(self, **kwargs: Any) -> dict[str, Any]:
        self.text_completed = kwargs
        return {"source": {"id": str(kwargs["source_id"])}, "job": {}}

    async def mark_upload_failed(self, *, source_id: UUID, error: str) -> None:
        self.failed = error


def _call_upload(
    monkeypatch,
    tmp_path: Path,
    repository: _FakeDocumentRepository,
    *,
    filename: str | None,
    content_type: str | None,
    data: bytes | None,
    notes: str | None,
    **settings_overrides: Any,
):
    from app import main as main_module

    settings = Settings(
        _env_file=None,
        research_data_dir=str(tmp_path),
        research_max_source_text_chars=1000,
        **settings_overrides,
    )
    monkeypatch.setattr(
        main_module,
        "_require_research_repository",
        lambda: (settings, repository),
    )
    upload = None
    if data is not None:
        upload = UploadFile(
            file=io.BytesIO(data),
            filename=filename,
            headers=Headers({"content-type": content_type or ""}),
        )
    return asyncio.run(
        main_module.research_source_upload(
            file=upload,
            notes=notes,
            user={"id": "00000000-0000-0000-0000-000000000001"},
        )
    )


def test_endpoint_stores_pdf_as_one_document_source(monkeypatch, tmp_path) -> None:
    data = _pdf_book(
        _PDF_PAGES, outline=_PDF_OUTLINE, images={2: [(300, 200, (10, 200, 30))]}
    )
    repository = _FakeDocumentRepository()
    result = _call_upload(
        monkeypatch,
        tmp_path,
        repository,
        filename="book.pdf",
        content_type="application/pdf",
        data=data,
        notes="  Only the breakout chapters matter  ",
    )

    assert result["source"]["id"]
    created = repository.created
    assert created["original_filename"] == "book.pdf"
    assert created["mime_type"] == "application/pdf"
    assert created["content_sha256"] == hashlib.sha256(data).hexdigest()
    assert created["manual_text"] == "Only the breakout chapters matter"
    completed = repository.completed
    source_id = completed["source_id"]
    assert completed["storage_key"] == f"uploads/{source_id}/source.pdf"
    assert resolve_storage_key(str(tmp_path), completed["storage_key"]).read_bytes() == data
    assert completed["size_bytes"] == len(data)
    assert completed["mime_type"] == "application/pdf"
    document = completed["document_metadata"]
    assert document["format"] == "pdf"
    assert document["section_count"] == len(completed["sections"]) == 3
    assert document["image_count"] == 1
    # The notes are never part of the book text.
    book_text = "".join(section["transcript"] for section in completed["sections"])
    assert "breakout chapters matter" not in book_text
    section = completed["sections"][1]
    assert section["segment_index"] == 1
    assert section["metadata"]["locator"]["pdf"] == {"page_start": 2, "page_end": 3}
    (figure,) = completed["figures"]
    assert figure["storage_key"] == f"frames/{source_id}/doc-0.png"
    assert figure["metadata"]["segment_index"] == 1
    stored = resolve_storage_key(str(tmp_path), figure["storage_key"]).read_bytes()
    assert hashlib.sha256(stored).hexdigest() == figure["metadata"]["image_sha256"]


def test_endpoint_epub_without_character_cap(monkeypatch, tmp_path) -> None:
    body = "".join(f"<p>{_paragraph('w', 30)}</p>" for _ in range(400))
    data = _epub({"ch01.xhtml": _xhtml(f"<h1>Long</h1>{body}")})
    repository = _FakeDocumentRepository()
    _call_upload(
        monkeypatch,
        tmp_path,
        repository,
        filename="long.epub",
        content_type="application/epub+zip",
        data=data,
        notes=None,
    )
    completed = repository.completed
    assert completed["document_metadata"]["text_chars"] > 3 * 12_000
    assert len(completed["sections"]) > 1
    assert repository.created["manual_text"] == ""


def test_endpoint_duplicate_returns_existing_source(monkeypatch, tmp_path) -> None:
    data = _pdf_book(_PDF_PAGES)
    existing_id = "11111111-1111-1111-1111-111111111111"
    repository = _FakeDocumentRepository(
        existing={
            "source": {
                "id": existing_id,
                "content_sha256": hashlib.sha256(data).hexdigest(),
                "status": "completed",
            },
            "job": {"id": "j"},
        }
    )
    result = _call_upload(
        monkeypatch,
        tmp_path,
        repository,
        filename="again.pdf",
        content_type="application/pdf",
        data=data,
        notes=None,
    )
    assert result["duplicate_of"] == existing_id
    assert result["source"]["id"] == existing_id
    assert repository.created is None and repository.completed is None
    assert not any((tmp_path / "uploads").glob("*")) if (tmp_path / "uploads").exists() else True


def test_endpoint_repository_failure_removes_written_files(monkeypatch, tmp_path) -> None:
    data = _pdf_book(_PDF_PAGES, images={2: [(300, 200, (10, 200, 30))]})
    repository = _FakeDocumentRepository()
    repository.fail_complete = True
    with pytest.raises(HTTPException) as caught:
        _call_upload(
            monkeypatch,
            tmp_path,
            repository,
            filename="book.pdf",
            content_type="application/pdf",
            data=data,
            notes=None,
        )
    assert caught.value.status_code == 503
    source_id = repository.created["source_id"]
    assert not (tmp_path / "uploads" / str(source_id)).exists()
    assert not (tmp_path / "frames" / str(source_id)).exists()
    assert repository.failed is not None


def test_endpoint_rejects_bad_documents_without_rows(monkeypatch, tmp_path) -> None:
    for name, kind, payload, message in (
        ("scan.pdf", "application/pdf", _pdf_book([[]]), "scanned"),
        ("locked.pdf", "application/pdf", _pdf_book(_PDF_PAGES, password="pw"), "encrypted"),
        (
            "drm.epub",
            "application/epub+zip",
            _epub(_EPUB_CHAPTERS, extra={"META-INF/rights.xml": "<r/>"}),
            "DRM",
        ),
    ):
        repository = _FakeDocumentRepository()
        with pytest.raises(HTTPException) as caught:
            _call_upload(
                monkeypatch,
                tmp_path,
                repository,
                filename=name,
                content_type=kind,
                data=payload,
                notes=None,
            )
        assert caught.value.status_code == 400
        assert message in str(caught.value.detail)
        assert repository.created is None


def test_endpoint_rejects_document_over_upload_limit(monkeypatch, tmp_path) -> None:
    repository = _FakeDocumentRepository()
    with pytest.raises(HTTPException) as caught:
        _call_upload(
            monkeypatch,
            tmp_path,
            repository,
            filename="big.pdf",
            content_type="application/pdf",
            data=_pdf_book(_PDF_PAGES),
            notes=None,
            research_max_document_upload_bytes=100,
        )
    assert caught.value.status_code == 400
    assert repository.created is None


def test_endpoint_plain_text_keeps_text_path(monkeypatch, tmp_path) -> None:
    repository = _FakeDocumentRepository()
    _call_upload(
        monkeypatch,
        tmp_path,
        repository,
        filename=None,
        content_type=None,
        data=None,
        notes="Buy the reclaim of VWAP",
    )
    assert repository.created["source_type"] == "text"
    assert repository.text_completed["manual_text"] == "Buy the reclaim of VWAP"
    with pytest.raises(HTTPException) as caught:
        _call_upload(
            monkeypatch,
            tmp_path,
            _FakeDocumentRepository(),
            filename=None,
            content_type=None,
            data=None,
            notes="x" * 1001,
        )
    assert caught.value.status_code == 400
