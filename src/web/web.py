import asyncio
from datetime import datetime
import random
import re
import json
import os
import shutil
import traceback
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from pydantic import BaseModel
from fastapi import BackgroundTasks, Body, FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.core.audio.audio import audiobook
from src.core.audio.audio_inspection import inspect_audio
from src.core.sources.source import is_supported
from src.core.sources.text import text_factory
from src.web.job_store import (
    claim_next_queued, create_job, delete_job, delete_stale_running, get_all_jobs,
    get_job, init_db, reconcile_on_startup, request_cancellation, update_job,
    update_job_title_if_missing)
from src.core.errors import ConversionCancelled
from src.core.sources.source_info import get_resource_metadata, is_url
from src.core.config import (
    AUDIOBOOK_OUTPUT_PATH, PODCAST_OUTPUT_PATH, TTS_CONFIG_FILE, TTS_MODEL,
    resolve_intro)
from src.core.logger import logger
from src.core.naming import safe_filename
from src.core.audio.voice import deterministic_voice, resolve_voice, select_voice

DOWNLOADS_DIR = Path("downloads")
DOWNLOADS_DIR.mkdir(exist_ok=True)

UPLOADS_DIR = Path("uploads")
UPLOADS_DIR.mkdir(exist_ok=True)


# The library the dashboard's "Ready" section mirrors: the same folders the CLI and the
# RSS front-end write to, so web-generated audio shows up next to everything else.
def library_roots() -> dict[str, Path]:
    """Named library roots, read at call time so tests can repoint them."""
    return {"podcasts": Path(PODCAST_OUTPUT_PATH), "audiobooks": Path(AUDIOBOOK_OUTPUT_PATH)}


# Files that live in a library folder but aren't playable content.
_AUDIO_SUFFIXES = {".mp3", ".m4a", ".m4b", ".flac", ".wav", ".opus", ".ogg"}
_COVER_MEDIA_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
}


# ---------------------------------------------------------------------------
# Config registry
# ---------------------------------------------------------------------------

_CONFIG_FILE = TTS_CONFIG_FILE

def _resolve_voice(voice_name: str, target: str = "") -> tuple[Optional[Path], Optional[str]]:
    """Return (ref_audio_path, ref_text) for a named voice, or (None, None).

    An empty/unset ``voice_name`` (the frontend's "Random" option) is resolved
    to a voice picked deterministically from ``target`` (the element being
    converted), so the same input always keeps the same voice instead of a
    fresh random pick on every run.
    """
    name = voice_name or deterministic_voice(target)
    if not name:
        return None, None
    try:
        return resolve_voice(name)
    except KeyError:
        return None, None


def _resolve_voice_for_text(
        voice_name: str, text: str,
) -> tuple[Optional[Path], Optional[str]]:
    """Resolve an explicit voice or auto-pick one matching extracted prose."""
    name = select_voice(explicit=voice_name or None, text=text, fallback=None)
    if not name:
        return None, None
    return resolve_voice(name)


app = FastAPI()


@app.middleware("http")
async def disable_dashboard_caching(request, call_next):
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.endswith((".html", ".js", ".css", ".mjs")):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
        response.headers["Pragma"] = "no-cache"
        response.headers["Expires"] = "0"
    return response


_GENERATION_LOCK = threading.Lock()
_JOBS_DB_PATH = Path(os.environ.get("TALK_JOBS_DB") or DOWNLOADS_DIR / "jobs.db")


def _init_job_db() -> None:
    """Create the jobs table, preserving existing rows so finished conversions
    stay downloadable after a server restart."""
    init_db(_JOBS_DB_PATH)
    _reconcile_jobs_on_startup()


def _reconcile_jobs_on_startup() -> None:
    """Re-align persisted job state with reality after a restart.

    Jobs marked ``running`` lost their worker thread, so they go back to the queue
    and are converted again from scratch. Pending stops become ``cancelled`` and
    stay removable, never requeued. Jobs marked ``done`` whose audio file no longer
    exists are dropped, as are ``error`` jobs.
    """
    requeued, failed, dropped = reconcile_on_startup(_upload_source_missing)

    for job_id in dropped + failed:
        work_dir = DOWNLOADS_DIR / f"job-{job_id}"
        if work_dir.is_dir():
            shutil.rmtree(work_dir, ignore_errors=True)
    for job_id in dropped:
        _delete_upload_dir(job_id)

    if requeued or failed or dropped:
        logger.info(
            f"Job DB startup reconcile: {len(requeued)} re-queued, "
            f"{len(failed)} failed, {len(dropped)} dropped (failed or file missing)"
        )


