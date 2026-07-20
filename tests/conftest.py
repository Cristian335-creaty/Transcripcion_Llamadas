import io
import os
import tempfile
import time
import wave
from pathlib import Path

# Estas variables deben quedar puestas ANTES de importar la app: config.py y
# database.py leen la configuración al importarse.
TMP = Path(tempfile.mkdtemp())
os.environ["ENGINE"] = "mock"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'test.db').as_posix()}"
os.environ["STORAGE_DIR"] = str(TMP / "audio")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Job  # noqa: E402

# Las tablas se crean aquí y no solo en el lifespan: los tests del analizador
# no levantan la app, pero el fixture de limpieza sí toca la base.
init_db()


@pytest.fixture(scope="session")
def client():
    # El "with" es lo que dispara el lifespan (carga el transcriptor, crea las
    # tablas). Es de sesión porque el pool de hilos no se puede reabrir una vez
    # apagado.
    with TestClient(app) as c:
        yield c


@pytest.fixture(autouse=True)
def limpiar_tabla():
    """Cada test arranca sin trabajos de los anteriores."""
    with SessionLocal() as db:
        db.query(Job).delete()
        db.commit()
    yield


def wav(segundos: float = 1.0, rate: int = 8000) -> bytes:
    """Genera un WAV válido con silencio, sin tocar el disco."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(segundos * rate))
    return buf.getvalue()


def subir(client, nombre="llamada.wav", segundos=1.0):
    return client.post(
        "/transcriptions", files={"file": (nombre, wav(segundos), "audio/wav")}
    )


def esperar(client, job_id, timeout=10.0):
    """Consulta hasta que el trabajo termina."""
    limite = time.time() + timeout
    while time.time() < limite:
        datos = client.get(f"/transcriptions/{job_id}").json()
        if datos["status"] in ("completed", "failed"):
            return datos
        time.sleep(0.05)
    raise AssertionError(f"{job_id} no terminó en {timeout}s")
