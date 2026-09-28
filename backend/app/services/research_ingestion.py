from __future__ import annotations

import hashlib
import mimetypes
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import UUID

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
) -> str:
    suffix = Path(filename or "").suffix.lower()
    if suffix in ALLOWED_VIDEO_EXTENSIONS:
        return suffix

    guessed = mimetypes.guess_extension(
        content_type or ""
    )
    if guessed == ".qt":
        guessed = ".mov"
    if guessed in ALLOWED_VIDEO_EXTENSIONS:
        return guessed

    raise ResearchIngestionError(
        "Unsupported video format"
    )


async def store_uploaded_video(
    *,
    upload: UploadFile,
    data_dir: str,
    source_id: UUID,
    max_bytes: int,
) -> StoredVideo:
    content_type = (
        upload.content_type.lower()
        if upload.content_type
        else None
    )
    if (
        content_type
        and content_type not in ALLOWED_VIDEO_MIME_TYPES
    ):
        raise ResearchIngestionError(
            "Unsupported video content type"
        )

    extension = _extension(
        upload.filename,
        content_type,
    )
    root = research_root(data_dir)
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
                        "Video exceeds the configured upload limit"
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

    return StoredVideo(
        storage_key=relative.as_posix(),
        content_sha256=digest.hexdigest(),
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
