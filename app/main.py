import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.analyzer import normalizar
from app.config import get_settings
from app.database import get_session, init_db
from app.models import COMPLETED, FAILED, PROCESSING, QUEUED, Job
from app.schemas import (
    JobCreated,
    JobDetail,
    JobSummary,
    Match,
    SearchResponse,
    SearchResult,
    Stats,
    estado_publico,
    mmss,
)
from app.storage import guardar_audio
from app.transcriber import build_transcriber
from app.worker import Worker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)

settings = get_settings()
transcriber = build_transcriber(settings)
worker = Worker(transcriber, settings)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # El modelo se carga UNA sola vez, al arrancar. Cargarlo en cada petición
    # sumaría entre 2 y 10 segundos a cada transcripción.
    log.info("Cargando modelo %s (%s)...", transcriber.model_name, transcriber.name)
    transcriber.load()
    worker.recuperar_pendientes()
    log.info("Listo")
    yield
    worker.shutdown()


app = FastAPI(
    title="Transcriptor de llamadas",
    description=(
        "Recibe audios de atención al cliente, los transcribe en segundo plano "
        "y permite buscar dentro de las transcripciones."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


@app.post("/transcriptions", response_model=JobCreated, status_code=202)
def crear_transcripcion(
    file: UploadFile = File(...),
    db: Session = Depends(get_session),
):
    """Recibe un audio y devuelve un id. No espera a que se transcriba."""
    job_id = f"job_{uuid.uuid4().hex[:16]}"
    ruta, sha, nombre = guardar_audio(file, job_id, settings)

    # Si este mismo audio ya se procesó, se devuelve el trabajo anterior. Sobre
    # miles de horas, reprocesar lo mismo es pagar dos veces el mismo cómputo.
    previo = (
        db.query(Job)
        .filter(Job.content_hash == sha, Job.status != FAILED)
        .order_by(Job.created_at.desc())
        .first()
    )
    if previo:
        ruta.unlink(missing_ok=True)
        return JobCreated(
            id=previo.id,
            status=estado_publico(previo.status),
            filename=previo.filename,
            duplicate=True,
        )

    job = Job(
        id=job_id,
        status=QUEUED,
        filename=nombre,
        content_hash=sha,
        audio_path=str(ruta),
        progress=0.0,
        retries=0,
    )
    db.add(job)
    db.commit()

    # Se encola DESPUÉS del commit: el worker corre en otro hilo con su propia
    # sesión, y si no, podría buscar el trabajo antes de que exista.
    worker.submit(job_id)

    return JobCreated(id=job_id, status=PROCESSING, filename=nombre)


# Ojo con el orden: esta ruta va ANTES que /{job_id}. FastAPI resuelve por
# orden de registro, así que al revés "search" se tomaría como un id.
@app.get("/transcriptions/search", response_model=SearchResponse)
def buscar(
    q: str | None = Query(None, min_length=2, description="Palabra o frase a buscar"),
    tono: Literal["positivo", "neutro", "negativo"] | None = Query(
        None, description="Deja solo las llamadas con ese tono"
    ),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_session),
):
    """Busca dentro de las transcripciones y dice en qué minuto se dijo cada cosa.

    Los dos filtros son opcionales y se combinan:

    - `?q=cancelar` → dónde se mencionó "cancelar"
    - `?tono=negativo` → todas las llamadas que salieron mal
    - `?q=factura&tono=negativo` → quejas sobre facturación
    """
    if not q and not tono:
        raise HTTPException(422, "Indica al menos un término (q) o un tono")

    consulta = db.query(Job).filter(Job.status == COMPLETED)

    termino = normalizar(q.strip()) if q else None
    if termino:
        consulta = consulta.filter(Job.search_text.like(f"%{termino}%"))
    if tono:
        consulta = consulta.filter(Job.tono == tono)

    jobs = consulta.order_by(Job.created_at.desc()).limit(limit).all()

    resultados = []
    for job in jobs:
        # Los momentos solo tienen sentido si se buscó una palabra. Cuando se
        # filtra solo por tono, lo útil es el resumen de la llamada.
        momentos = []
        if termino:
            momentos = [
                Match(timestamp=mmss(s["start"]), start=s["start"], fragmento=s["text"])
                for s in (job.segments or [])
                if termino in normalizar(s["text"])
            ][:5]

        insights = job.insights or {}
        resultados.append(
            SearchResult(
                id=job.id,
                filename=job.filename,
                coincidencias=(job.search_text or "").count(termino) if termino else 0,
                tono=job.tono,
                riesgo=insights.get("riesgo"),
                resumen=insights.get("resumen"),
                momentos=momentos,
            )
        )

    return SearchResponse(
        termino=q, tono=tono, llamadas=len(resultados), resultados=resultados
    )


@app.get("/transcriptions", response_model=list[JobSummary])
def listar(
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_session),
):
    jobs = db.query(Job).order_by(Job.created_at.desc()).limit(limit).all()
    return [
        JobSummary(id=j.id, status=j.status, filename=j.filename, created_at=j.created_at)
        for j in jobs
    ]