def _upload_source_missing(element: Optional[str]) -> bool:
    """True when a job's source is a browser upload that no longer exists on disk."""
    if not element:
        return True
    path = Path(element)
    try:
        is_upload = path.is_relative_to(UPLOADS_DIR)
    except ValueError:
        return False
    return is_upload and not path.exists()


def _delete_upload_dir(job_id: str) -> None:
    """Remove the uploads/<job_id> directory holding a browser-uploaded book."""
    upload_dir = UPLOADS_DIR / job_id
    if upload_dir.is_dir():
        shutil.rmtree(upload_dir, ignore_errors=True)


def _delete_orphan_uploads(max_age_s: float) -> int:
    """Drop upload directories older than ``max_age_s`` whose job no longer exists."""
    cutoff = time.time() - max_age_s
    removed = 0
    for upload_dir in UPLOADS_DIR.iterdir() if UPLOADS_DIR.is_dir() else []:
        if not upload_dir.is_dir():
            continue
        try:
            if upload_dir.stat().st_mtime > cutoff:
                continue
        except OSError:
            continue
        if get_job(upload_dir.name) is not None:
            continue
        shutil.rmtree(upload_dir, ignore_errors=True)
        removed += 1
    return removed


def _delete_expired_running_jobs(max_age_s: float) -> int:
    """Request cooperative stops for stale workers, retaining their rows/uploads
    until the worker acknowledges cancellation at a safe batch boundary."""
    expired = delete_stale_running(max_age_s)
    return len(expired)


class _ConvertJobStore:
    """Compatibility shim for tests that inspect conversion job state."""

    def get(self, job_id: str, default: Any = None) -> Any:
        job = get_job(job_id)
        return default if job is None else job

    def pop(self, job_id: str, default: Any = None) -> Any:
        job = get_job(job_id)
        if job is None:
            return default
        if not delete_job(job_id):
            return default
        return job


_init_job_db()
_convert_jobs = _ConvertJobStore()

# Clean up expired jobs periodically.
def _cleanup_expired(max_age_s=1800):
    while True:
        time.sleep(60)

        stopping_jobs = _delete_expired_running_jobs(3600)
        removed_uploads = _delete_orphan_uploads(3600)
        logger.debug(
            f"Cleanup: stopping {stopping_jobs} jobs, removed {removed_uploads} orphan uploads"
        )

# Start background cleanup loop (every 60s).
_cleanup_thread = threading.Thread(target=_cleanup_expired, daemon=True)
_cleanup_thread.start()


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/config")
async def get_config():
    config = yaml.safe_load(_CONFIG_FILE.read_text()) or {}
    return {
        "voices": {
            name: {"display": voice["display"]}
            for name, voice in (config.get("voices") or {}).items()
        },
        "clips": dict.fromkeys(config.get("clips") or {}),
    }


@app.get("/public-url")
async def get_public_url():
    """Base URL used for shareable links; set TALK_PUBLIC_URL (e.g. https://talk.example.org).
    Empty means the frontend falls back to the address the browser used."""
    return {"url": (os.environ.get("TALK_PUBLIC_URL") or "").strip().rstrip("/")}


@app.get("/download")
async def download_audio(element: str, voice: str):
    try:
        text, metadata = text_factory(element)
        ref_audio, ref_text = _resolve_voice_for_text(voice, text)

        def _run_audiobook():
            with _GENERATION_LOCK:
                return audiobook(
                    text=text,
                    model_name=TTS_MODEL,
                    ref_audio=ref_audio,
                    ref_text=ref_text,
                    output_dir=str(DOWNLOADS_DIR),
                    metadata=metadata,
                    audio_format="mp3",
                )

        output_path = await asyncio.to_thread(_run_audiobook)

        return FileResponse(
            path=str(output_path),
            media_type="audio/mpeg",
            filename=output_path.name,
        )
    except Exception as e:
        tb = traceback.format_exc()
        logger.error(
            f"Error generating audiobook for download (element={element}):\n{tb}"
        )
        raise HTTPException(status_code=500, detail=f"Generation failed: {e}")


# ---------------------------------------------------------------------------
# Progress-reporting conversion flow (used by the "Convert" button)
# ---------------------------------------------------------------------------

