from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
import os
from pathlib import Path
from dotenv import load_dotenv
import yt_dlp
import logging

# Load environment variables
load_dotenv()

# Configuration
BASE_DIR = Path(__file__).resolve().parent
DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", str(BASE_DIR / "downloads"))
BACKEND_HOST = os.getenv("BACKEND_HOST", "127.0.0.1")
BACKEND_PORT = int(os.getenv("BACKEND_PORT", 8000))
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO")
MAX_DOWNLOAD_SIZE = int(os.getenv("MAX_DOWNLOAD_SIZE", 5000))

# Setup logging
logging.basicConfig(level=LOG_LEVEL)
logger = logging.getLogger(__name__)

# Create downloads directory
Path(DOWNLOAD_DIR).mkdir(exist_ok=True)

app = FastAPI(
    title="Universal Video Downloader API",
    description="Download videos from any social media platform",
    version="1.0.0"
)

class DownloadRequest(BaseModel):
    url: str
    quality: str = "best"  # best, high, medium, low
    type: str = "video"    # video or mp3


# Remove DownloadResponse, use direct file response for /download

@app.get("/")
async def root():
    return {
        "message": "Universal Video Downloader API",
        "endpoints": {
            "POST /download": "Download video from URL",
            "GET /formats/{url}": "Get available formats for a URL",
            "GET /health": "Health check"
        }
    }

@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "video-downloader"}


from fastapi import Request, Response
from fastapi.responses import StreamingResponse
import mimetypes

@app.post("/download")
async def download_video(request: Request):
    """
    Download video or mp3 and return the file directly.
    """
    try:
        data = await request.json()
        url = data.get("url")
        quality = data.get("quality", "best")
        file_type = data.get("type", "video")
        cookies = data.get("cookies")  # Optional, for private videos
        if not url:
            raise HTTPException(status_code=400, detail="URL is required")
        logger.info(f"Processing download request for URL: {url} as {file_type}")
        quality_map = {
            "best": "bestvideo+bestaudio/best",
            "high": "bestvideo[ext=mp4][height<=1080]+bestaudio/best[ext=mp4]/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
            "medium": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
            "low": "bestvideo[height<=360]+bestaudio/best[height<=360]/best"
        }
        if file_type == "mp3":
            format_option = "bestaudio/best"
        else:
            format_option = quality_map.get(quality, "bestvideo+bestaudio/best")

        ydl_opts = {
            'outtmpl': os.path.join(DOWNLOAD_DIR, '%(title)s.%(ext)s'),
            'format': format_option,
            'quiet': False,
            'no_warnings': False,
        }
        if file_type == "video":
            ydl_opts['merge_output_format'] = 'mp4'
        if file_type == "mp3":
            ydl_opts['postprocessors'] = [{
                'key': 'FFmpegExtractAudio',
                'preferredcodec': 'mp3',
                'preferredquality': '192',
            }]
        if cookies:
            # Accept cookies as a string (Netscape format or header string)
            # Write to a temp file if it's a Netscape cookie file, else use cookiesfromstring
            import tempfile
            import shutil
            if cookies.strip().startswith("# Netscape HTTP Cookie File"):
                # Write to temp file
                with tempfile.NamedTemporaryFile(delete=False, mode="w", encoding="utf-8") as f:
                    f.write(cookies)
                    cookies_file = f.name
                ydl_opts['cookiefile'] = cookies_file
            else:
                ydl_opts['cookiesfromstring'] = cookies
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                if file_type == "mp3":
                    base = os.path.splitext(ydl.prepare_filename(info))[0]
                    file_path = base + ".mp3"
                    mime = "audio/mpeg"
                else:
                    file_path = ydl.prepare_filename(info)
                    mime, _ = mimetypes.guess_type(file_path)
                    if not mime:
                        mime = "video/mp4"
        except Exception as e:
            # If format error, retry with 'best' format
            err_msg = str(e)
            if (
                'Requested format is not available' in err_msg or
                'requested format not available' in err_msg
            ):
                # Retry with a more flexible format selector.
                ydl_opts['format'] = 'bestvideo+bestaudio/best'
                if file_type == "video":
                    ydl_opts['merge_output_format'] = 'mp4'
                try:
                    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                        info = ydl.extract_info(url, download=True)
                        if file_type == "mp3":
                            base = os.path.splitext(ydl.prepare_filename(info))[0]
                            file_path = base + ".mp3"
                            mime = "audio/mpeg"
                        else:
                            file_path = ydl.prepare_filename(info)
                            mime, _ = mimetypes.guess_type(file_path)
                            if not mime:
                                mime = "video/mp4"
                except Exception as e2:
                    logger.warning(f"Flexible fallback failed: {str(e2)}")
                    # Final fallback to plain best format if the flexible selector still fails.
                    ydl_opts['format'] = 'best'
                    try:
                        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                            info = ydl.extract_info(url, download=True)
                            if file_type == "mp3":
                                base = os.path.splitext(ydl.prepare_filename(info))[0]
                                file_path = base + ".mp3"
                                mime = "audio/mpeg"
                            else:
                                file_path = ydl.prepare_filename(info)
                                mime, _ = mimetypes.guess_type(file_path)
                                if not mime:
                                    mime = "video/mp4"
                    except Exception as e3:
                        logger.error(f"Download error (final fallback): {str(e3)}")
                        raise HTTPException(status_code=400, detail=f"{err_msg} | Fallback failed: {str(e2)} | Final fallback failed: {str(e3)}")
            elif 'Unsupported URL' in err_msg or 'unsupported url' in err_msg:
                logger.error(f"Download error: {err_msg}")
                raise HTTPException(
                    status_code=400,
                    detail="This site or URL is not supported for download. Please try a different platform or check yt-dlp supported sites."
                )
            else:
                logger.error(f"Download error: {err_msg}")
                raise HTTPException(status_code=400, detail=err_msg)
        if cookies and 'cookiefile' in ydl_opts:
            # Clean up temp cookie file
            try:
                os.remove(ydl_opts['cookiefile'])
            except Exception:
                pass
        if not os.path.exists(file_path):
            raise HTTPException(status_code=404, detail="File not found after download")
        def iterfile():
            with open(file_path, mode="rb") as file_like:
                yield from file_like
        import urllib.parse
        filename = os.path.basename(file_path)
        # Use RFC 5987 encoding for non-ASCII filenames
        quoted_filename = urllib.parse.quote(filename)
        headers = {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quoted_filename}"
        }
        return StreamingResponse(iterfile(), media_type=mime, headers=headers)
    except Exception as e:
        logger.error(f"Download error: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/formats/{url}")
async def get_formats(url: str):
    """
    Get available formats for a URL
    """
    try:
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
        }
        
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            
        formats = []
        for fmt in info.get('formats', []):
            if fmt.get('format_id'):
                formats.append({
                    'format_id': fmt.get('format_id'),
                    'ext': fmt.get('ext'),
                    'resolution': fmt.get('format', '').split()[0] if fmt.get('format') else 'unknown',
                    'filesize': fmt.get('filesize')
                })
        
        return {
            "title": info.get('title'),
            "duration": info.get('duration'),
            "uploader": info.get('uploader'),
            "thumbnail": info.get('thumbnail'),
            "formats": formats
        }
    
    except Exception as e:
        logger.error(f"Format extraction error: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        app,
        host=BACKEND_HOST,
        port=BACKEND_PORT,
        log_level=LOG_LEVEL.lower()
    )