@app.get("/transcriptions/{job_id}", response_model=JobDetail)
def consultar(
    job_id: str,
    response: Response,
    segmentos: bool = Query(True, description="Incluir los fragmentos con minutos"),
    db: Session = Depends(get_session),
):
    """Estado del trabajo. Si ya terminó, incluye el texto."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, f"No existe el trabajo '{job_id}'")

    if job.status in (QUEUED, PROCESSING):
        # Le decimos al cliente cada cuánto preguntar, en vez de dejar que
        # cada uno consulte al ritmo que quiera.
        response.headers["Retry-After"] = "3"

    return JobDetail.from_job(job, con_segmentos=segmentos)


@app.get("/transcriptions/{job_id}/text", response_class=Response)
def texto_plano(job_id: str, db: Session = Depends(get_session)):
    """Devuelve solo el texto, para poder hacer `curl ... > llamada.txt`."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, f"No existe el trabajo '{job_id}'")
    if job.status != COMPLETED:
        raise HTTPException(409, f"El trabajo está en estado '{job.status}'")

    return Response(job.text or "", media_type="text/plain; charset=utf-8")


@app.delete("/transcriptions/{job_id}", status_code=204)
def eliminar(job_id: str, db: Session = Depends(get_session)):
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(404, f"No existe el trabajo '{job_id}'")
    if job.audio_path:
        Path(job.audio_path).unlink(missing_ok=True)
    db.delete(job)
    db.commit()


@app.get("/stats", response_model=Stats)
def estadisticas(db: Session = Depends(get_session)):
    por_estado = dict(
        db.query(Job.status, func.count(Job.id)).group_by(Job.status).all()
    )
    promedio = db.query(func.avg(Job.processing_seconds)).scalar()
    segundos = db.query(func.sum(Job.audio_seconds)).scalar() or 0
    rtf = db.query(
        func.avg(Job.processing_seconds / Job.audio_seconds)
    ).filter(Job.audio_seconds > 0).scalar()

    return Stats(
        total=sum(por_estado.values()),
        en_cola=por_estado.get(QUEUED, 0),
        procesando=por_estado.get(PROCESSING, 0),
        completadas=por_estado.get(COMPLETED, 0),
        fallidas=por_estado.get(FAILED, 0),
        segundos_promedio=round(promedio, 2) if promedio else None,
        rtf_promedio=round(rtf, 3) if rtf else None,
        horas_procesadas=round(segundos / 3600, 2),
    )


@app.get("/health")
def salud():
    return {
        "status": "ok",
        "engine": transcriber.name,
        "model": transcriber.model_name,
        "model_loaded": transcriber.model is not None,
    }


@app.get("/", include_in_schema=False)
def inicio():
    demo = Path(__file__).parent / "static" / "index.html"
    if demo.exists():
        return FileResponse(demo)
    return {"docs": "/docs"}