def _detect_kind(element: str) -> str:
    """Directory or .epub/.pdf file -> multi-file audiobook; else a single-mp3 article."""
    return str(get_resource_metadata(element).kind)


def _prefetch_job_title(job_id: str, element: str) -> None:
    try:
        update_job_title_if_missing(job_id, get_resource_metadata(element).title)
    except Exception as e:
        logger.warning(f"Could not prefetch title for job {job_id}: {e}")


def _safe_filename(name: str, fallback: str) -> str:
    """Strip path separators and other unsafe characters from a filename.

    Never trust a client-supplied name: only the final component is kept and
    leading dots are dropped so an upload can't escape its target directory.
    """
    base = Path(name or "").name
    cleaned = "".join(c for c in base if c not in '/\\:*?"<>|').strip().lstrip(".")
    return cleaned or fallback


def _zip_directory(src_dir: Path, zip_stem: str) -> Path:
    """Zip the contents of ``src_dir`` into ``downloads/<zip_stem>.zip``."""
    safe_stem = _safe_filename(zip_stem, "audiobook")
    archive_base = DOWNLOADS_DIR / safe_stem
    archive_path = shutil.make_archive(str(archive_base), "zip", root_dir=str(src_dir))
    return Path(archive_path)


def _zip_is_fresh(zip_path: Path, folder: Path) -> bool:
    """True when ``zip_path`` is newer than every file currently in ``folder``."""
    if not zip_path.is_file():
        return False
    zip_mtime = zip_path.stat().st_mtime
    return all(
        p.stat().st_mtime <= zip_mtime
        for p in folder.rglob("*") if p.is_file()
    )


def _zip_for_folder(folder: Path) -> Path:
    """Return a cached zip of ``folder``, rebuilding it only when stale.

    Audiobooks are stored as folders in the library; the zip is built once (eagerly at
    the end of a conversion job, or on the first download of a CLI-generated folder) and
    then served straight from ``downloads/`` so the user never waits for it.
    """
    zip_path = DOWNLOADS_DIR / f"{_safe_filename(folder.name, 'audiobook')}.zip"
    if _zip_is_fresh(zip_path, folder):
        return zip_path
    return _zip_directory(folder, folder.name)


def _podcast_show(metadata) -> str:
    """Folder name for an article's show, matching cli.py and rss.py.

    Audiobookshelf podcast libraries only scan items that live in their own sub-folder,
    so every episode is grouped under a per-show (site) folder.
    """
    return safe_filename(
        getattr(metadata, "album_artist", None) or getattr(metadata, "album", None)
        or getattr(metadata, "publisher", None) or "Podcast")


def _job_should_cancel(job_id: str) -> bool:
    # Some callers/tests generate without a persisted job. Only an explicit
    # persisted request stops work; absence alone is not a cancellation signal.
    return (get_job(job_id) or {}).get("status") in {"cancelling", "cancelled"}


def _check_job_cancelled(job_id: str) -> None:
    if _job_should_cancel(job_id):
        raise ConversionCancelled("Conversion cancelled")


def _generate_article(job_id: str, element: str, model: str, voice: str,
                      intros: Optional[list[str]] = None) -> tuple[Path, str]:
    _check_job_cancelled(job_id)
    text, metadata = text_factory(element)
    update_job(job_id, title=metadata.title or element)
    ref_audio, ref_text = _resolve_voice_for_text(voice, text)

    # URL-sourced text is an episode (output/podcasts/<show>); anything else is treated
    # as a one-off book (output/audiobooks), exactly like the CLI does.
    is_episode = bool(getattr(metadata, "url", None))
    if is_episode:
        output_dir = Path(PODCAST_OUTPUT_PATH) / _podcast_show(metadata)
    else:
        output_dir = Path(AUDIOBOOK_OUTPUT_PATH)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Musical intro (entradilla): only for episodes. Defaults to a random configured
    # clip (CLI/RSS behaviour); an explicit "none" disables it and several clips pick
    # one at random. Log and skip on failure instead of aborting the whole job.
    intro_clip = None
    if is_episode:
        names = [n for n in (intros or []) if n and n.strip()]
        lowered = {n.lower() for n in names}
        if "none" in lowered:
            spec = False
        else:
            spec = random.choice(names) if names else None
        try:
            intro_clip = resolve_intro(spec)
        except (KeyError, FileNotFoundError) as err:
            logger.error(f"⚠️  Intro disabled: {err}")

    def on_progress(progress: dict):
        update_job(job_id, progress=progress)

    with _GENERATION_LOCK:
        _check_job_cancelled(job_id)
        output_path = audiobook(
            text=text,
            model_name=model,
            ref_audio=ref_audio,
            ref_text=ref_text,
            output_dir=str(output_dir),
            metadata=metadata,
            audio_format="mp3",
            progress_callback=on_progress,
            intro_clip=intro_clip,
            intro_title=metadata.title,
            should_cancel=lambda: _job_should_cancel(job_id),
        )
    return Path(output_path), Path(output_path).name


