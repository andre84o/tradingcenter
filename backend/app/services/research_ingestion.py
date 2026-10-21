from __future__ import annotations

import bisect
import hashlib
import io
import mimetypes
import re
import posixpath
import shutil
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from uuid import UUID
from xml.etree import ElementTree

from fastapi import UploadFile


ALLOWED_VIDEO_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".webm",
    ".mkv",
    ".m4v",
}
ALLOWED_VIDEO_MIME_TYPES = {
    "video/mp4",
    "video/quicktime",
    "video/webm",
    "video/x-matroska",
    "video/x-m4v",
    "application/octet-stream",
}
ALLOWED_IMAGE_EXTENSIONS = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
}
ALLOWED_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/webp",
    "application/octet-stream",
}
ALLOWED_PDF_EXTENSIONS = {".pdf"}
ALLOWED_PDF_MIME_TYPES = {"application/pdf", "application/x-pdf"}
ALLOWED_EPUB_EXTENSIONS = {".epub"}
ALLOWED_EPUB_MIME_TYPES = {"application/epub+zip"}
# Text-document kinds that are routed exactly like pasted strategy text.
DOCUMENT_UPLOAD_KINDS = {"pdf", "epub"}
DOCUMENT_MIME_TYPES = {
    "pdf": "application/pdf",
    "epub": "application/epub+zip",
}
# Zip-bomb guards for EPUB containers.
EPUB_MAX_ENTRIES = 2000
EPUB_TEXT_SUFFIXES = (".xhtml", ".html", ".htm")
EPUB_FONT_SUFFIXES = (".otf", ".ttf", ".woff", ".woff2")
YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


class ResearchIngestionError(ValueError):
    pass


@dataclass(frozen=True)
class StoredVideo:
    storage_key: str
    content_sha256: str
    size_bytes: int
    mime_type: str | None
    title: str | None = None
    duration_seconds: float | None = None


@dataclass(frozen=True)
class StoredImage:
    storage_key: str
    content_sha256: str
    size_bytes: int
    mime_type: str | None


def validate_source_notes(
    value: str | None,
    *,
    max_chars: int,
) -> str:
    text = (value or "").strip()
    if len(text) > max_chars:
        raise ResearchIngestionError(
            f"Strategy notes exceed the configured limit of {max_chars} characters"
        )
    return text


def classify_upload(
    filename: str | None,
    content_type: str | None,
) -> str:
    suffix = Path(filename or "").suffix.lower()
    normalized_type = (
        content_type.split(";", 1)[0].strip().lower()
        if content_type
        else None
    )
    if suffix in ALLOWED_PDF_EXTENSIONS:
        return "pdf"
    if suffix in ALLOWED_EPUB_EXTENSIONS:
        return "epub"
    if suffix in ALLOWED_VIDEO_EXTENSIONS:
        return "video"
    if suffix in ALLOWED_IMAGE_EXTENSIONS:
        return "image"
    if normalized_type in ALLOWED_PDF_MIME_TYPES:
        return "pdf"
    if normalized_type in ALLOWED_EPUB_MIME_TYPES:
        return "epub"
    if normalized_type in ALLOWED_VIDEO_MIME_TYPES:
        return "video"
    if normalized_type in ALLOWED_IMAGE_MIME_TYPES:
        return "image"
    raise ResearchIngestionError(
        "Unsupported research upload format"
    )


_INLINE_WHITESPACE = re.compile(r"[ \t\f\v\u00a0]+")
_EXCESS_BLANK_LINES = re.compile(r"\n{3,}")


def normalize_extracted_text(value: str) -> str:
    """Collapse document extraction whitespace; drop NUL/control noise."""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    text = "".join(
        ch for ch in text if ch in "\n\t" or ch.isprintable()
    )
    lines = [
        _INLINE_WHITESPACE.sub(" ", line).strip()
        for line in text.split("\n")
    ]
    return _EXCESS_BLANK_LINES.sub(
        "\n\n", "\n".join(lines)
    ).strip()


def extract_pdf_text(
    data: bytes,
    *,
    max_chars: int,
) -> str:
    """Extract the text layer of a text PDF. No OCR, no vision.

    Fails closed (ResearchIngestionError) when the PDF is encrypted,
    unreadable, has no extractable text (for example a scanned PDF), or
    its text exceeds ``max_chars`` (same rule as pasted strategy text).
    """
    if not data:
        raise ResearchIngestionError("PDF file is empty")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ResearchIngestionError(
            "PDF support is not installed (pypdf)"
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ResearchIngestionError(
                "PDF is encrypted or password protected; "
                "upload an unprotected PDF"
            )
        parts: list[str] = []
        total = 0
        for page in reader.pages:
            page_text = normalize_extracted_text(
                page.extract_text() or ""
            )
            if not page_text:
                continue
            parts.append(page_text)
            total += len(page_text) + 2
            if total > max_chars + 2:
                break
    except ResearchIngestionError:
        raise
    except Exception as exc:  # pypdf raises assorted errors on bad input
        raise ResearchIngestionError(
            "PDF could not be read; the file may be damaged"
        ) from exc

    text = "\n\n".join(parts).strip()
    if not text:
        raise ResearchIngestionError(
            "PDF contains no extractable text; it may be a scanned "
            "PDF (scanned/image-only PDFs are not supported)"
        )
    if len(text) > max_chars:
        raise ResearchIngestionError(
            f"PDF text exceeds the configured limit of {max_chars} characters"
        )
    return text


def combine_source_text(
    notes: str,
    document_text: str,
    *,
    max_chars: int,
) -> str:
    """Join optional strategy notes with extracted document text."""
    combined = "\n\n".join(
        part for part in (notes.strip(), document_text.strip()) if part
    )
    if len(combined) > max_chars:
        raise ResearchIngestionError(
            "Strategy notes and document text together exceed the "
            f"configured limit of {max_chars} characters"
        )
    return combined


class _EpubTextParser(HTMLParser):
    """Collect visible text from an XHTML chapter; skip script/style."""

    _SKIP = {"script", "style", "head", "title"}
    _BLOCK = {
        "p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5",
        "h6", "section", "article", "blockquote", "pre", "table",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs) -> None:
        tag = tag.lower()
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag) -> None:
        tag = tag.lower()
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in self._BLOCK:
            self.parts.append("\n")

    def handle_data(self, data) -> None:
        if not self._skip_depth:
            self.parts.append(data)


def _html_to_text(markup: str) -> str:
    parser = _EpubTextParser()
    parser.feed(markup)
    parser.close()
    return normalize_extracted_text("".join(parser.parts))


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _epub_package(
    archive: zipfile.ZipFile,
    read_entry,
) -> tuple[list[str], str | None, str | None]:
    """Spine-ordered content documents plus OPF title/author.

    Returns ``([], None, None)`` when the container/OPF is unusable.
    """
    try:
        container = ElementTree.fromstring(
            read_entry("META-INF/container.xml")
        )
        rootfile = next(
            element.get("full-path")
            for element in container.iter()
            if _xml_local(element.tag) == "rootfile"
            and element.get("full-path")
        )
        opf = ElementTree.fromstring(read_entry(rootfile))
    except ResearchIngestionError:
        raise
    except Exception:
        return [], None, None
    base = posixpath.dirname(rootfile)
    manifest: dict[str, str] = {}
    title: str | None = None
    author: str | None = None
    for element in opf.iter():
        local = _xml_local(element.tag)
        if local == "item":
            item_id = element.get("id")
            href = element.get("href")
            if item_id and href:
                manifest[item_id] = posixpath.normpath(
                    posixpath.join(base, unquote(href))
                )
        elif local == "title" and title is None:
            title = " ".join((element.text or "").split()) or None
        elif local == "creator" and author is None:
            author = " ".join((element.text or "").split()) or None
    names = set(archive.namelist())
    paths: list[str] = []
    for element in opf.iter():
        if _xml_local(element.tag) == "itemref":
            path = manifest.get(element.get("idref") or "")
            if path and path in names and path not in paths:
                paths.append(path)
    return paths, title, author


