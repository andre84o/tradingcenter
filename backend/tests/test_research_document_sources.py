"""Text PDF / DRM-free EPUB uploads are routed like pasted strategy text."""

from __future__ import annotations

import asyncio
import hashlib
import io
import zipfile
from typing import Any
from uuid import UUID

import pytest
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.config import Settings
from app.services.research_ingestion import (
    ResearchIngestionError,
    combine_source_text,
    extract_epub_text,
    extract_pdf_text,
    normalize_extracted_text,
)

pypdf = pytest.importorskip("pypdf")


# --------------------------------------------------------------- builders


def _pdf(lines: list[str] | None, *, password: str | None = None) -> bytes:
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    if lines:
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {NameObject("/F1"): writer._add_object(font)}
                )
            }
        )
        ops = "BT /F1 12 Tf 72 720 Td " + " ".join(
            f"({line}) Tj 0 -16 Td" for line in lines
        ) + " ET"
        stream = DecodedStreamObject()
        stream.set_data(ops.encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if password is not None:
        writer.encrypt(password)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


_CONTAINER = (
    '<?xml version="1.0"?>'
    '<container version="1.0" '
    'xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" '
    'media-type="application/oebps-package+xml"/></rootfiles></container>'
)
_OPF = (
    '<?xml version="1.0"?>'
    '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
    "<manifest>"
    '<item id="c2" href="b_second.xhtml" media-type="application/xhtml+xml"/>'
    '<item id="c1" href="a_first.xhtml" media-type="application/xhtml+xml"/>'
    "</manifest>"
    '<spine><itemref idref="c2"/><itemref idref="c1"/></spine>'
    "</package>"
)


def _chapter(body: str) -> str:
    return (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head>'
        "<title>Ignored title</title><style>p{color:red}</style></head>"
        f"<body>{body}<script>var x = 1;</script></body></html>"
    )


def _epub(
    entries: dict[str, str] | None = None,
    *,
    with_opf: bool = True,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/epub+zip")
        if with_opf:
            archive.writestr("META-INF/container.xml", _CONTAINER)
            archive.writestr("OEBPS/content.opf", _OPF)
        for name, content in (entries or {}).items():
            archive.writestr(name, content)
    return buffer.getvalue()


_CHAPTERS = {
    "OEBPS/a_first.xhtml": _chapter("<p>Stop below   the previous low.</p>"),
    "OEBPS/b_second.xhtml": _chapter(
        "<h1>Entry</h1><p>Enter after the reclaim &amp; close.</p>"
    ),
}


# ------------------------------------------------------------------ PDF


def test_pdf_text_is_extracted_and_normalised() -> None:
    text = extract_pdf_text(
        _pdf(["Enter after   reclaim", "Stop below low"]),
        max_chars=1000,
    )
    assert text == "Enter after reclaim\nStop below low"


def test_pdf_without_text_layer_is_rejected_as_possibly_scanned() -> None:
    with pytest.raises(ResearchIngestionError, match="scanned"):
        extract_pdf_text(_pdf(None), max_chars=1000)


def test_encrypted_pdf_is_rejected() -> None:
    with pytest.raises(ResearchIngestionError, match="encrypted"):
        extract_pdf_text(_pdf(["Secret"], password="pw"), max_chars=1000)


def test_damaged_and_empty_pdf_are_rejected() -> None:
    with pytest.raises(ResearchIngestionError, match="could not be read"):
        extract_pdf_text(b"not a pdf at all", max_chars=1000)
    with pytest.raises(ResearchIngestionError, match="empty"):
        extract_pdf_text(b"", max_chars=1000)


def test_pdf_text_over_limit_is_rejected_like_pasted_text() -> None:
    with pytest.raises(ResearchIngestionError, match="exceeds the configured limit"):
        extract_pdf_text(_pdf(["x" * 300]), max_chars=100)


# ----------------------------------------------------------------- EPUB


def test_epub_text_follows_spine_order_and_skips_script_style() -> None:
    text = extract_epub_text(
        _epub(_CHAPTERS),
        max_chars=1000,
        max_uncompressed_bytes=1_000_000,
    )
    assert text == (
        "Entry\n\nEnter after the reclaim & close.\n\n"
        "Stop below the previous low."
    )
    assert "var x" not in text and "color" not in text
    assert "Ignored title" not in text


def test_epub_without_opf_falls_back_to_name_order() -> None:
    text = extract_epub_text(
        _epub(_CHAPTERS, with_opf=False),
        max_chars=1000,
        max_uncompressed_bytes=1_000_000,
    )
    assert text.index("Stop below") < text.index("Enter after")


def test_epub_without_text_is_rejected() -> None:
    with pytest.raises(ResearchIngestionError, match="no extractable text"):
        extract_epub_text(
            _epub({"OEBPS/a_first.xhtml": _chapter(""), "OEBPS/b_second.xhtml": _chapter("")}),
            max_chars=1000,
            max_uncompressed_bytes=1_000_000,
        )


def test_drm_epub_is_rejected_but_font_obfuscation_is_allowed() -> None:
    def encryption(uri: str) -> str:
        return (
            '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
            'xmlns:enc="http://www.w3.org/2001/04/xmlenc#">'
            "<enc:EncryptedData><enc:CipherData>"
            f'<enc:CipherReference URI="{uri}"/>'
            "</enc:CipherData></enc:EncryptedData></encryption>"
        )

    drm = dict(_CHAPTERS)
    drm["META-INF/encryption.xml"] = encryption("OEBPS/a_first.xhtml")
    with pytest.raises(ResearchIngestionError, match="DRM"):
        extract_epub_text(_epub(drm), max_chars=1000, max_uncompressed_bytes=1_000_000)

    fonts = dict(_CHAPTERS)
    fonts["META-INF/encryption.xml"] = encryption("OEBPS/fonts/body.otf")
    assert "Entry" in extract_epub_text(
        _epub(fonts), max_chars=1000, max_uncompressed_bytes=1_000_000
    )


def test_epub_zip_bomb_guards() -> None:
    bomb = dict(_CHAPTERS)
    bomb["OEBPS/a_first.xhtml"] = _chapter("<p>" + "A" * 200_000 + "</p>")
    with pytest.raises(ResearchIngestionError, match="size limit"):
        extract_epub_text(_epub(bomb), max_chars=1000, max_uncompressed_bytes=50_000)

    many = {f"OEBPS/x{i}.css": "" for i in range(2001)}
    with pytest.raises(ResearchIngestionError, match="too many entries"):
        extract_epub_text(_epub(many), max_chars=1000, max_uncompressed_bytes=1_000_000)


def test_damaged_epub_is_rejected() -> None:
    with pytest.raises(ResearchIngestionError, match="could not be read"):
        extract_epub_text(b"PK-not-a-zip", max_chars=1000, max_uncompressed_bytes=1000)


# --------------------------------------------------------------- helpers


def test_normalise_and_combine() -> None:
    assert normalize_extracted_text("a\x00b \t c\r\n\n\n\nd") == "ab c\n\nd"
    assert combine_source_text("Notes", "Doc", max_chars=100) == "Notes\n\nDoc"
    assert combine_source_text("", "Doc", max_chars=100) == "Doc"
    with pytest.raises(ResearchIngestionError, match="together exceed"):
        combine_source_text("n" * 60, "d" * 60, max_chars=100)


# -------------------------------------------------------------- endpoint


class _FakeResearchRepository:
    def __init__(self) -> None:
        self.created: dict[str, Any] | None = None
        self.completed: dict[str, Any] | None = None
        self.failed: str | None = None

    async def create_upload_source(self, **kwargs: Any) -> dict[str, Any]:
        self.created = kwargs
        return {"id": kwargs["source_id"]}

    async def complete_text_source(self, **kwargs: Any) -> dict[str, Any]:
        self.completed = kwargs
        return {"source": {"id": str(kwargs["source_id"])}, "job": {}}

    async def mark_upload_failed(self, *, source_id: UUID, error: str) -> None:
        self.failed = error


def _upload(
    monkeypatch, filename: str, content_type: str, data: bytes, notes: str | None
):
    from app import main as main_module

    repository = _FakeResearchRepository()
    settings = Settings(_env_file=None, research_max_source_text_chars=1000)
    monkeypatch.setattr(
        main_module,
        "_require_research_repository",
        lambda: (settings, repository),
    )
    upload = UploadFile(
        file=io.BytesIO(data),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )
    coroutine = main_module.research_source_upload(
        file=upload,
        notes=notes,
        user={"id": "00000000-0000-0000-0000-000000000001"},
    )
    return repository, coroutine


@pytest.mark.parametrize(
    ("filename", "content_type", "builder", "mime", "expected"),
    [
        (
            "strategy.pdf",
            "application/pdf",
            lambda: _pdf(["Enter after reclaim"]),
            "application/pdf",
            "Enter after reclaim",
        ),
        (
            "book.epub",
            "application/epub+zip",
            lambda: _epub(_CHAPTERS),
            "application/epub+zip",
            "Enter after the reclaim & close.",
        ),
    ],
)
def test_endpoint_routes_documents_to_text_source(
    monkeypatch, filename, content_type, builder, mime, expected
) -> None:
    data = builder()
    repository, coroutine = _upload(
        monkeypatch, filename, content_type, data, "  My notes  "
    )
    asyncio.run(coroutine)

    assert repository.created is not None and repository.completed is not None
    assert repository.created["source_type"] == "text"
    assert repository.created["job_type"] == "multimodal_learning"
    assert repository.created["original_filename"] == filename
    assert repository.created["mime_type"] == mime
    manual_text = repository.completed["manual_text"]
    assert manual_text.startswith("My notes\n\n")
    assert expected in manual_text
    assert repository.created["manual_text"] == manual_text
    assert repository.completed["content_sha256"] == hashlib.sha256(data).hexdigest()
    assert repository.completed["size_bytes"] == len(data)


def test_endpoint_rejects_scanned_pdf_with_400(monkeypatch) -> None:
    repository, coroutine = _upload(
        monkeypatch, "scan.pdf", "application/pdf", _pdf(None), None
    )
    with pytest.raises(HTTPException) as caught:
        asyncio.run(coroutine)
    assert caught.value.status_code == 400
    assert "scanned" in str(caught.value.detail)
    assert repository.created is None