def _generate_audiobook(job_id: str, element: str, model: str, voice: str,
                        random_voice_per_chapter: bool = False,
                        book_intros: bool = False,
                        voices: Optional[list[str]] = None,
                        intros: Optional[list[str]] = None) -> tuple[Path, str]:
    """Generate a multi-file audiobook in the library and return its folder.

    - An .epub/.pdf path is synthesized chapter-by-chapter into
      ``output/audiobooks/<title — author>/`` (progress per chapter).
    - A directory is adopted as-is: moved under the audiobooks root when it lives
      elsewhere, left untouched when it is already part of the library.

    The folder is zipped straight afterwards so the dashboard's download is instant.
    """
    from src.core.sources.source import open_book
    from src.core.sources.convert import convert_chapter

    _check_job_cancelled(job_id)
    path = Path(element)
    books_root = Path(AUDIOBOOK_OUTPUT_PATH)

    if path.is_dir():
        update_job(job_id, title=path.name)
        out_dir = _adopt_directory(path, books_root)
        _zip_for_folder(out_dir)
        return out_dir, out_dir.name

    book = open_book(path)
    targets = book.content_chapters
    selected_voices = voices or []
    rotate_voices = len(selected_voices) > 1
    if selected_voices:
        voice = selected_voices[0]
    if rotate_voices:
        random_voice_per_chapter = False
    prose = ("\n".join(chapter.text[:1000] for chapter in targets[:10])
             if not voice and not random_voice_per_chapter else "")
    ref_audio, ref_text = ((None, None) if random_voice_per_chapter or rotate_voices
                           else _resolve_voice_for_text(voice, prose))
    title = book.title or path.stem
    update_job(job_id, title=title)

    folder = safe_filename(" — ".join(filter(None, [book.title, book.author])), "")
    out_dir = books_root / (folder or path.stem)
    out_dir.mkdir(parents=True, exist_ok=True)
    cover = book.extract_cover(out_dir)
    total = len(targets) or 1
    selected_intros = [n for n in (intros or []) if n.lower() not in {"none", ""}] or (["random"] if book_intros else [])
    book_intros = bool(selected_intros)
    # Existing chapters are only resumable under identical options; otherwise a
    # resubmission would silently keep audio made with the old voices/intros.
    overwrite = _options_changed(out_dir, {
        "voice": voice, "voices": selected_voices,
        "random_voice_per_chapter": random_voice_per_chapter,
        "intros": selected_intros, "model": model,
    })

    with _GENERATION_LOCK:
        for i, chapter in enumerate(targets):
            _check_job_cancelled(job_id)
            if rotate_voices:
                # Use the chapter's position, including skipped files, so resume
                # keeps the same voice assignment as uninterrupted generation.
                name = selected_voices[i % len(selected_voices)]
                ref_audio, ref_text = _resolve_voice_for_text(name, chapter.text)
            intro = selected_intros[i % len(selected_intros)] if book_intros else None
            # Chapter-level progress alone leaves the dashboard at 0% for the whole
            # first chapter, so within-chapter progress is folded into the overall
            # percent. Reported percent never goes backwards.
            def on_progress(progress: dict, _i: int = i) -> None:
                chunk_fraction = min(
                    100.0, max(0.0, progress.get("percent") or 0.0)) / 100
                update_job(job_id, progress={
                    "chunk": _i + 1,
                    "percent": round((_i + chunk_fraction) / total * 100, 1),
                    "eta": progress.get("eta"),
                })

            convert_chapter(
                book, chapter, model, out_dir, cover,
                ref_audio=ref_audio, ref_text=ref_text,
                progress_callback=on_progress,
                random_voice_per_chapter=random_voice_per_chapter,
                book_intros=book_intros, intro=intro, overwrite=overwrite,
                should_cancel=lambda: _job_should_cancel(job_id),
            )
            _check_job_cancelled(job_id)
            update_job(job_id, progress={
                "chunk": i + 1,
                "percent": round((i + 1) / total * 100, 1),
                "eta": None,
            })

    _check_job_cancelled(job_id)
    _zip_for_folder(out_dir)
    return out_dir, out_dir.name