def _epub_spine_paths(
    archive: zipfile.ZipFile,
    read_entry,
) -> list[str]:
    """Spine-ordered content documents, or [] when the OPF is unusable."""
    return _epub_package(archive, read_entry)[0]


_EPUB_DRM_ERROR = (
    "EPUB is DRM-protected or encrypted; upload a DRM-free EPUB"
)


def _open_epub(
    data: bytes,
    *,
    max_uncompressed_bytes: int,
):
    """Open an EPUB with the zip-bomb guards; return (archive, read_entry).

    ``read_entry`` never trusts declared sizes: it reads at most the
    remaining uncompressed budget plus one byte and fails closed beyond it.
    """
    if not data:
        raise ResearchIngestionError("EPUB file is empty")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ResearchIngestionError(
            "EPUB could not be read; the file may be damaged"
        ) from exc
    if len(archive.infolist()) > EPUB_MAX_ENTRIES:
        archive.close()
        raise ResearchIngestionError(
            "EPUB has too many entries to be processed safely"
        )
    budget = {"remaining": max_uncompressed_bytes}

    def read_entry(name: str) -> bytes:
        with archive.open(name) as handle:
            payload = handle.read(budget["remaining"] + 1)
        if len(payload) > budget["remaining"]:
            raise ResearchIngestionError(
                "EPUB expands beyond the configured size limit"
            )
        budget["remaining"] -= len(payload)
        return payload

    return archive, read_entry


def _reject_epub_drm(names: set[str], read_entry) -> None:
    """Fail closed on DRM/encryption; font obfuscation alone is allowed."""
    if "META-INF/encryption.xml" in names:
        encryption = ElementTree.fromstring(
            read_entry("META-INF/encryption.xml")
        )
        for element in encryption.iter():
            if _xml_local(element.tag) != "CipherReference":
                continue
            uri = unquote(element.get("URI") or "").lower()
            if not uri.endswith(EPUB_FONT_SUFFIXES):
                raise ResearchIngestionError(_EPUB_DRM_ERROR)
    if "META-INF/rights.xml" in names:
        raise ResearchIngestionError(_EPUB_DRM_ERROR)


def _epub_content_paths(
    archive: zipfile.ZipFile,
    read_entry,
) -> tuple[list[str], str | None, str | None]:
    paths, title, author = _epub_package(archive, read_entry)
    if not paths:
        paths = sorted(
            name
            for name in archive.namelist()
            if name.lower().endswith(EPUB_TEXT_SUFFIXES)
        )
    return paths, title, author


def extract_epub_text(
    data: bytes,
    *,
    max_chars: int,
    max_uncompressed_bytes: int,
) -> str:
    """Extract chapter text from a DRM-free EPUB (standard library only).

    Reads META-INF/container.xml -> OPF -> spine order; falls back to all
    .xhtml/.html entries in name order when the OPF is unusable. Fails
    closed on DRM/encryption, zip bombs, unreadable files, no text, or
    text over ``max_chars``.
    """
    archive, read_entry = _open_epub(
        data, max_uncompressed_bytes=max_uncompressed_bytes
    )
    with archive:
        try:
            _reject_epub_drm(set(archive.namelist()), read_entry)
            paths, _, _ = _epub_content_paths(archive, read_entry)
            parts: list[str] = []
            total = 0
            for path in paths:
                chapter = _html_to_text(
                    read_entry(path).decode("utf-8", errors="replace")
                )
                if not chapter:
                    continue
                parts.append(chapter)
                total += len(chapter) + 2
                if total > max_chars + 2:
                    break
        except ResearchIngestionError:
            raise
        except Exception as exc:
            raise ResearchIngestionError(
                "EPUB could not be read; the file may be damaged"
            ) from exc

    text = "\n\n".join(parts).strip()
    if not text:
        raise ResearchIngestionError(
            "EPUB contains no extractable text"
        )
    if len(text) > max_chars:
        raise ResearchIngestionError(
            f"EPUB text exceeds the configured limit of {max_chars} characters"
        )
    return text


def extract_document_text(
    kind: str,
    data: bytes,
    *,
    max_chars: int,
    max_uncompressed_bytes: int,
) -> str:
    """Dispatch a text-document upload (pdf/epub) to its extractor."""
    if kind == "pdf":
        return extract_pdf_text(data, max_chars=max_chars)
    if kind == "epub":
        return extract_epub_text(
            data,
            max_chars=max_chars,
            max_uncompressed_bytes=max_uncompressed_bytes,
        )
    raise ResearchIngestionError("Unsupported research document format")


# ---------------------------------------------------------------------------
# Whole-document parsing (docs/research-document-books.md, doc-split-v1)
# ---------------------------------------------------------------------------

DOCUMENT_SPLIT_VERSION = "doc-split-v1"
EPUB_PARSER_VERSION = "1"
# Stored figure formats: exactly what Research Vision accepts (JPEG, PNG,
# GIF, WebP detected from the bytes, readable pixel size, each side at most
# DOCUMENT_IMAGE_MAX_SIDE, at most DOCUMENT_IMAGE_MAX_BYTES). Anything else
# is skipped at storage time and counted in image_skipped, never silently.
DOCUMENT_IMAGE_TYPES = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "gif": "image/gif",
    "webp": "image/webp",
}
DOCUMENT_IMAGE_MAX_SIDE = 8192
DOCUMENT_IMAGE_MAX_BYTES = 32 * 1024 * 1024
DOCUMENT_IMAGE_SKIP_REASONS = (
    "too_small",
    "duplicate",
    "cap",
    "unsupported_format",
    "unknown_size",
    "too_large",
    "missing",
    "budget",
)
# Upper bound on decoded raw pixel bytes for one PDF image before it is
# re-encoded as PNG; larger images are skipped (counted, never silent).
DOCUMENT_MAX_DECODED_IMAGE_BYTES = 64 * 1024 * 1024
_PDF_XOBJECT_MAX_DEPTH = 3


@dataclass(frozen=True)
class DocumentSection:
    """One contiguous, never-truncated slice of the extracted text."""

    segment_index: int
    text: str
    char_start: int
    char_end: int
    locator: dict[str, Any]
    heading_path: tuple[str, ...]
    part: int
    parts: int
    text_sha256: str

    def segment_metadata(self, document_format: str) -> dict[str, Any]:
        locator = dict(self.locator)
        locator["heading_path"] = list(self.heading_path)
        locator["part"] = self.part
        locator["parts"] = self.parts
        return {
            "source_kind": "document",
            "format": document_format,
            "locator": locator,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "text_sha256": self.text_sha256,
            "split_version": DOCUMENT_SPLIT_VERSION,
        }


