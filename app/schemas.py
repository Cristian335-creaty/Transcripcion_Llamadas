from datetime import datetime

from pydantic import BaseModel

from app.models import PROCESSING, QUEUED, Job


def mmss(segundos: float | None) -> str:
    """Formatea segundos como MM:SS. Es lo que se muestra en la búsqueda."""
    if segundos is None:
        return "--:--"
    return f"{int(segundos) // 60:02d}:{int(segundos) % 60:02d}"


def estado_publico(status: str) -> str:
    """La API expone processing / completed / failed, como pide el enunciado.

    Por dentro se distingue "en cola" de "transcribiendo", que sirve para saber
    si el cuello de botella es falta de trabajadores o lentitud del modelo.
    Para quien consume la API los dos significan lo mismo: todavía no está.
    """
    return PROCESSING if status in (QUEUED, PROCESSING) else status


class JobCreated(BaseModel):
    id: str
    status: str
    filename: str
    duplicate: bool = False


class Segment(BaseModel):
    start: float
    end: float
    text: str
    timestamp: str


class JobDetail(BaseModel):
    id: str
    status: str
    text: str | None = None
    progress: float = 0.0
    filename: str
    audio_seconds: float | None = None
    processing_seconds: float | None = None
    real_time_factor: float | None = None
    segments: list[Segment] | None = None
    insights: dict | None = None
    error: str | None = None
    created_at: datetime

    @classmethod
    def from_job(cls, job: Job, con_segmentos: bool = True) -> "JobDetail":
        segments = None
        if con_segmentos and job.segments:
            segments = [
                Segment(
                    start=s["start"], end=s["end"], text=s["text"], timestamp=mmss(s["start"])
                )
                for s in job.segments
            ]

        return cls(
            id=job.id,
            status=estado_publico(job.status),
            text=job.text,
            progress=job.progress,
            filename=job.filename,
            audio_seconds=job.audio_seconds,
            processing_seconds=job.processing_seconds,
            real_time_factor=job.real_time_factor,
            segments=segments,
            insights=job.insights,
            error=job.error,
            created_at=job.created_at,
        )


class JobSummary(BaseModel):
    id: str
    status: str
    filename: str
    created_at: datetime


class Match(BaseModel):
    timestamp: str
    start: float
    fragmento: str


class SearchResult(BaseModel):
    id: str
    filename: str
    coincidencias: int
    tono: str | None = None
    riesgo: str | None = None
    resumen: str | None = None
    momentos: list[Match]


class SearchResponse(BaseModel):
    termino: str | None = None
    tono: str | None = None
    llamadas: int
    resultados: list[SearchResult]


class Stats(BaseModel):
    total: int
    en_cola: int
    procesando: int
    completadas: int
    fallidas: int
    segundos_promedio: float | None = None
    rtf_promedio: float | None = None
    horas_procesadas: float
