"""SQLite persistence for conversion jobs, via SQLModel.

Every function takes ``_lock`` so the FIFO worker, the cleanup thread and request
handlers never interleave a read-modify-write (notably ``claim_next_queued``).
"""
import threading
import time
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import Column, JSON, case, inspect
from sqlmodel import Field, Session, SQLModel, col, create_engine, delete, select, update

from src.core.logger import logger

_lock = threading.RLock()
_engine = None

_UPDATABLE = {
    "status", "kind", "title", "file", "filename", "error", "start_time", "progress",
}


class ConvertJob(SQLModel, table=True):
    __tablename__ = "convert_jobs"

    job_id: str = Field(primary_key=True)
    status: str
    # column name kept as "progress_json" so existing databases stay compatible
    progress: dict = Field(sa_column=Column("progress_json", JSON, nullable=False))
    element: Optional[str] = None
    model: Optional[str] = None
    voice: Optional[str] = None
    voices: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    random_voice_per_chapter: bool = False
    book_intros: bool = False
    intros: list[str] = Field(default_factory=list, sa_column=Column(JSON, nullable=False))
    kind: Optional[str] = None
    title: Optional[str] = None
    file: Optional[str] = None
    filename: Optional[str] = None
    error: Optional[str] = None
    enqueued_at: Optional[float] = None
    start_time: Optional[float] = None
    updated_at: float


def _to_dict(job: ConvertJob) -> dict[str, Any]:
    return job.model_dump(exclude={"updated_at"})


def init_db(path: Path) -> None:
    """Bind to ``path`` and create the table, preserving rows of a compatible schema."""
    global _engine
    with _lock:
        _engine = create_engine(
            f"sqlite:///{path}", connect_args={"timeout": 30, "check_same_thread": False})
        table = SQLModel.metadata.tables["convert_jobs"]
        inspector = inspect(_engine)
        if inspector.has_table("convert_jobs"):
            existing = {c["name"] for c in inspector.get_columns("convert_jobs")}
            option_columns = {"random_voice_per_chapter", "book_intros", "voices", "intros"}
            expected = {c.name for c in table.columns}
            missing = expected - existing
            if missing and missing <= option_columns and existing <= expected:
                # Additive migration: keep queued jobs, uploads and finished artifacts.
                with _engine.begin() as connection:
                    for name in sorted(option_columns - existing):
                        if name in {"voices", "intros"}:
                            connection.exec_driver_sql(
                                f"ALTER TABLE convert_jobs ADD COLUMN {name} JSON NOT NULL DEFAULT '[]'")
                            continue
                        connection.exec_driver_sql(
                            f"ALTER TABLE convert_jobs ADD COLUMN {name} BOOLEAN NOT NULL DEFAULT 0")
                existing = expected
            if existing != {c.name for c in table.columns}:
                # Schema written by an older version: nothing can be salvaged safely.
                logger.warning("Job DB schema mismatch, recreating convert_jobs table")
                table.drop(_engine)
        SQLModel.metadata.create_all(_engine)


def session() -> Session:
    assert _engine is not None, "init_db() must be called first"
    return Session(_engine)


def create_job(job_id: str, element: str, model: str, voice: str, kind: str,
               random_voice_per_chapter: bool = False, book_intros: bool = False,
               voices: Optional[list[str]] = None,
               intros: Optional[list[str]] = None) -> None:
    now = time.time()
    with _lock, session() as s:
        s.add(ConvertJob(
            job_id=job_id, status="queued",
            progress={"chunk": 0, "percent": 0, "eta": None},
            element=element, model=model, voice=voice, kind=kind,
            voices=voices or [], intros=intros or [],
            random_voice_per_chapter=random_voice_per_chapter, book_intros=book_intros,
            enqueued_at=now, updated_at=now))
        s.commit()


def update_job(job_id: str, **fields: Any) -> None:
    values = {k: v for k, v in fields.items() if k in _UPDATABLE}
    if not values:
        return
    with _lock, session() as s:
        job = s.get(ConvertJob, job_id)
        if job is None:
            return
        # Serialize completion with cancellation requests. A late worker may not
        # turn an acknowledged cancellation into success (or a generic error).
        if job.status in {"cancelling", "cancelled"} and "status" in values:
            values["status"] = "cancelled"
            values.pop("file", None)
            values.pop("filename", None)
            values.pop("progress", None)
            values["error"] = None
        s.exec(update(ConvertJob).where(col(ConvertJob.job_id) == job_id).values(
            **values, updated_at=time.time()))
        s.commit()