@dataclass(frozen=True)
class DocumentFigure:
    """An extracted figure, tied to the section it appears in."""

    figure_index: int
    data: bytes = field(repr=False)
    extension: str = "png"
    mime_type: str = "image/png"
    sha256: str = ""
    width: int = 0
    height: int = 0
    segment_index: int = 0
    locator: dict[str, Any] = field(default_factory=dict)

    def frame_metadata(self) -> dict[str, Any]:
        return {
            "source_kind": "document",
            "segment_index": self.segment_index,
            "locator": self.locator,
            "image_sha256": self.sha256,
            "width": self.width,
            "height": self.height,
            "mime_type": self.mime_type,
        }


@dataclass(frozen=True)
class ParsedDocument:
    format: str
    title: str | None
    author: str | None
    page_count: int | None
    chapter_count: int | None
    text: str
    sections: tuple[DocumentSection, ...]
    figures: tuple[DocumentFigure, ...]
    image_skipped: dict[str, int]
    parser: dict[str, str]
    split_version: str = DOCUMENT_SPLIT_VERSION

    def document_metadata(self) -> dict[str, Any]:
        """``research_sources.metadata.document`` per the contract."""
        return {
            "format": self.format,
            "title": self.title,
            "author": self.author,
            "page_count": self.page_count,
            "chapter_count": self.chapter_count,
            "section_count": len(self.sections),
            "image_count": len(self.figures),
            "image_skipped": dict(self.image_skipped),
            "text_chars": len(self.text),
            "parser": dict(self.parser),
            "split_version": self.split_version,
        }


# --------------------------------------------------------------- images


def image_dimensions(data: bytes) -> tuple[str, int, int] | None:
    """(extension, width, height) for PNG/JPEG/WEBP bytes, stdlib only."""
    if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        width, height = struct.unpack(">II", data[16:24])
        return "png", width, height
    if data[:2] == b"\xff\xd8":
        index = 2
        size = len(data)
        while index + 4 <= size:
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker == 0xFF:
                index += 1
                continue
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            (length,) = struct.unpack(">H", data[index + 2:index + 4])
            if (
                0xC0 <= marker <= 0xCF
                and marker not in (0xC4, 0xC8, 0xCC)
            ):
                if index + 9 > size:
                    return None
                height, width = struct.unpack(
                    ">HH", data[index + 5:index + 9]
                )
                return "jpg", width, height
            if length < 2:
                return None
            index += 2 + length
        return None
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        width, height = struct.unpack("<HH", data[6:10])
        return "gif", width, height
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8 ":
            width = struct.unpack("<H", data[26:28])[0] & 0x3FFF
            height = struct.unpack("<H", data[28:30])[0] & 0x3FFF
            return "webp", width, height
        if chunk == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return "webp", (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        if chunk == b"VP8X":
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return "webp", width, height
    return None


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        struct.pack(">I", len(payload))
        + kind
        + payload
        + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
    )


def encode_png(
    *,
    width: int,
    height: int,
    bit_depth: int,
    color_type: int,
    raw: bytes,
    palette: bytes | None = None,
) -> bytes:
    """Encode packed raw rows (PDF layout, byte-aligned rows) as PNG."""
    channels = {0: 1, 2: 3, 3: 1}[color_type]
    stride = (width * channels * bit_depth + 7) // 8
    if len(raw) < stride * height:
        raise ValueError("raw image data is shorter than declared")
    rows = b"".join(
        b"\x00" + raw[row * stride:(row + 1) * stride]
        for row in range(height)
    )
    header = struct.pack(
        ">IIBBBBB", width, height, bit_depth, color_type, 0, 0, 0
    )
    chunks = [_png_chunk(b"IHDR", header)]
    if palette is not None:
        chunks.append(_png_chunk(b"PLTE", palette))
    chunks.append(_png_chunk(b"IDAT", zlib.compress(rows, 6)))
    chunks.append(_png_chunk(b"IEND", b""))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


