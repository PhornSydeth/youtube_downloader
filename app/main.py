import asyncio
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from yt_dlp import YoutubeDL
from yt_dlp.utils import DownloadError


app = FastAPI(title="YouTube Downloader API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


FRONTEND_DIR = Path(__file__).resolve().parents[2] / "front-end"
DOWNLOAD_DIR = Path(tempfile.gettempdir()) / "yt_downloader_files"
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)
JOBS: Dict[str, Dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


def _is_valid_http_url(url: str) -> bool:
    return bool(re.match(r"^https?://", url.strip()))


def _extract_info(url: str) -> Dict[str, Any]:
    ydl_opts = {
        "quiet": True,
        "noplaylist": True,
        "skip_download": True,
    }
    with YoutubeDL(ydl_opts) as ydl:
        return ydl.extract_info(url, download=False)


def _safe_filename(name: str) -> str:
    safe = re.sub(r"[\\/:*?\"<>|]+", "_", name).strip()
    return safe[:120] if safe else "video"


def _prepare_formats(info: Dict[str, Any]) -> List[Dict[str, Any]]:
    formats: List[Dict[str, Any]] = []
    for fmt in info.get("formats", []):
        if fmt.get("vcodec") == "none":
            continue
        # Keep MP4 video choices for best browser/player compatibility.
        if fmt.get("ext") != "mp4":
            continue

        filesize = fmt.get("filesize") or fmt.get("filesize_approx")
        format_note = fmt.get("format_note") or ""
        ext = fmt.get("ext") or "mp4"
        width = fmt.get("width")
        height = fmt.get("height")
        fps = fmt.get("fps")
        format_id = fmt.get("format_id")

        if not format_id:
            continue

        quality = f"{height}p" if height else "unknown"
        label = f"{quality} ({ext})"
        if fps:
            label += f" {fps}fps"
        if format_note:
            label += f" - {format_note}"

        formats.append(
            {
                "format_id": format_id,
                "ext": ext,
                "quality": quality,
                "height": height or 0,
                "fps": fps or 0,
                "filesize": filesize,
                "label": label,
            }
        )

    formats.sort(key=lambda item: (item["height"], item["fps"]), reverse=True)
    return formats


def _set_job_state(job_id: str, **updates: Any) -> None:
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(updates)


def _resolve_video_format(format_id: Optional[str]) -> str:
    if not format_id or format_id == "best":
        return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/bestvideo+bestaudio/best"
    # Most quality-specific IDs are video-only, so always attach compatible audio.
    return f"{format_id}+bestaudio[ext=m4a]/{format_id}+bestaudio/{format_id}/best[ext=mp4]/best"


def _download_video(
    url: str,
    format_id: Optional[str],
    title: str,
    mode: str,
    progress_callback: Optional[Any] = None,
) -> Path:
    is_audio = mode == "audio"
    selected_format = "bestaudio/best" if is_audio else _resolve_video_format(format_id)
    output_template = str(DOWNLOAD_DIR / f"{_safe_filename(title)}.%(ext)s")

    def _hook(progress_data: Dict[str, Any]) -> None:
        if progress_data.get("status") == "downloading":
            downloaded = progress_data.get("downloaded_bytes", 0)
            total = progress_data.get("total_bytes") or progress_data.get("total_bytes_estimate") or 0
            percent = int((downloaded / total) * 100) if total else 0
            if progress_callback:
                progress_callback(min(max(percent, 0), 99), "Downloading media...")
        elif progress_data.get("status") == "finished":
            if progress_callback:
                progress_callback(99, "Finalizing file...")

    ydl_opts = {
        "format": selected_format,
        "outtmpl": output_template,
        "noplaylist": True,
        "quiet": True,
        "progress_hooks": [_hook],
    }
    if is_audio:
        ydl_opts["postprocessors"] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }
        ]
    else:
        ydl_opts["merge_output_format"] = "mp4"
        ydl_opts["postprocessor_args"] = [
            "-movflags",
            "+faststart",
        ]

    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)
        downloaded_path = Path(ydl.prepare_filename(info))

    # If yt-dlp post-processes media, extension can differ from prepared filename.
    if downloaded_path.exists():
        return downloaded_path

    expected_ext = ".mp3" if is_audio else ".mp4"
    processed_file = downloaded_path.with_suffix(expected_ext)
    if processed_file.exists():
        return processed_file

    raise FileNotFoundError("Downloaded file was not found after processing.")


@app.get("/api/health")
async def health() -> Dict[str, str]:
    return {"status": "ok"}