def update_job_title_if_missing(job_id: str, title: Optional[str]) -> None:
    """Set the title only while the job has none and is still queued/running, so a late
    prefetch never clobbers the worker's authoritative title or a finished job."""
    if not title:
        return
    with _lock, session() as s:
        s.exec(update(ConvertJob).where(
            col(ConvertJob.job_id) == job_id,
            col(ConvertJob.title).is_(None),
            col(ConvertJob.status).in_(["queued", "running"]),
        ).values(title=title, updated_at=time.time()))
        s.commit()


def get_job(job_id: str) -> Optional[dict[str, Any]]:
    with _lock, session() as s:
        job = s.get(ConvertJob, job_id)
        return _to_dict(job) if job else None


def get_all_jobs() -> list[dict[str, Any]]:
    order = case((col(ConvertJob.status).in_(["running", "cancelling"]), 0),
                 (col(ConvertJob.status) == "queued", 1), else_=2)
    with _lock, session() as s:
        jobs = s.scalars(
            select(ConvertJob).order_by(order, col(ConvertJob.enqueued_at))).all()
        return [_to_dict(j) for j in jobs]


def claim_next_queued() -> Optional[dict[str, Any]]:
    """Atomically pick the oldest queued job and mark it running."""
    with _lock, session() as s:
        job = s.scalars(select(ConvertJob).where(col(ConvertJob.status) == "queued")
                       .order_by(col(ConvertJob.enqueued_at)).limit(1)).first()
        if job is None:
            return None
        claimed = _to_dict(job)
        now = time.time()
        job.status, job.start_time, job.updated_at = "running", now, now
        s.add(job)
        s.commit()
        return claimed


def request_cancellation(job_id: str) -> Optional[dict[str, Any]]:
    """Atomically request a stop; terminal jobs and repeated requests are unchanged."""
    with _lock, session() as s:
        job = s.get(ConvertJob, job_id)
        if job is None:
            return None
        if job.status in {"queued", "running"}:
            job.status = "cancelled" if job.status == "queued" else "cancelling"
            job.updated_at = time.time()
            s.add(job)
            s.commit()
            s.refresh(job)
        return _to_dict(job)


def delete_job(job_id: str) -> bool:
    """Delete only jobs with no active worker, atomically with queue claiming."""
    with _lock, session() as s:
        job = s.get(ConvertJob, job_id)
        if job is not None and job.status in {"running", "cancelling"}:
            return False
        s.exec(delete(ConvertJob).where(col(ConvertJob.job_id) == job_id))
        s.commit()
        return True


def delete_stale_running(max_age_s: float) -> list[str]:
    """Request cancellation of stale workers without orphaning their DB rows."""
    cutoff = time.time() - max_age_s
    stale = (col(ConvertJob.status) == "running") & (col(ConvertJob.updated_at) < cutoff)
    with _lock, session() as s:
        ids = list(s.scalars(select(col(ConvertJob.job_id)).where(stale)).all())
        s.exec(update(ConvertJob).where(stale).values(
            status="cancelling", updated_at=time.time()))
        s.commit()
        return ids


def reconcile_on_startup(is_source_missing) -> tuple[list[str], list[str], list[str]]:
    """Re-align persisted state after a restart; returns (requeued, failed, dropped).

    ``running`` jobs lost their worker: re-queued, or failed when ``is_source_missing``
    says their source vanished. Pending cancellation becomes ``cancelled``, never
    requeued. ``error`` jobs and ``done`` jobs whose file is gone are dropped.
    """
    requeued: list[str] = []
    failed: list[str] = []
    dropped: list[str] = []
    now = time.time()
    with _lock, session() as s:
        for job in s.scalars(select(ConvertJob)).all():
            if job.status == "cancelling":
                job.status, job.error, job.updated_at = "cancelled", None, now
                s.add(job)
            elif job.status == "running":
                if is_source_missing(job.element):
                    job.status, job.error = "error", "interrupted by server restart"
                    failed.append(job.job_id)
                else:
                    job.status, job.start_time = "queued", None
                    job.progress = {"chunk": 0, "percent": 0, "eta": None}
                    requeued.append(job.job_id)
                job.updated_at = now
                s.add(job)
            elif job.status == "error" or (
                job.status == "done" and (not job.file or not Path(job.file).exists())
            ):
                s.delete(job)
                dropped.append(job.job_id)
        s.commit()
    return requeued, failed, dropped