def _options_changed(out_dir: Path, options: dict[str, Any]) -> bool:
    """Record ``options`` in ``out_dir``; True when they differ from the last run."""
    marker = out_dir / ".conversion-options.json"
    previous = None
    try:
        previous = json.loads(marker.read_text())
    except (OSError, ValueError):
        pass
    marker.write_text(json.dumps(options, sort_keys=True))
    return previous != options and any(out_dir.glob("*.mp3"))


def _adopt_directory(src_dir: Path, books_root: Path) -> Path:
    """Return ``src_dir`` inside the audiobooks library, copying it there if needed."""
    src = src_dir.resolve()
    root = books_root.resolve()
    if src == root or src.is_relative_to(root):
        return src
    dest = root / safe_filename(src.name, "audiobook")
    if dest.exists():
        shutil.rmtree(dest, ignore_errors=True)
    shutil.copytree(src, dest)
    return dest


def _run_job(job: dict[str, Any]) -> None:
    job_id = job["job_id"]
    try:
        _check_job_cancelled(job_id)
        if job["kind"] == "audiobook":
            output_path, filename = _generate_audiobook(
                job_id, job["element"], TTS_MODEL, job["voice"],
                random_voice_per_chapter=job.get("random_voice_per_chapter", False),
                book_intros=job.get("book_intros", False),
                voices=job.get("voices") or [],
                intros=job.get("intros") or [])
        else:
            output_path, filename = _generate_article(
                job_id, job["element"], TTS_MODEL,
                job["voices"][0] if job.get("voices") else job["voice"],
                intros=job.get("intros") or [])

        _check_job_cancelled(job_id)
        current = get_job(job_id)
        progress = (current or {}).get("progress", {}) if current else {}
        update_job(
            job_id,
            file=str(output_path),
            filename=filename,
            progress={**progress, "percent": 100},
            status="done",
        )
        # The generated file is the artifact from here on; done jobs now persist
        # across restarts, so drop the uploaded source instead of keeping it forever.
        if not _job_should_cancel(job_id):
            _delete_upload_dir(job_id)
    except ConversionCancelled:
        # Retain uploads for an explicit retry/removal, plus all completed
        # library chapters and reusable generated chunk cache.
        update_job(job_id, status="cancelled", error=None)
    except Exception as e:
        tb = traceback.format_exc()
        logger.error(f"Error generating conversion for job {job_id}:\n{tb}")
        update_job(job_id, status="error", error=str(e))


def _convert_worker_loop() -> None:
    """Single FIFO worker: run queued conversion jobs one at a time, in order.

    ``claim_next_queued`` isn't wrapped by ``_run_job``'s try/except, so a transient
    error here (e.g. a locked sqlite DB) used to kill this daemon thread for good,
    silently stalling the queue with jobs stuck at "queued" forever.
    """
    while True:
        try:
            job = claim_next_queued()
        except Exception:
            logger.error(f"Error claiming next queued job:\n{traceback.format_exc()}")
            time.sleep(0.5)
            continue
        if job is None:
            time.sleep(0.5)
            continue
        _run_job(job)


_convert_worker_thread = threading.Thread(target=_convert_worker_loop, daemon=True)
_convert_worker_thread.start()


class StartConversion(BaseModel):
    """JSON body of /convert/start; arbitrary-size text must not travel in the URL."""
    element: str
    voice: str = ""
    random_voice_per_chapter: bool = False
    book_intros: bool = False
    voices: list[str] = []
    intros: list[str] = []
    kind: Optional[Literal["podcast", "audiobook"]] = None