class _FigureSkip(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _FigureCollector:
    """Applies the skip rules and counts every skipped image by reason."""

    def __init__(self, *, max_images: int, min_pixels: int) -> None:
        self.max_images = max_images
        self.min_pixels = min_pixels
        self.kept: list[dict[str, Any]] = []
        self.hashes: set[str] = set()
        self.skipped: dict[str, int] = {
            reason: 0 for reason in DOCUMENT_IMAGE_SKIP_REASONS
        }

    def precheck(self, width: int, height: int) -> bool:
        """Cheap checks before the image is decoded or read."""
        if width <= 0 or height <= 0:
            self.skipped["unknown_size"] += 1
            return False
        if max(width, height) > DOCUMENT_IMAGE_MAX_SIDE:
            self.skipped["too_large"] += 1
            return False
        if width * height < self.min_pixels:
            self.skipped["too_small"] += 1
            return False
        if len(self.kept) >= self.max_images:
            self.skipped["cap"] += 1
            return False
        return True

    def skip(self, reason: str) -> None:
        self.skipped[reason] += 1

    def add(
        self,
        data: bytes,
        *,
        extension: str,
        width: int,
        height: int,
        position: int,
        locator: dict[str, Any],
    ) -> None:
        # Final gate on the bytes that will be stored, exactly as Research
        # Vision will see them.
        if len(data) > DOCUMENT_IMAGE_MAX_BYTES:
            self.skipped["too_large"] += 1
            return
        info = image_dimensions(data)
        if info is None or info[0] not in DOCUMENT_IMAGE_TYPES:
            self.skipped["unknown_size"] += 1
            return
        extension, width, height = info
        if width <= 0 or height <= 0:
            self.skipped["unknown_size"] += 1
            return
        if max(width, height) > DOCUMENT_IMAGE_MAX_SIDE:
            self.skipped["too_large"] += 1
            return
        digest = hashlib.sha256(data).hexdigest()
        if digest in self.hashes:
            self.skipped["duplicate"] += 1
            return
        self.hashes.add(digest)
        self.kept.append(
            {
                "data": data,
                "extension": extension,
                "sha256": digest,
                "width": width,
                "height": height,
                "position": position,
                "locator": locator,
            }
        )


# -------------------------------------------------------------- splitting


_PARAGRAPH_BREAK = re.compile(r"\n{2,}")
_LINE_BREAK = re.compile(r"\n")
_SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*[ \t]+")


def _regex_cuts(pattern: re.Pattern[str]):
    def cuts(text: str, start: int, end: int) -> list[int]:
        return [
            match.end()
            for match in pattern.finditer(text, start, end)
        ]

    return cuts


def _position_cuts(positions: list[int]):
    ordered = sorted(set(positions))

    def cuts(text: str, start: int, end: int) -> list[int]:
        low = bisect.bisect_right(ordered, start)
        high = bisect.bisect_left(ordered, end)
        return ordered[low:high]

    return cuts


def _hard_split(
    text: str, start: int, end: int, cap: int
) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    while end - start > cap:
        cut = start + cap
        space = max(
            text.rfind(" ", start + cap // 2, cut),
            text.rfind("\n", start + cap // 2, cut),
        )
        if space > start:
            cut = space + 1
        ranges.append((start, cut))
        start = cut
    ranges.append((start, end))
    return ranges


def _split_range(
    text: str,
    start: int,
    end: int,
    levels: list,
    cap: int,
) -> list[tuple[int, int]]:
    """Split [start, end) at the most preferred boundary level that has
    cut points, packing adjacent pieces greedily up to ``cap``."""
    if end - start <= cap:
        return [(start, end)]
    for depth, level in enumerate(levels):
        cuts = [
            point
            for point in level(text, start, end)
            if start < point < end
        ]
        if cuts:
            break
    else:
        return _hard_split(text, start, end, cap)
    rest = levels[depth + 1:]
    bounds = [start, *sorted(set(cuts)), end]
    ranges: list[tuple[int, int]] = []
    current: list[int] | None = None
    for low, high in zip(bounds, bounds[1:]):
        if high - low > cap:
            if current is not None:
                ranges.append((current[0], current[1]))
                current = None
            ranges.extend(_split_range(text, low, high, rest, cap))
        elif current is not None and high - current[0] <= cap:
            current[1] = high
        else:
            if current is not None:
                ranges.append((current[0], current[1]))
            current = [low, high]
    if current is not None:
        ranges.append((current[0], current[1]))
    return ranges


@dataclass(frozen=True)
class _Chapter:
    start: int
    end: int
    title: str | None
    locator: dict[str, Any]


def _heading_paths(
    starts: list[int],
    headings: list[tuple[int, int, str | None]],
) -> list[tuple[str, ...]]:
    """Active heading stack at each section start (pos <= start)."""
    ordered = sorted(headings, key=lambda item: (item[0], item[1]))
    stack: list[tuple[int, str | None]] = []
    paths: list[tuple[str, ...]] = []
    cursor = 0
    for start in starts:
        while cursor < len(ordered) and ordered[cursor][0] <= start:
            _, level, title = ordered[cursor]
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, title))
            cursor += 1
        path: list[str] = []
        for _, title in stack:
            if title and (not path or path[-1] != title):
                path.append(title)
        paths.append(tuple(path))
    return paths


def _build_sections(
    text: str,
    *,
    chapters: list[_Chapter],
    headings: list[tuple[int, int, str | None]],
    extra_cut_positions: list[int],
    section_max_chars: int,
    locate,
) -> list[DocumentSection]:
    heading_positions = [pos for pos, _, title in headings if title]
    levels = [_position_cuts(heading_positions)]
    if extra_cut_positions:
        levels.append(_position_cuts(extra_cut_positions))
    levels.extend(
        [
            _regex_cuts(_PARAGRAPH_BREAK),
            _regex_cuts(_LINE_BREAK),
            _regex_cuts(_SENTENCE_END),
        ]
    )
    pieces: list[tuple[int, int, _Chapter, int, int]] = []
    for chapter in chapters:
        if chapter.end <= chapter.start:
            continue
        ranges = _split_range(
            text, chapter.start, chapter.end, levels, section_max_chars
        )
        for number, (low, high) in enumerate(ranges, start=1):
            pieces.append((low, high, chapter, number, len(ranges)))
    paths = _heading_paths([piece[0] for piece in pieces], headings)
    sections: list[DocumentSection] = []
    for index, ((low, high, chapter, part, parts), path) in enumerate(
        zip(pieces, paths)
    ):
        body = text[low:high]
        sections.append(
            DocumentSection(
                segment_index=index,
                text=body,
                char_start=low,
                char_end=high,
                locator=locate(low, high, chapter),
                heading_path=path,
                part=part,
                parts=parts,
                text_sha256=hashlib.sha256(
                    body.encode("utf-8")
                ).hexdigest(),
            )
        )
    return sections


def _section_for(sections: list[DocumentSection], position: int) -> int:
    starts = [section.char_start for section in sections]
    index = bisect.bisect_right(starts, position) - 1
    return max(0, min(index, len(sections) - 1))


def _finish_figures(
    collector: _FigureCollector,
    sections: list[DocumentSection],
    *,
    locator_for,
) -> tuple[DocumentFigure, ...]:
    figures: list[DocumentFigure] = []
    for index, item in enumerate(collector.kept):
        segment_index = _section_for(sections, item["position"])
        figures.append(
            DocumentFigure(
                figure_index=index,
                data=item["data"],
                extension=item["extension"],
                mime_type=DOCUMENT_IMAGE_TYPES[item["extension"]],
                sha256=item["sha256"],
                width=item["width"],
                height=item["height"],
                segment_index=segment_index,
                locator=locator_for(item, sections[segment_index]),
            )
        )
    return tuple(figures)


def _assert_full_coverage(text: str, sections: list[DocumentSection]) -> None:
    """Fail closed if any character was lost or duplicated by the split."""
    position = 0
    for section in sections:
        if section.char_start != position or not section.text:
            raise ResearchIngestionError(
                "Document split lost text; refusing to store it"
            )
        position = section.char_end
    if position != len(text) or "".join(
        section.text for section in sections
    ) != text:
        raise ResearchIngestionError(
            "Document split lost text; refusing to store it"
        )


# -------------------------------------------------------------------- PDF


_PDF_KEYWORD_HEADING = re.compile(
    r"^(?P<kw>CHAPTER|Chapter|PART|Part|BOOK|Book|SECTION|Section|"
    r"APPENDIX|Appendix)\s+(?:\d{1,3}|[IVXLC]{1,7}|[A-Z])\b[^\n]{0,70}$",
    re.MULTILINE,
)
_PDF_NUMBERED_HEADING = re.compile(
    r"^(?P<num>\d{1,2}(?:\.\d{1,2}){1,2})\.?\s+[A-Z][^\n]{2,70}$",
    re.MULTILINE,
)
_PDF_KEYWORD_LEVEL = {"part": 1, "book": 1, "chapter": 2, "appendix": 2, "section": 3}


def _pdf_detected_headings(text: str) -> list[tuple[int, int, str]]:
    """Conservative heading detection for PDFs without an outline."""
    found: list[tuple[int, int, str]] = []
    for match in _PDF_KEYWORD_HEADING.finditer(text):
        line = match.group(0).strip()
        if len(line.split()) > 10 or line.endswith((",", ";", ":")):
            continue
        level = _PDF_KEYWORD_LEVEL[match.group("kw").lower()]
        found.append((match.start(), level, line))
    for match in _PDF_NUMBERED_HEADING.finditer(text):
        line = match.group(0).strip()
        if len(line.split()) > 10 or line.endswith((".", ",", ";", ":")):
            continue
        level = 2 + match.group("num").count(".")
        found.append((match.start(), level, line))
    return found


def _pdf_outline_entries(reader) -> list[tuple[int, str, int]]:
    """Flattened outline as (depth, title, zero-based page index)."""
    entries: list[tuple[int, str, int]] = []

    def walk(items, depth: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, depth + 1)
                continue
            try:
                title = " ".join(str(item.title or "").split())
                page_index = reader.get_destination_page_number(item)
            except Exception:
                continue
            if title and page_index is not None and page_index >= 0:
                entries.append((depth, title[:300], int(page_index)))

    try:
        walk(reader.outline, 0)
    except Exception:
        return []
    return entries


def _locate_title(text: str, start: int, end: int, title: str) -> int:
    words = title.split()
    if not words or start >= end:
        return start
    pattern = re.compile(
        r"\s+".join(re.escape(word) for word in words), re.IGNORECASE
    )
    match = pattern.search(text, start, end)
    if match is None:
        return start
    line_start = text.rfind("\n", start, match.start()) + 1
    return max(start, line_start)


def _pdf_filters(xobject) -> list[str]:
    raw = xobject.get("/Filter")
    if raw is None:
        return []
    raw = raw.get_object() if hasattr(raw, "get_object") else raw
    if isinstance(raw, list):
        return [str(item) for item in raw]
    return [str(raw)]


def _pdf_color_space(xobject) -> tuple[str, Any]:
    space = xobject.get("/ColorSpace")
    space = space.get_object() if hasattr(space, "get_object") else space
    if isinstance(space, list) and space:
        family = str(space[0])
        if family == "/ICCBased" and len(space) > 1:
            stream = space[1].get_object()
            channels = int(stream.get("/N", 0))
            return {1: "/DeviceGray", 3: "/DeviceRGB"}.get(
                channels, "/Unsupported"
            ), None
        if family == "/Indexed" and len(space) >= 4:
            return "/Indexed", space
        if family in ("/CalRGB",):
            return "/DeviceRGB", None
        if family in ("/CalGray",):
            return "/DeviceGray", None
        return family, None
    return str(space), None


def _pdf_image_bytes(xobject, width: int, height: int) -> tuple[str, bytes]:
    """(extension, bytes) for a PDF image XObject; raises _FigureSkip."""
    filters = _pdf_filters(xobject)
    if xobject.get("/ImageMask"):
        raise _FigureSkip("unsupported_format")
    decode = xobject.get("/Decode")
    if decode is not None:
        decode = decode.get_object() if hasattr(decode, "get_object") else decode
        if any(float(value) != index % 2 for index, value in enumerate(decode)):
            raise _FigureSkip("unsupported_format")
    if filters and filters[-1] in ("/DCTDecode", "/DCT"):
        data = xobject.get_data()
        if data[:2] != b"\xff\xd8":
            raise _FigureSkip("unsupported_format")
        return "jpg", data
    if any(
        name in ("/JPXDecode", "/CCITTFaxDecode", "/JBIG2Decode", "/CCF")
        for name in filters
    ):
        raise _FigureSkip("unsupported_format")
    bits = int(xobject.get("/BitsPerComponent", 8))
    family, indexed = _pdf_color_space(xobject)
    if family == "/DeviceRGB" and bits == 8:
        color_type, channels, palette = 2, 3, None
    elif family == "/DeviceGray" and bits in (1, 2, 4, 8):
        color_type, channels, palette = 0, 1, None
    elif family == "/Indexed" and bits in (1, 2, 4, 8):
        base, _, lookup = indexed[1], indexed[2], indexed[3]
        base = base.get_object() if hasattr(base, "get_object") else base
        if str(base) != "/DeviceRGB":
            raise _FigureSkip("unsupported_format")
        lookup = lookup.get_object()
        table = lookup.get_data() if hasattr(lookup, "get_data") else bytes(
            lookup.original_bytes
            if hasattr(lookup, "original_bytes")
            else lookup
        )
        entries = int(indexed[2]) + 1
        palette = bytes(table[: entries * 3])
        if len(palette) < 3 or len(palette) % 3:
            raise _FigureSkip("unsupported_format")
        color_type, channels = 3, 1
    else:
        raise _FigureSkip("unsupported_format")
    expected = ((width * channels * bits + 7) // 8) * height
    if expected > DOCUMENT_MAX_DECODED_IMAGE_BYTES:
        raise _FigureSkip("too_large")
    raw = xobject.get_data()
    return "png", encode_png(
        width=width,
        height=height,
        bit_depth=bits,
        color_type=color_type,
        raw=raw,
        palette=palette,
    )


def _pdf_page_images(page) -> list:
    """Image XObjects of a page in resource order (forms recursed)."""
    found: list = []

    def visit(resources, depth: int) -> None:
        if resources is None or depth > _PDF_XOBJECT_MAX_DEPTH:
            return
        resources = resources.get_object()
        xobjects = resources.get("/XObject")
        if xobjects is None:
            return
        xobjects = xobjects.get_object()
        for name in sorted(xobjects.keys()):
            reference = (
                xobjects.raw_get(name)
                if hasattr(xobjects, "raw_get")
                else xobjects[name]
            )
            xobject = reference.get_object()
            subtype = xobject.get("/Subtype")
            if subtype == "/Image":
                identity = getattr(reference, "idnum", None)
                found.append((identity, xobject))
            elif subtype == "/Form":
                visit(xobject.get("/Resources"), depth + 1)

    visit(page.get("/Resources"), 0)
    return found


def _parse_pdf(
    data: bytes,
    *,
    section_max_chars: int,
    max_images: int,
    image_min_pixels: int,
) -> ParsedDocument:
    if not data:
        raise ResearchIngestionError("PDF file is empty")
    try:
        import pypdf
        from pypdf import PdfReader
    except ImportError as exc:
        raise ResearchIngestionError(
            "PDF support is not installed (pypdf)"
        ) from exc

    collector = _FigureCollector(
        max_images=max_images, min_pixels=image_min_pixels
    )
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ResearchIngestionError(
                "PDF is encrypted or password protected; "
                "upload an unprotected PDF"
            )
        pages = list(reader.pages)
        page_texts = [
            normalize_extracted_text(page.extract_text() or "")
            for page in pages
        ]
        outline = _pdf_outline_entries(reader)
        meta = reader.metadata
        title = (
            " ".join(str(meta.title).split())[:500]
            if meta is not None and meta.title
            else None
        )
        author = (
            " ".join(str(meta.author).split())[:500]
            if meta is not None and meta.author
            else None
        )
    except ResearchIngestionError:
        raise
    except Exception as exc:  # pypdf raises assorted errors on bad input
        raise ResearchIngestionError(
            "PDF could not be read; the file may be damaged"
        ) from exc

    pieces: list[str] = []
    page_offsets: list[int | None] = []
    text_pages: list[tuple[int, int]] = []  # (offset, 1-based page)
    position = 0
    for number, page_text in enumerate(page_texts, start=1):
        if not page_text:
            page_offsets.append(None)
            continue
        if pieces:
            pieces.append("\n\n")
            position += 2
        page_offsets.append(position)
        text_pages.append((position, number))
        pieces.append(page_text)
        position += len(page_text)
    text = "".join(pieces)
    if not text.strip():
        raise ResearchIngestionError(
            "PDF contains no extractable text; it may be a scanned "
            "PDF (scanned/image-only PDFs are not supported)"
        )
    # Empty pages map to the start of the next page with text.
    next_offset = len(text)
    for index in range(len(page_offsets) - 1, -1, -1):
        if page_offsets[index] is None:
            page_offsets[index] = next_offset
        else:
            next_offset = page_offsets[index]
    page_end = {
        index: (
            page_offsets[index + 1]
            if index + 1 < len(page_offsets)
            else len(text)
        )
        for index in range(len(page_offsets))
    }
    text_page_starts = [offset for offset, _ in text_pages]

    def page_at(pos: int) -> int:
        index = bisect.bisect_right(text_page_starts, pos) - 1
        return text_pages[max(0, index)][1]

    chapter_depth = 0
    if outline:
        top = [entry for entry in outline if entry[0] == 0]
        # A single top entry wrapping several children is the book title.
        if len(top) == 1 and sum(1 for entry in outline if entry[0] == 1) >= 2:
            chapter_depth = 1
    headings: list[tuple[int, int, str | None]] = []
    chapter_starts: list[tuple[int, str]] = []
    for depth, entry_title, page_index in outline:
        if depth < chapter_depth or page_index >= len(page_offsets):
            continue
        start = page_offsets[page_index] or 0
        located = _locate_title(text, start, page_end[page_index], entry_title)
        level = depth - chapter_depth + 1
        headings.append((located, level, entry_title))
        if depth == chapter_depth:
            chapter_starts.append((located, entry_title))

    chapters: list[_Chapter] = []
    chapter_count: int | None = None
    if chapter_starts:
        chapter_starts.sort(key=lambda item: item[0])
        chapter_count = len(chapter_starts)
        bounds: list[tuple[int, str | None]] = []
        if chapter_starts[0][0] > 0:
            bounds.append((0, None))
            headings.append((0, 0, None))
        bounds.extend(chapter_starts)
        for index, (start, chapter_title) in enumerate(bounds):
            end = (
                bounds[index + 1][0]
                if index + 1 < len(bounds)
                else len(text)
            )
            chapters.append(_Chapter(start, end, chapter_title, {}))
    else:
        headings.extend(_pdf_detected_headings(text))
        chapters.append(_Chapter(0, len(text), None, {}))

    def last_visible(low: int, high: int) -> int:
        stripped = text[low:high].rstrip()
        return low + max(0, len(stripped) - 1)

    def locate(low: int, high: int, chapter: _Chapter) -> dict[str, Any]:
        first = low + (len(text[low:high]) - len(text[low:high].lstrip()))
        return {
            "pdf": {
                "page_start": page_at(min(first, high - 1)),
                "page_end": page_at(last_visible(low, high)),
            }
        }

    sections = _build_sections(
        text,
        chapters=chapters,
        headings=headings,
        extra_cut_positions=text_page_starts[1:],
        section_max_chars=section_max_chars,
        locate=locate,
    )
    _assert_full_coverage(text, sections)

    seen_objects: set[int] = set()
    try:
        for page_index, page in enumerate(pages):
            for identity, xobject in _pdf_page_images(page):
                if identity is not None and identity in seen_objects:
                    collector.skip("duplicate")
                    continue
                if identity is not None:
                    seen_objects.add(identity)
                try:
                    width = int(xobject.get("/Width", 0))
                    height = int(xobject.get("/Height", 0))
                except (TypeError, ValueError):
                    collector.skip("unknown_size")
                    continue
                if not collector.precheck(width, height):
                    continue
                try:
                    extension, payload = _pdf_image_bytes(
                        xobject, width, height
                    )
                except _FigureSkip as skipped:
                    collector.skip(skipped.reason)
                    continue
                except Exception:
                    collector.skip("unsupported_format")
                    continue
                collector.add(
                    payload,
                    extension=extension,
                    width=width,
                    height=height,
                    position=page_offsets[page_index] or 0,
                    locator={"pdf": {"page": page_index + 1}},
                )
    except ResearchIngestionError:
        raise
    except Exception as exc:
        raise ResearchIngestionError(
            "PDF could not be read; the file may be damaged"
        ) from exc

    figures = _finish_figures(
        collector,
        sections,
        locator_for=lambda item, section: item["locator"],
    )
    return ParsedDocument(
        format="pdf",
        title=title,
        author=author,
        page_count=len(pages),
        chapter_count=chapter_count,
        text=text,
        sections=tuple(sections),
        figures=figures,
        image_skipped=collector.skipped,
        parser={"name": "pypdf", "version": str(pypdf.__version__)},
    )


# ------------------------------------------------------------------- EPUB


def _visible_count(value: str) -> int:
    return sum(
        1 for ch in value if ch.isprintable() and not ch.isspace()
    )


class _EpubChapterParser(_EpubTextParser):
    """Text like ``_EpubTextParser`` plus h1-h3 headings and images.

    Positions are recorded as counts of visible (printable, non-space)
    characters, which ``normalize_extracted_text`` preserves exactly, so
    they map onto the normalised chapter text without markers.
    """

    _HEADINGS = {"h1": 1, "h2": 2, "h3": 3}

    def __init__(self) -> None:
        super().__init__()
        self.visible = 0
        self.headings: list[tuple[int, int, str]] = []
        self.images: list[tuple[int, str]] = []
        self.head_title = ""
        self._in_title = False
        self._heading: tuple[int, int, list[str]] | None = None

    def handle_starttag(self, tag, attrs) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = True
        if not self._skip_depth:
            if tag in self._HEADINGS and self._heading is None:
                self._heading = (self.visible, self._HEADINGS[tag], [])
            if tag in ("img", "image"):
                values = {key.lower(): value for key, value in attrs}
                src = (
                    values.get("src")
                    or values.get("xlink:href")
                    or values.get("href")
                )
                if src:
                    self.images.append((self.visible, src))
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag) -> None:
        tag = tag.lower()
        if tag == "title":
            self._in_title = False
        if tag in self._HEADINGS and self._heading is not None:
            start, level, parts = self._heading
            title = " ".join("".join(parts).split())
            if title:
                self.headings.append((start, level, title[:300]))
            self._heading = None
        super().handle_endtag(tag)

    def handle_data(self, data) -> None:
        if self._in_title:
            self.head_title += data
        if not self._skip_depth:
            self.visible += _visible_count(data)
            if self._heading is not None:
                self._heading[2].append(data)
        super().handle_data(data)


def _visible_offsets(text: str) -> list[int]:
    return [
        index
        for index, ch in enumerate(text)
        if ch.isprintable() and not ch.isspace()
    ]


def _parse_epub(
    data: bytes,
    *,
    section_max_chars: int,
    max_images: int,
    image_min_pixels: int,
    max_uncompressed_bytes: int,
) -> ParsedDocument:
    archive, read_entry = _open_epub(
        data, max_uncompressed_bytes=max_uncompressed_bytes
    )
    collector = _FigureCollector(
        max_images=max_images, min_pixels=image_min_pixels
    )
    pieces: list[str] = []
    chapters: list[_Chapter] = []
    headings: list[tuple[int, int, str | None]] = []
    pending_images: list[tuple[int, str, str]] = []  # (pos, doc, image)
    position = 0
    with archive:
        try:
            names = set(archive.namelist())
            _reject_epub_drm(names, read_entry)
            paths, title, author = _epub_content_paths(archive, read_entry)
            # Text first: every chapter is read (or the book is rejected)
            # before any image consumes the uncompressed budget.
            for path in paths:
                parser = _EpubChapterParser()
                parser.feed(
                    read_entry(path).decode("utf-8", errors="replace")
                )
                parser.close()
                chapter_text = normalize_extracted_text(
                    "".join(parser.parts)
                )
                visible = _visible_offsets(chapter_text)

                def offset(count: int) -> int:
                    return (
                        visible[count]
                        if count < len(visible)
                        else len(chapter_text)
                    )

                if chapter_text:
                    if pieces:
                        pieces.append("\n\n")
                        position += 2
                    base = position
                    chapter_title = (
                        parser.headings[0][2]
                        if parser.headings
                        else " ".join(parser.head_title.split())[:300]
                        or None
                    )
                    index = len(chapters) + 1
                    headings.append((base, 0, chapter_title))
                    for count, level, heading in parser.headings:
                        headings.append((base + offset(count), level, heading))
                    pieces.append(chapter_text)
                    position += len(chapter_text)
                    chapters.append(
                        _Chapter(
                            base,
                            position,
                            chapter_title,
                            {
                                "chapter_index": index,
                                "chapter_title": chapter_title,
                                "href": path,
                            },
                        )
                    )
                    for count, src in parser.images:
                        pending_images.append(
                            (base + offset(count), path, src)
                        )
                else:
                    # A text-less spine document (cover, plate page): its
                    # images attach to the next text position.
                    for _, src in parser.images:
                        pending_images.append((position, path, src))
        except ResearchIngestionError:
            raise
        except Exception as exc:
            raise ResearchIngestionError(
                "EPUB could not be read; the file may be damaged"
            ) from exc

        text = "".join(pieces)
        if not text.strip():
            raise ResearchIngestionError(
                "EPUB contains no extractable text"
            )
        # Chapter ranges own their trailing separator so they are contiguous.
        chapters = [
            _Chapter(
                chapter.start,
                chapters[index + 1].start if index + 1 < len(chapters) else len(text),
                chapter.title,
                chapter.locator,
            )
            for index, chapter in enumerate(chapters)
        ]

        def locate(low: int, high: int, chapter: _Chapter) -> dict[str, Any]:
            return {"epub": dict(chapter.locator)}

        sections = _build_sections(
            text,
            chapters=chapters,
            headings=headings,
            extra_cut_positions=[],
            section_max_chars=section_max_chars,
            locate=locate,
        )
        _assert_full_coverage(text, sections)

        seen_paths: set[str] = set()
        for pos, document_path, src in pending_images:
            target = unquote(src.split("#", 1)[0].strip())
            if not target or target.startswith(("data:", "http:", "https:")):
                collector.skip("missing")
                continue
            image_path = posixpath.normpath(
                posixpath.join(posixpath.dirname(document_path), target)
            )
            if image_path in seen_paths:
                collector.skip("duplicate")
                continue
            seen_paths.add(image_path)
            if image_path not in names:
                collector.skip("missing")
                continue
            if len(collector.kept) >= collector.max_images:
                collector.skip("cap")
                continue
            try:
                payload = read_entry(image_path)
            except ResearchIngestionError:
                collector.skip("budget")
                continue
            except Exception:
                collector.skip("missing")
                continue
            if len(payload) > DOCUMENT_IMAGE_MAX_BYTES:
                collector.skip("too_large")
                continue
            info = image_dimensions(payload)
            if info is None:
                known = image_path.lower().endswith(
                    (".png", ".jpg", ".jpeg", ".gif", ".webp")
                ) and payload[:4] in (
                    b"\x89PNG", b"GIF8", b"RIFF"
                ) or payload[:2] == b"\xff\xd8"
                collector.skip("unknown_size" if known else "unsupported_format")
                continue
            extension, width, height = info
            if not collector.precheck(width, height):
                continue
            collector.add(
                payload,
                extension=extension,
                width=width,
                height=height,
                position=pos,
                locator={"image_href": image_path, "href": document_path},
            )

    def figure_locator(item, section: DocumentSection) -> dict[str, Any]:
        locator = dict(section.locator.get("epub") or {})
        locator["href"] = item["locator"]["href"]
        locator["image_href"] = item["locator"]["image_href"]
        return {"epub": locator}

    figures = _finish_figures(
        collector, sections, locator_for=figure_locator
    )
    return ParsedDocument(
        format="epub",
        title=title,
        author=author,
        page_count=None,
        chapter_count=len(chapters),
        text=text,
        sections=tuple(sections),
        figures=figures,
        image_skipped=collector.skipped,
        parser={"name": "epub-stdlib", "version": EPUB_PARSER_VERSION},
    )


def parse_document(
    kind: str,
    data: bytes,
    *,
    section_max_chars: int,
    max_images: int,
    image_min_pixels: int,
    max_uncompressed_bytes: int,
) -> ParsedDocument:
    """Parse a whole PDF/EPUB into ordered sections and figures.

    No character cap on the book: every extracted character lands in
    exactly one section (asserted, fail closed). Encrypted/DRM, damaged,
    scanned (no text layer) and zip-bomb inputs raise
    ``ResearchIngestionError``. Pure function: nothing is stored here.
    """
    if section_max_chars < 1000:
        raise ValueError("section_max_chars must be at least 1000")
    if kind == "pdf":
        return _parse_pdf(
            data,
            section_max_chars=section_max_chars,
            max_images=max_images,
            image_min_pixels=image_min_pixels,
        )
    if kind == "epub":
        return _parse_epub(
            data,
            section_max_chars=section_max_chars,
            max_images=max_images,
            image_min_pixels=image_min_pixels,
            max_uncompressed_bytes=max_uncompressed_bytes,
        )
    raise ResearchIngestionError("Unsupported research document format")


def store_document_files(
    *,
    data_dir: str,
    source_id: UUID,
    kind: str,
    data: bytes,
    figures: tuple[DocumentFigure, ...],
) -> tuple[str, list[str]]:
    """Store the original under uploads/<id>/source.<ext> and figures under
    frames/<id>/doc-<n>.<ext> (atomic .part writes). On any error the
    files written so far are removed before the error is raised."""
    if kind not in DOCUMENT_MIME_TYPES:
        raise ResearchIngestionError("Unsupported research document format")
    original_key = (
        Path("uploads") / str(source_id) / f"source.{kind}"
    ).as_posix()
    figure_keys: list[str] = []
    try:
        _write_atomic(resolve_storage_key(data_dir, original_key), data)
        for figure in figures:
            key = (
                Path("frames")
                / str(source_id)
                / f"doc-{figure.figure_index}.{figure.extension}"
            ).as_posix()
            _write_atomic(resolve_storage_key(data_dir, key), figure.data)
            figure_keys.append(key)
    except Exception:
        remove_document_files(data_dir=data_dir, source_id=source_id)
        raise
    return original_key, figure_keys


def remove_document_files(*, data_dir: str, source_id: UUID) -> None:
    for area in ("uploads", "frames"):
        delete_source_workdir(
            data_dir=data_dir, source_id=source_id, area=area
        )


def _write_atomic(target: Path, payload: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    try:
        partial.write_bytes(payload)
        partial.replace(target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise


async def read_uploaded_document(
    *,
    upload: UploadFile,
    max_bytes: int,
) -> bytes:
    """Read an uploaded PDF/EPUB into memory, bounded by ``max_bytes``."""
    buffer = bytearray()
    try:
        while True:
            chunk = await upload.read(1024 * 1024)
            if not chunk:
                break
            buffer.extend(chunk)
            if len(buffer) > max_bytes:
                raise ResearchIngestionError(
                    "Document exceeds the configured upload limit"
                )
    finally:
        await upload.close()
    return bytes(buffer)


def validate_youtube_url(value: str) -> str:
    raw = value.strip()
    if not raw:
        raise ResearchIngestionError(
            "Video URL is required"
        )

    parsed = urlparse(raw)
    if parsed.scheme != "https":
        raise ResearchIngestionError(
            "Only HTTPS YouTube URLs are supported"
        )
    host = (parsed.hostname or "").lower()
    if host not in YOUTUBE_HOSTS:
        raise ResearchIngestionError(
            "Only YouTube URLs are supported in this version"
        )
    if not parsed.path:
        raise ResearchIngestionError(
            "Invalid YouTube URL"
        )
    return raw


def research_root(data_dir: str) -> Path:
    root = Path(data_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    for name in (
        "uploads",
        "downloads",
        "audio",
        "frames",
        "tmp",
    ):
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def resolve_storage_key(
    data_dir: str,
    storage_key: str,
) -> Path:
    root = research_root(data_dir)
    path = (root / storage_key).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ResearchIngestionError(
            "Invalid research storage key"
        ) from exc
    return path


def _extension(
    filename: str | None,
    content_type: str | None,
    *,
    allowed_extensions: set[str],
    kind: str,
) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix in allowed_extensions:
        return suffix

    guessed = mimetypes.guess_extension(
        content_type or ""
    )
    if guessed == ".qt":
        guessed = ".mov"
    if guessed == ".jpe":
        guessed = ".jpg"
    if guessed in allowed_extensions:
        return guessed

    raise ResearchIngestionError(
        f"Unsupported {kind} format"
    )


async def _store_uploaded_media(
    *,
    upload: UploadFile,
    data_dir: str,
    source_id: UUID,
    max_bytes: int,
    allowed_extensions: set[str],
    allowed_mime_types: set[str],
    kind: str,
) -> tuple[str, str, int, str | None]:
    content_type = (
        upload.content_type.split(";", 1)[0].strip().lower()
        if upload.content_type
        else None
    )
    if (
        content_type
        and content_type not in allowed_mime_types
    ):
        raise ResearchIngestionError(
            f"Unsupported {kind} content type"
        )

    extension = _extension(
        upload.filename,
        content_type,
        allowed_extensions=allowed_extensions,
        kind=kind,
    )
    relative = Path("uploads") / str(source_id) / (
        "source" + extension
    )
    target = resolve_storage_key(
        data_dir,
        relative.as_posix(),
    )
    target.parent.mkdir(
        parents=True,
        exist_ok=True,
    )
    partial = target.with_suffix(
        target.suffix + ".part"
    )

    digest = hashlib.sha256()
    size = 0
    try:
        with partial.open("wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    raise ResearchIngestionError(
                        f"{kind.capitalize()} exceeds the configured upload limit"
                    )
                digest.update(chunk)
                handle.write(chunk)
        partial.replace(target)
    except Exception:
        partial.unlink(missing_ok=True)
        if target.exists():
            target.unlink(missing_ok=True)
        raise
    finally:
        await upload.close()

    return (
        relative.as_posix(),
        digest.hexdigest(),
        size,
        content_type,
    )


async def store_uploaded_video(
    *,
    upload: UploadFile,
    data_dir: str,
    source_id: UUID,
    max_bytes: int,
) -> StoredVideo:
    storage_key, digest, size, content_type = (
        await _store_uploaded_media(
            upload=upload,
            data_dir=data_dir,
            source_id=source_id,
            max_bytes=max_bytes,
            allowed_extensions=ALLOWED_VIDEO_EXTENSIONS,
            allowed_mime_types=ALLOWED_VIDEO_MIME_TYPES,
            kind="video",
        )
    )
    return StoredVideo(
        storage_key=storage_key,
        content_sha256=digest,
        size_bytes=size,
        mime_type=content_type,
    )


async def store_uploaded_image(
    *,
    upload: UploadFile,
    data_dir: str,
    source_id: UUID,
    max_bytes: int,
) -> StoredImage:
    storage_key, digest, size, content_type = (
        await _store_uploaded_media(
            upload=upload,
            data_dir=data_dir,
            source_id=source_id,
            max_bytes=max_bytes,
            allowed_extensions=ALLOWED_IMAGE_EXTENSIONS,
            allowed_mime_types=ALLOWED_IMAGE_MIME_TYPES,
            kind="image",
        )
    )
    return StoredImage(
        storage_key=storage_key,
        content_sha256=digest,
        size_bytes=size,
        mime_type=content_type,
    )


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def download_youtube_video(
    *,
    source_url: str,
    data_dir: str,
    source_id: UUID,
    max_bytes: int,
) -> StoredVideo:
    url = validate_youtube_url(source_url)
    try:
        from yt_dlp import YoutubeDL
    except ImportError as exc:
        raise ResearchIngestionError(
            "yt-dlp is not installed"
        ) from exc

    root = research_root(data_dir)
    relative_dir = Path("downloads") / str(source_id)
    target_dir = resolve_storage_key(
        data_dir,
        relative_dir.as_posix(),
    )
    target_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    options: dict[str, Any] = {
        "outtmpl": str(
            target_dir / "source.%(ext)s"
        ),
        "format": (
            "bestvideo[height<=1080]+bestaudio/"
            "best[height<=1080]/best"
        ),
        "merge_output_format": "mp4",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "continuedl": True,
        "retries": 3,
        "fragment_retries": 3,
        "socket_timeout": 30,
        "max_filesize": max_bytes,
    }

    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(
                url,
                download=True,
            )
    except Exception as exc:
        raise ResearchIngestionError(
            f"YouTube download failed: {exc}"
        ) from exc

    candidates = [
        path
        for path in target_dir.glob("source.*")
        if path.is_file()
        and not path.name.endswith(
            (".part", ".ytdl", ".json")
        )
    ]
    if not candidates:
        raise ResearchIngestionError(
            "YouTube download produced no video file"
        )

    path = max(
        candidates,
        key=lambda item: item.stat().st_size,
    )
    if path.stat().st_size > max_bytes:
        shutil.rmtree(
            target_dir,
            ignore_errors=True,
        )
        raise ResearchIngestionError(
            "Video exceeds the configured upload limit"
        )

    storage_key = path.relative_to(root).as_posix()
    mime_type, _ = mimetypes.guess_type(path.name)

    title = None
    duration = None
    if isinstance(info, dict):
        if info.get("title"):
            title = str(info["title"])[:500]
        if info.get("duration") is not None:
            try:
                duration = float(info["duration"])
            except (TypeError, ValueError):
                duration = None

    return StoredVideo(
        storage_key=storage_key,
        content_sha256=_sha256_file(path),
        size_bytes=path.stat().st_size,
        mime_type=mime_type,
        title=title,
        duration_seconds=duration,
    )


def delete_stored_source(
    *,
    data_dir: str,
    storage_key: str,
) -> None:
    path = resolve_storage_key(
        data_dir,
        storage_key,
    )
    root = research_root(data_dir)
    if path.exists():
        path.unlink()

    parent = path.parent
    if parent != root:
        try:
            parent.relative_to(root)
        except ValueError as exc:
            raise ResearchIngestionError(
                "Refusing to clean outside research storage"
            ) from exc
        shutil.rmtree(
            parent,
            ignore_errors=True,
        )


def delete_source_workdir(
    *,
    data_dir: str,
    source_id: UUID,
    area: str,
) -> None:
    if area not in {"uploads", "downloads", "audio", "frames", "tmp"}:
        raise ResearchIngestionError(
            "Invalid research storage area"
        )
    path = resolve_storage_key(
        data_dir,
        (Path(area) / str(source_id)).as_posix(),
    )
    shutil.rmtree(
        path,
        ignore_errors=True,
    )