@app.get("/api/video-info")
async def video_info(url: str = Query(..., description="YouTube video URL")) -> Dict[str, Any]:
    if not _is_valid_http_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL. Must start with http:// or https://")

    try:
        info = await asyncio.to_thread(_extract_info, url)
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=f"Could not fetch video info: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc

    formats = _prepare_formats(info)
    return {
        "title": info.get("title", "Unknown title"),
        "thumbnail": info.get("thumbnail"),
        "duration": info.get("duration"),
        "uploader": info.get("uploader"),
        "formats": formats,
        "best_format_id": formats[0]["format_id"] if formats else "best",
    }


@app.get("/api/download")
async def download_video(
    background_tasks: BackgroundTasks,
    url: str = Query(..., description="YouTube video URL"),
    format_id: str = Query("best", description="yt-dlp format_id or 'best'"),
    mode: str = Query("video", description="download mode: video or audio"),
) -> FileResponse:
    if not _is_valid_http_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL. Must start with http:// or https://")
    if mode not in {"video", "audio"}:
        raise HTTPException(status_code=400, detail="Invalid mode. Use 'video' or 'audio'.")

    try:
        info = await asyncio.to_thread(_extract_info, url)
        downloaded_file = await asyncio.to_thread(_download_video, url, format_id, info.get("title", "video"), mode)
    except DownloadError as exc:
        raise HTTPException(status_code=400, detail=f"Download failed: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Unexpected error: {exc}") from exc

    background_tasks.add_task(os.remove, downloaded_file)
    filename = downloaded_file.name
    return FileResponse(path=downloaded_file, media_type="application/octet-stream", filename=filename)


def _run_download_job(job_id: str, url: str, format_id: str, mode: str) -> None:
    try:
        _set_job_state(job_id, status="running", progress=1, message="Fetching video info...")
        info = _extract_info(url)
        _set_job_state(job_id, title=info.get("title", "video"))

        def _progress_update(percent: int, message: str) -> None:
            _set_job_state(job_id, progress=percent, message=message, status="running")

        downloaded_file = _download_video(
            url=url,
            format_id=format_id,
            title=info.get("title", "video"),
            mode=mode,
            progress_callback=_progress_update,
        )
        _set_job_state(
            job_id,
            status="completed",
            progress=100,
            message="Download complete.",
            file_path=str(downloaded_file),
            filename=downloaded_file.name,
        )
    except DownloadError as exc:
        _set_job_state(job_id, status="error", error=f"Download failed: {exc}", message="Download failed.")
    except Exception as exc:
        _set_job_state(job_id, status="error", error=f"Unexpected error: {exc}", message="Download failed.")


@app.post("/api/download-jobs")
async def create_download_job(
    url: str = Query(..., description="YouTube video URL"),
    format_id: str = Query("best", description="yt-dlp format_id or 'best'"),
    mode: str = Query("video", description="download mode: video or audio"),
) -> Dict[str, Any]:
    if not _is_valid_http_url(url):
        raise HTTPException(status_code=400, detail="Invalid URL. Must start with http:// or https://")
    if mode not in {"video", "audio"}:
        raise HTTPException(status_code=400, detail="Invalid mode. Use 'video' or 'audio'.")

    job_id = uuid.uuid4().hex
    with JOBS_LOCK:
        JOBS[job_id] = {
            "job_id": job_id,
            "status": "queued",
            "progress": 0,
            "message": "Queued...",
            "error": None,
            "mode": mode,
            "file_path": None,
            "filename": None,
        }

    worker = threading.Thread(target=_run_download_job, args=(job_id, url, format_id, mode), daemon=True)
    worker.start()

    return {"job_id": job_id}


@app.get("/api/download-jobs/{job_id}")
async def get_download_job(job_id: str) -> Dict[str, Any]:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        return {
            "job_id": job["job_id"],
            "status": job["status"],
            "progress": job["progress"],
            "message": job["message"],
            "error": job["error"],
            "download_url": f"/api/download-jobs/{job_id}/file" if job["status"] == "completed" else None,
            "filename": job["filename"],
        }


@app.get("/api/download-jobs/{job_id}/file")
async def download_job_file(job_id: str, background_tasks: BackgroundTasks) -> FileResponse:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job not found.")
        if job["status"] != "completed" or not job["file_path"]:
            raise HTTPException(status_code=400, detail="Download is not ready yet.")
        file_path = Path(job["file_path"])
        filename = job.get("filename") or file_path.name

    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Downloaded file no longer exists.")

    def _cleanup(path: Path, done_job_id: str) -> None:
        try:
            if path.exists():
                os.remove(path)
        finally:
            with JOBS_LOCK:
                JOBS.pop(done_job_id, None)

    background_tasks.add_task(_cleanup, file_path, job_id)
    return FileResponse(path=file_path, media_type="application/octet-stream", filename=filename)


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