@app.post("/convert/start")
async def start_convert(
    background_tasks: BackgroundTasks,
    payload: Optional[StartConversion] = Body(None),
    element: Optional[str] = None, voice: str = "",
    random_voice_per_chapter: bool = False, book_intros: bool = False,
    voices: Optional[list[str]] = Query(None),
    intros: Optional[list[str]] = Query(None),
    kind: Optional[Literal["podcast", "audiobook"]] = None,
):
    """Enqueue a conversion job (FIFO). Returns a job_id the client can track by
    polling /convert/jobs (what the dashboard does).

    Options come from the JSON body; query parameters remain supported for
    short inputs. ``kind`` forces podcast (single article) or audiobook; pasted
    text forced to audiobook is stored as a Markdown book."""
    if payload is None:
        if element is None:
            raise HTTPException(status_code=422, detail="element is required")
        payload = StartConversion(
            element=element, voice=voice,
            random_voice_per_chapter=random_voice_per_chapter, book_intros=book_intros,
            voices=voices or [], intros=intros or [], kind=kind)
    job_id = str(uuid.uuid4())
    element = payload.element
    detected = _detect_kind(element)
    if payload.kind == "audiobook" and detected != "audiobook" and not is_url(element):
        dest_dir = UPLOADS_DIR / job_id
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / "pasted.md"
        dest.write_text(element, encoding="utf-8")
        element, detected = str(dest), "audiobook"
    elif payload.kind == "podcast":
        detected = "article"
    is_book = detected == "audiobook"
    create_job(job_id, element=element, model=TTS_MODEL, voice=payload.voice,
               kind="audiobook" if is_book else detected,
               random_voice_per_chapter=payload.random_voice_per_chapter if is_book else False,
               book_intros=payload.book_intros if is_book else False,
               voices=payload.voices, intros=payload.intros)
    # sync callable: Starlette runs it in its threadpool, after the response is sent
    background_tasks.add_task(_prefetch_job_title, job_id, element)
    return {"job_id": job_id, "kind": "audiobook" if is_book else detected}


@app.post("/convert/upload")
async def upload_convert(
    file: UploadFile = File(...),
    voice: str = Form(""),  # empty = "Random" voice
    random_voice_per_chapter: bool = Form(False),
    book_intros: bool = Form(False),
    voices: Optional[list[str]] = Form(None),
    intros: Optional[list[str]] = Form(None),
):
    """Accept an .epub/.pdf uploaded from the browser and enqueue it as an audiobook job.

    The file is stored under ``uploads/<job_id>/`` and then queued through the same
    FIFO worker as /convert/start.
    """
    filename = _safe_filename(file.filename or "", "book.epub")
    if not is_supported(filename):
        raise HTTPException(
            status_code=400, detail="Only .epub, .pdf and Markdown uploads are supported")

    job_id = str(uuid.uuid4())
    dest_dir = UPLOADS_DIR / job_id
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / filename

    try:
        with dest.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                out.write(chunk)
    except OSError as e:
        shutil.rmtree(dest_dir, ignore_errors=True)
        logger.error(f"Could not store upload {filename}: {e}")
        raise HTTPException(status_code=500, detail=f"Could not store upload: {e}")
    finally:
        await file.close()

    if dest.stat().st_size == 0:
        shutil.rmtree(dest_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="Uploaded file is empty")

    create_job(job_id, element=str(dest), model=TTS_MODEL, voice=voice, kind="audiobook",
               random_voice_per_chapter=random_voice_per_chapter, book_intros=book_intros,
               voices=voices, intros=intros)
    update_job(job_id, title=Path(filename).stem)
    return {"job_id": job_id, "kind": "audiobook"}


@app.get("/convert/jobs")
async def list_convert_jobs():
    """All conversion jobs for the dashboard (ongoing / queued / ready)."""
    jobs = get_all_jobs()
    return [
        {
            "job_id": j["job_id"],
            "status": j["status"],
            "kind": j["kind"],
            "title": j["title"] or j["element"],
            "progress": j["progress"],
            "filename": j["filename"],
            "error": j["error"],
            "library_path": _library_path_for_artifact(j["file"]),
        }
        for j in jobs
    ]


