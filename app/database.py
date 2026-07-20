from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.models import Base

settings = get_settings()

if settings.database_url.startswith("sqlite"):
    Path(settings.database_url.split("///")[-1]).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(
    settings.database_url,
    # SQLite prohíbe usar una conexión desde un hilo distinto al que la creó.
    # Aquí sí pasa: los endpoints corren en el threadpool de FastAPI y el
    # worker en otro hilo.
    connect_args={"check_same_thread": False} if "sqlite" in settings.database_url else {},
)

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


@event.listens_for(engine, "connect")
def _sqlite_pragmas(conn, _record):
    if not settings.database_url.startswith("sqlite"):
        return
    cur = conn.cursor()
    # WAL permite leer mientras se escribe. Sin esto el worker bloquea la base
    # cada vez que guarda el progreso y las consultas de estado fallan con
    # "database is locked".
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.close()


def init_db() -> None:
    Base.metadata.create_all(engine)


def get_session():
    """Dependencia de FastAPI: una sesión por petición."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
