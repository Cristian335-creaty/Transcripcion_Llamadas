"""Procesamiento en segundo plano.

Cuando llega un audio la API responde de inmediato con un id y deja el trabajo
en manos de un pool de hilos. El pool tiene un número fijo de hilos
(MAX_WORKERS), y ese límite es justamente lo que evita que cincuenta subidas
simultáneas lancen cincuenta Whisper a la vez y tumben el proceso por memoria.
"""

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.analyzer import analizar, normalizar
from app.database import SessionLocal
from app.models import COMPLETED, FAILED, PROCESSING, QUEUED, Job

log = logging.getLogger(__name__)


class Worker:
    def __init__(self, transcriber, settings):
        self.transcriber = transcriber
        self.settings = settings
        self.pool = ThreadPoolExecutor(
            max_workers=settings.max_workers, thread_name_prefix="transcriptor"
        )

    def submit(self, job_id: str) -> None:
        self.pool.submit(self._procesar, job_id)

    def shutdown(self) -> None:
        # wait=True: se espera a que terminen las transcripciones en curso en
        # vez de cortarlas a la mitad.
        self.pool.shutdown(wait=True)

    def recuperar_pendientes(self) -> int:
        """Reencola los trabajos que quedaron a medias si el proceso murió.

        Sin esto, un reinicio (y cada despliegue es un reinicio) deja trabajos
        en 'processing' que nadie está procesando, y el cliente espera para
        siempre un resultado que no va a llegar.
        """
        with SessionLocal() as db:
            pendientes = db.query(Job).filter(Job.status.in_([QUEUED, PROCESSING])).all()
            for job in pendientes:
                job.status = QUEUED
                job.progress = 0.0
            db.commit()
            ids = [j.id for j in pendientes]

        for job_id in ids:
            self.submit(job_id)

        if ids:
            log.info("Recuperados %d trabajos pendientes tras el reinicio", len(ids))
        return len(ids)

    def _procesar(self, job_id: str) -> None:
        """Transcribe un trabajo. Corre en un hilo del pool, no en el de la API."""
        # Sesión propia: la de la petición HTTP ya se cerró cuando respondimos.
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is None or job.status != QUEUED:
                return
            job.status = PROCESSING
            db.commit()
            ruta = Path(job.audio_path) if job.audio_path else None

        if ruta is None or not ruta.exists():
            self._fallar(job_id, "El archivo de audio ya no está disponible")
            return

        def avance(valor: float) -> None:
            with SessionLocal() as db:
                trabajo = db.get(Job, job_id)
                if trabajo:
                    trabajo.progress = round(valor, 2)
                    db.commit()

        try:
            inicio = time.perf_counter()
            resultado = self.transcriber.transcribe(ruta, on_progress=avance)
            # El tiempo se mide con perf_counter dentro del mismo hilo. Restar
            # fechas de la base de datos sería más frágil: SQLite no guarda la
            # zona horaria y mezclar fechas con y sin zona lanza TypeError.
            transcurrido = round(time.perf_counter() - inicio, 2)
        except Exception as exc:
            log.exception("Falló la transcripción de %s", job_id)
            self._fallar(job_id, str(exc)[:500])
            return

        insights = analizar(resultado.text, resultado.duration)

        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job is None:
                return
            job.status = COMPLETED
            job.text = resultado.text
            job.search_text = normalizar(resultado.text)
            job.segments = resultado.segments
            job.insights = insights
            job.tono = insights.get("tono")
            job.audio_seconds = resultado.duration
            job.processing_seconds = transcurrido
            job.progress = 1.0
            db.commit()

        # El audio ya no hace falta: ocupa mucho más que el texto y una
        # grabación de voz es un dato personal.
        ruta.unlink(missing_ok=True)
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job:
                job.audio_path = None
                db.commit()

        log.info("Listo %s en %ss (rtf %s)", job_id, transcurrido, insights.get("tono"))

    def _fallar(self, job_id: str, mensaje: str) -> None:
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            if job:
                job.status = FAILED
                job.error = mensaje
                db.commit()
