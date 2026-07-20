from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Estados posibles de un trabajo. Se usan cadenas y no un Enum de Python
# porque van y vienen de la base de datos como texto; con Enum hay que tener
# cuidado de no comparar con "is", que falla en silencio.
QUEUED = "queued"
PROCESSING = "processing"
COMPLETED = "completed"
FAILED = "failed"


class Base(DeclarativeBase):
    pass


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    filename: Mapped[str] = mapped_column(String(255))

    # SHA-256 del contenido. Si suben dos veces el mismo audio devolvemos el
    # trabajo que ya existe en vez de transcribirlo otra vez.
    content_hash: Mapped[str] = mapped_column(String(64), index=True)

    audio_path: Mapped[str | None] = mapped_column(String(500), default=None)
    audio_seconds: Mapped[float | None] = mapped_column(Float, default=None)
    progress: Mapped[float] = mapped_column(Float, default=0.0)

    text: Mapped[str | None] = mapped_column(Text, default=None)
    # Copia del texto en minúsculas y sin tildes, solo para buscar.
    search_text: Mapped[str | None] = mapped_column(Text, default=None)
    segments: Mapped[list | None] = mapped_column(JSON, default=None)
    insights: Mapped[dict | None] = mapped_column(JSON, default=None)

    # El tono se guarda aparte además de dentro de insights. Es duplicar un
    # dato, pero permite filtrar con un WHERE normal e indexado; buscar dentro
    # de una columna JSON obliga a sintaxis distinta en cada motor y no puede
    # usar índice.
    tono: Mapped[str | None] = mapped_column(String(10), index=True, default=None)

    processing_seconds: Mapped[float | None] = mapped_column(Float, default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    retries: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=lambda: datetime.now(UTC).replace(tzinfo=None), index=True
    )

    @property
    def real_time_factor(self) -> float | None:
        """Segundos de cómputo por segundo de audio.

        Debajo de 1.0 el servicio transcribe más rápido de lo que dura el audio.
        """
        if not self.processing_seconds or not self.audio_seconds:
            return None
        return round(self.processing_seconds / self.audio_seconds, 3)
