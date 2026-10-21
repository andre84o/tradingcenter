from __future__ import annotations

import hashlib
import io
import mimetypes
import re
import posixpath
import shutil
import zipfile
from dataclasses import dataclass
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


def _epub_spine_paths(
    archive: zipfile.ZipFile,
    read_entry,
) -> list[str]:
    """Spine-ordered content documents, or [] when the OPF is unusable."""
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
    except Exception:
        return []
    base = posixpath.dirname(rootfile)
    manifest: dict[str, str] = {}
    for element in opf.iter():
        if _xml_local(element.tag) == "item":
            item_id = element.get("id")
            href = element.get("href")
            if item_id and href:
                manifest[item_id] = posixpath.normpath(
                    posixpath.join(base, unquote(href))
                )
    names = set(archive.namelist())
    paths: list[str] = []
    for element in opf.iter():
        if _xml_local(element.tag) == "itemref":
            path = manifest.get(element.get("idref") or "")
            if path and path in names and path not in paths:
                paths.append(path)
    return paths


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
    if not data:
        raise ResearchIngestionError("EPUB file is empty")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ResearchIngestionError(
            "EPUB could not be read; the file may be damaged"
        ) from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > EPUB_MAX_ENTRIES:
            raise ResearchIngestionError(
                "EPUB has too many entries to be processed safely"
            )
        budget = {"remaining": max_uncompressed_bytes}

        def read_entry(name: str) -> bytes:
            # Never trust the declared size; read at most the remaining
            # uncompressed budget plus one byte.
            with archive.open(name) as handle:
                payload = handle.read(budget["remaining"] + 1)
            if len(payload) > budget["remaining"]:
                raise ResearchIngestionError(
                    "EPUB expands beyond the configured size limit"
                )
            budget["remaining"] -= len(payload)
            return payload

        try:
            names = set(archive.namelist())
            if "META-INF/encryption.xml" in names:
                encryption = ElementTree.fromstring(
                    read_entry("META-INF/encryption.xml")
                )
                for element in encryption.iter():
                    if _xml_local(element.tag) != "CipherReference":
                        continue
                    uri = unquote(element.get("URI") or "").lower()
                    if not uri.endswith(EPUB_FONT_SUFFIXES):
                        raise ResearchIngestionError(
                            "EPUB is DRM-protected or encrypted; "
                            "upload a DRM-free EPUB"
                        )
            if "META-INF/rights.xml" in names:
                raise ResearchIngestionError(
                    "EPUB is DRM-protected or encrypted; "
                    "upload a DRM-free EPUB"
                )

            paths = _epub_spine_paths(archive, read_entry)
            if not paths:
                paths = sorted(
                    name
                    for name in names
                    if name.lower().endswith(EPUB_TEXT_SUFFIXES)
                )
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