@app.post("/convert/jobs/{job_id}/cancel")
async def cancel_convert_job(job_id: str):
    """Stop after the current TTS batch, without deleting source/library files."""
    job = request_cancellation(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    return {"job_id": job_id, "status": job["status"]}


@app.delete("/convert/jobs/{job_id}")
async def delete_convert_job(job_id: str):
    """Remove a job row from the dashboard.

    The generated audio now lives in the library (``output/``) and is managed from the
    Ready section, so removing a job never deletes library content — only the scratch
    left behind by that job (upload, per-job work dir).
    """
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    if not delete_job(job_id):
        raise HTTPException(
            status_code=409, detail="Job is active; cancel it before removing it")
    # Clean up any per-job working directory left behind by older audiobook jobs.
    work_dir = DOWNLOADS_DIR / f"job-{job_id}"
    if work_dir.is_dir():
        shutil.rmtree(work_dir, ignore_errors=True)
    _delete_upload_dir(job_id)
    return {"deleted": True}



@app.get("/convert/download")
async def convert_download(job_id: str):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown job")
    if job["status"] == "error":
        raise HTTPException(status_code=500, detail=job["error"])
    if job["status"] != "done" or not job["file"]:
        raise HTTPException(status_code=409, detail="Job not finished yet")

    # Artifacts stay in the library; jobs persist in the dashboard until the user
    # removes them with DELETE /convert/jobs/{id}.
    return _serve_path(Path(job["file"]))


# ---------------------------------------------------------------------------
# Library — the generated audio on disk (output/podcasts, output/audiobooks)
# ---------------------------------------------------------------------------

def _is_audio(path: Path) -> bool:
    return (not path.name.startswith(".") and path.is_file()
            and path.suffix.lower() in _AUDIO_SUFFIXES)


def _cover_in(folder: Path) -> Optional[str]:
    """Relative name of the folder's cover image, if it has one."""
    candidates = sorted(folder.glob("cover.*")) + sorted(folder.glob("* — cover.*"))
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix.lower() in _COVER_MEDIA_TYPES:
            return candidate.name
    return None


def _is_cover_name(path: Path) -> bool:
    return path.stem == "cover" or path.stem.endswith(" — cover")


def _annotate_playback(items: list[dict[str, Any]], group_path: str, cover: Optional[str]) -> None:
    """Add what the OS media controls need: position in filename order and cover path."""
    for position, item in enumerate(items, start=1):
        item["position"] = position
        item["group_size"] = len(items)
        item["cover_path"] = f"{group_path}/{cover}" if cover else None


def _library_item(path: Path, root_name: str, root: Path) -> dict[str, Any]:
    stat = path.stat()
    metadata = inspect_audio(path)
    normalized = metadata["normalized"]
    item = {
        "name": normalized["title"],
        "filename": path.name,
        "path": f"{root_name}/{path.relative_to(root).as_posix()}",
        "size": stat.st_size,
        "modified": stat.st_mtime,
        "title": normalized["title"],
        "source": normalized["source"],
        "duration_seconds": metadata["duration_seconds"],
        "fingerprint_sha256": metadata["fingerprint_sha256"],
        "created_at": metadata["created_at"],
        "metadata": metadata,
    }
    if root_name == "podcasts":
        item.update({
            "status": "unplayed",
        })
    return item


def _chapter_filename_key(item: dict[str, Any]) -> tuple[str | int, ...]:
    return tuple(
        int(part) if index % 2 else part
        for index, part in enumerate(re.split(r"([0-9]+)", item["filename"]))
    )


def _library_group(folder: Path, root_name: str, root: Path) -> Optional[dict[str, Any]]:
    items = sorted((p for p in folder.iterdir() if _is_audio(p)), key=lambda p: p.name)
    if not items:
        return None
    library_items = [_library_item(p, root_name, root) for p in items]
    title = folder.name
    if root_name == "audiobooks":
        title = library_items[0]["metadata"]["normalized"].get("album") or title
        library_items.sort(key=_chapter_filename_key)
    group_path = f"{root_name}/{folder.relative_to(root).as_posix()}"
    cover = _cover_in(folder)
    _annotate_playback(library_items, group_path, cover)
    return {
        "name": folder.name,
        "title": title,
        "path": group_path,
        "created_at": datetime.fromtimestamp(
            getattr(folder.stat(), "st_birthtime", folder.stat().st_mtime),
        ).astimezone().isoformat(),
        "cover": cover,
        "items": library_items,
    }


def _library_section(root_name: str, root: Path) -> dict[str, Any]:
    """One library root as ``{groups: [{name, path, items: [...]}]}``.

    Every sub-folder holding audio is a group (a show or a book). Audio sitting loose at
    the root — the CLI writes single-file audiobooks there — is collected into a
    trailing group named after the root itself.
    """
    groups: list[dict[str, Any]] = []
    loose: list[Path] = []
    if root.is_dir():
        for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                group = _library_group(entry, root_name, root)
                if group is not None:
                    groups.append(group)
            elif _is_audio(entry):
                loose.append(entry)
    if loose:
        if root_name == "audiobooks":
            loose.sort(key=lambda p: p.name)
        library_items = [_library_item(p, root_name, root) for p in loose]
        title = root_name.capitalize()
        if root_name == "audiobooks":
            title = library_items[0]["metadata"]["normalized"].get("album") or title
            library_items.sort(key=_chapter_filename_key)
        cover = _cover_in(root)
        _annotate_playback(library_items, root_name, cover)
        groups.append({
            "name": root_name.capitalize(),
            "title": title,
            "path": root_name,
            "created_at": datetime.fromtimestamp(
                getattr(root.stat(), "st_birthtime", root.stat().st_mtime),
            ).astimezone().isoformat(),
            "cover": cover,
            "items": library_items,
        })
    return {"name": root_name, "groups": groups}


def _resolve_library_path(rel_path: str) -> Path:
    """Map a ``<root>/<...>`` library path to a real path, refusing to escape the roots."""
    root_name, _, remainder = (rel_path or "").partition("/")
    root = library_roots().get(root_name)
    if root is None:
        raise HTTPException(status_code=400, detail="Unknown library root")
    root = root.resolve()
    target = (root / remainder).resolve() if remainder else root
    if target != root and not target.is_relative_to(root):
        raise HTTPException(status_code=400, detail="Path escapes the library")
    if not target.exists():
        raise HTTPException(status_code=404, detail="Not found")
    return target


def _serve_path(path: Path) -> FileResponse:
    """Serve a library file directly, or a folder through its cached zip."""
    if path.is_dir():
        zip_path = _zip_for_folder(path)
        return FileResponse(
            path=str(zip_path), media_type="application/zip", filename=zip_path.name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(
        path=str(path), media_type="audio/mpeg", filename=path.name)


def _library_path_for_artifact(file: Optional[str]) -> Optional[str]:
    """Return dashboard-relative path for a completed job artifact."""
    if not file:
        return None
    try:
        artifact = Path(file).resolve()
    except (OSError, ValueError):
        return None
    for root_name, root in library_roots().items():
        try:
            relative = artifact.relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        return f"{root_name}/{relative.as_posix()}"
    return None


@app.get("/library")
async def list_library():
    """The generated audio on disk, grouped exactly like the ``output/`` folders."""
    return {
        "sections": [
            _library_section(name, root) for name, root in library_roots().items()
        ]
    }


@app.get("/dashboard")
async def get_dashboard():
    """Jobs + library in one call, so the dashboard's poll loop is a single request
    instead of two separate ``/convert/jobs`` and ``/library`` fetches."""
    return {
        "jobs": await list_convert_jobs(),
        "library": await list_library(),
    }


@app.get("/library/download")
async def download_library_item(path: str):
    """Download a single episode/chapter, or a whole show/book as a zip."""
    return _serve_path(_resolve_library_path(path))


@app.get("/library/cover")
async def library_cover(path: str):
    """Serve only a library cover image inline, never arbitrary library files."""
    target = _resolve_library_path(path)
    media_type = _COVER_MEDIA_TYPES.get(target.suffix.lower())
    if not target.is_file() or not _is_cover_name(target) or media_type is None:
        raise HTTPException(status_code=404, detail="Cover not found")
    return FileResponse(path=str(target), media_type=media_type,
                        filename=target.name, content_disposition_type="inline")


@app.delete("/library/item")
async def delete_library_item(path: str):
    """Delete an episode/chapter, or a whole show/book folder, from disk."""
    target = _resolve_library_path(path)
    if target in {root.resolve() for root in library_roots().values()}:
        raise HTTPException(status_code=400, detail="Cannot delete a library root")
    try:
        if target.is_dir():
            shutil.rmtree(target)
            cached_zip = DOWNLOADS_DIR / f"{_safe_filename(target.name, 'audiobook')}.zip"
            cached_zip.unlink(missing_ok=True)
        else:
            target.unlink()
    except OSError as e:
        logger.error(f"Could not delete library item {target}: {e}")
        raise HTTPException(status_code=500, detail=f"Could not delete: {e}")
    return {"deleted": True}


# Serve static files from the web directory (must be mounted LAST)
app.mount("/", StaticFiles(directory="web", html=True), name="web")
